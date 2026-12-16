"""Data for the daily report page: trades, EMA signals, gas top-ups and P&L per São Paulo day.

Run by the 30-minute report job. The page itself (report_web/) is static; this script only
writes JSON next to it:

    OUT/summary.json            every day's totals, current status
    OUT/day/YYYY-MM-DD.json     one day's candles, EMA signals and events

Only today's and yesterday's day files are rewritten (plus any missing ones). An archive keeps
the bot's EMA signal per closed 15m candle and a status snapshot per run.

    python kilo_daily.py --status kilo-status.json --state kilo-state.json \
        --archive ARCHIVE_DIR --out OUT_DIR
"""
import argparse
import json
import re
import time
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from dataclasses import replace

from kilo_signals import (Candle, STEP, Signal, defer_conflicting_entries, desired_side,
                          ema_scalping, ut_bot_series)

ZONE = ZoneInfo('America/Sao_Paulo')
WINDOW = 500            # the bot computes each signal from exactly 500 closed candles
BACKFILL_DAYS = 7
KEEP_DAYS = 120
FALLBACK_RPC = 'https://bsc-dataseed.bnbchain.org'
NOTES = dict(signals='Sinais EMA não atualizados nesta execução: {}',
             costs='Custos de rede antigos não consultados: {}')
TX = re.compile(r'0x[0-9a-fA-F]{64}')
DAY_FORMAT = 3         # bump to rewrite every stored day file once after a format change
KLINES = 'https://fapi.asterdex.com/fapi/v3/klines?symbol=BNBUSDT&interval=15m&limit={}'


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def save_json(path, value):
    path = Path(path)
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(value, separators=(',', ':'), ensure_ascii=False), encoding='utf-8')
    temp.replace(path)


def fetch_candles(limit, end_time=None):
    """Closed 15m candles, paginating backwards with endTime past Aster's page size.

    The UT Bot timing needs ~1300 candles of warmup before the archived window,
    so a backfill asks for more than one 1500-candle page.
    """
    rows, remaining = [], limit
    while remaining > 0:
        url = KLINES.format(min(1500, remaining))
        if end_time is not None:
            url += f'&endTime={end_time}'
        with urlopen(url, timeout=15) as response:
            batch = json.load(response)
        if not batch:
            break
        rows = batch + rows
        remaining -= len(batch)
        end_time = batch[0][0] - 1
        if len(batch) < 2:
            break
    cutoff = int(time.time() * 1000) // STEP * STEP
    candles = [Candle(row[6] + 1, *map(float, row[1:6])) for row in rows if row[6] + 1 <= cutoff]
    candles = sorted({candle.time: candle for candle in candles}.values(), key=lambda c: c.time)
    if any(b.time - a.time != STEP for a, b in zip(candles, candles[1:])):
        raise RuntimeError('15-minute candle history has gaps')
    return candles


def bot_signal(window, ut_side=0):
    """Exactly the bot's rule: EMA confirm-2 over 500 closed candles, UT timing attached."""
    point = list(defer_conflicting_entries(window, ema_scalping(
        window, confirmation_bars=2, trend_confirm_short_exit=True)))[-1]
    return replace(point, ut_side=ut_side) if isinstance(point, Signal) else point


def update_signals(archive, candles, now_ms):
    """Archive the bot's signal for every closed candle not seen yet (within the backfill)."""
    start = now_ms - BACKFILL_DAYS * 86_400_000
    ut = ut_bot_series(candles)   # one pass over the whole history, warmup included
    added = 0
    for i in range(WINDOW - 1, len(candles)):
        candle = candles[i]
        if str(candle.time) in archive or candle.time < start:
            continue
        point = bot_signal(candles[i - WINDOW + 1:i + 1], ut.get(candle.time, 0))
        archive[str(candle.time)] = dict(side=point.side, action=point.action, allow=point.allow_open,
                                         ut=getattr(point, 'ut_side', 0),
                                         desired=desired_side(point) if isinstance(point, Signal) else point.side,
                                         close=candle.close, high=candle.high, low=candle.low)
        added += 1
    return added


def local(stamp):
    try:
        return datetime.fromisoformat(stamp).astimezone(ZONE)
    except (TypeError, ValueError):
        return None


def day_of_ms(ms):
    return datetime.fromtimestamp(ms / 1000, ZONE).date()


def verified(close):
    return bool(close.get('confirmed') and close.get('credit') and close.get('cost') is not None
                and close.get('pnl') is not None)


def event(row):
    """One history row in page units (USDT/USD floats, BNB), or None."""
    when = local(row.get('time'))
    kind = row.get('kind')
    if when is None or kind not in ('open', 'close', 'gas'):
        return None
    out = dict(kind=kind, t=when.isoformat(timespec='seconds'), tx=row.get('tx'))
    if kind == 'open':
        out.update(long=bool(row.get('long')), price=(row.get('price') or 0) / 10**8,
                   margin=(row.get('margin') or 0) / 10**8, leverage=(row.get('leverage') or 0) / 10**8)
    elif kind == 'close':
        ok = verified(row)
        out.update(reason=row.get('reason'), verified=ok,
                   price=row['fill_price'] / 10**8 if row.get('fill_price') else None,
                   credit=row['credit'] / 10**18 if ok else None, pnl=row['pnl'] / 10**18 if ok else None,
                   open_tx=row.get('open_tx'))
    else:
        out.update(bnb=row['bnb'] / 10**18 if row.get('bnb') else None,
                   usdt=row['usdt'] / 10**18 if row.get('usdt') is not None else None)
    return when.date(), out


def open_fee(row):
    """USDT the opening took beyond its margin (KiloEx opening fee), or None."""
    if not row or row.get('cost') is None or not row.get('margin'):
        return None
    return row['cost'] / 10**18 - row['margin'] / 10**8


def chain(method, *params):
    """Read-only RPC call; falls back to BNB Chain's own endpoint when the configured one refuses
    (some public nodes reject receipts of older transactions)."""
    import bsc_rpc
    try:
        return bsc_rpc.rpc(method, *params)
    except RuntimeError:
        request = Request(FALLBACK_RPC, json.dumps(dict(jsonrpc='2.0', id=1, method=method,
                                                         params=params)).encode(),
                          {'Content-Type': 'application/json'})
        with urlopen(request, timeout=10) as response:
            body = json.load(response)
        if not isinstance(body, dict) or 'result' not in body:
            raise RuntimeError(f'BNB Chain RPC rejected {method}')
        return body['result']


def wallet_costs(state, history, cache, fetch=True):
    """BNB this wallet paid per mined transaction: gas plus the keeper execution fee (msg.value).

    The bot records every transaction it settles in state['costs']. Older openings and gas
    top-ups (sent before that bookkeeping existed) are looked up once on chain and cached.
    """
    rows = {}
    for row in (state or {}).get('costs') or []:
        if row.get('tx'):
            rows[row['tx']] = dict(time=row.get('time'), step=row.get('step'), ok=row.get('ok', True),
                                   gas=row.get('gas') or 0, value=row.get('value') or 0, tracked=True)
    error = None
    for row in history:
        tx = row.get('tx')
        if row.get('kind') not in ('open', 'gas') or not tx or tx in rows:
            continue
        if tx not in cache and fetch and error is None and TX.fullmatch(tx):
            try:
                receipt = chain('eth_getTransactionReceipt', tx)
                sent = chain('eth_getTransactionByHash', tx)
                if receipt and sent:
                    ok = receipt.get('status') == '0x1'
                    cache[tx] = dict(ok=ok, gas=int(receipt['gasUsed'], 16)
                                     * int(receipt.get('effectiveGasPrice') or sent['gasPrice'], 16),
                                     value=int(sent['value'], 16) if ok else 0)
            except Exception as failure:   # costs are informative; never fail the report
                error = str(failure)
        if tx in cache:
            rows[tx] = dict(cache[tx], time=row.get('time'),
                            step='open' if row['kind'] == 'open' else 'gas_swap', tracked=False)
    return rows, error


def price_at(closes, times, ms):
    """BNB/USD close of the 15-min candle containing ms (or the nearest archived one)."""
    if not times:
        return None
    i = min(bisect_left(times, ms), len(times) - 1)
    return closes[times[i]]


def current(status):
    if not status:
        return None
    pos, price = status.get('position'), status.get('price')
    unreal = estimate = fee = None
    if pos and price:
        notional = pos['margin'] * pos['leverage'] / 10**16
        unreal = notional * (price / pos['price'] - 1) * (1 if pos['long'] else -1)
        last = status.get('last_open') or {}
        if last.get('price') == pos['price'] and last.get('long') == pos['long']:
            fee = open_fee(last)
        # Comparable to a realized close: the opening fee is already paid and closing costs
        # about the same again (funding is not included).
        estimate = unreal - 2 * fee if fee is not None else None
    stop = status.get('native_stop')
    return dict(updated=status.get('updated'), phase=status.get('phase'), error=status.get('error'),
                open_fee=fee, estimate=estimate,
                trend=status.get('trend'), ut_side=status.get('ut_side'), desired=status.get('desired'),
                entry_block=status.get('entry_block'), breakeven=status.get('breakeven'),
                price=price and price / 10**8,
                usdt=status['usdt'] / 10**18 if status.get('usdt') is not None else None,
                margin=(status.get('margin') or 0) / 10**8, margin_pct=status.get('margin_pct'),
                next_margin=status['next_margin'] / 10**8 if status.get('next_margin') else None, leverage=(status.get('leverage') or 0) / 10**8,
                position=pos and dict(long=pos['long'], margin=pos['margin'] / 10**8,
                                      leverage=pos['leverage'] / 10**8, entry=pos['price'] / 10**8),
                unrealized=unreal, stop=stop['price'] / 10**8 if stop and pos else None)


def build(status, state, archive_dir, out_dir, candles=None, now=None, fetch=True):
    now = now or datetime.now(timezone.utc)
    archive_dir, out_dir = Path(archive_dir), Path(out_dir)
    (out_dir / 'day').mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)
    signals = load_json(archive_dir / 'signals.json', {})
    notes = []
    try:
        if candles is None and fetch:
            newest = max(map(int, signals), default=0)
            missing = (int(now.timestamp() * 1000) - newest) // STEP if newest else BACKFILL_DAYS * 96
            # EMA window + new candles + UT warmup before the oldest archived one.
            candles = fetch_candles(min(2600, max(2000, WINDOW + max(int(missing), 1) + 1302)))
        if candles:
            update_signals(signals, candles, int(now.timestamp() * 1000))
    except Exception as error:   # stale signals beat no report
        notes.append(dict(code='signals', detail=str(error)))
    keep = int((now - timedelta(days=KEEP_DAYS)).timestamp() * 1000)
    signals = {t: s for t, s in signals.items() if int(t) >= keep}
    save_json(archive_dir / 'signals.json', signals)

    history = (state or {}).get('history') or (status or {}).get('history') or []
    cache = load_json(archive_dir / 'costs.json', {})
    costs, cost_note = wallet_costs(state, history, cache, fetch)
    save_json(archive_dir / 'costs.json', cache)
    if cost_note:
        notes.append(dict(code='costs', detail=cost_note))
    note = '; '.join(NOTES[n['code']].format(n['detail']) for n in notes) or None   # legacy, Portuguese
    times = sorted(map(int, signals))
    closes_at = {t: signals[str(t)]['close'] for t in times}
    fallback = (status or {}).get('price')
    fallback = fallback / 10**8 if fallback else None

    def network(tx, when):
        """(BNB, USD) the wallet paid for tx, or (None, None) when unknown."""
        row = costs.get(tx)
        if not row:
            return None, None
        bnb = (row['gas'] + row['value']) / 10**18
        price = price_at(closes_at, times, int(when.timestamp() * 1000)) or fallback
        return bnb, bnb * price if price else None

    by_day, matched = {}, set()
    for row in history:
        item = event(row)
        if not item:
            continue
        day, out = item
        if out['kind'] in ('open', 'gas') and out['tx'] in costs:
            out['net_bnb'], out['net_usd'] = network(out['tx'], local(row['time']))
            matched.add(out['tx'])
        if out['kind'] == 'open':
            out['fee'] = open_fee(row)
        by_day.setdefault(day, []).append(out)
    for tx, row in costs.items():
        when = local(row.get('time'))
        if tx in matched or when is None:
            continue
        bnb, usd = network(tx, when)
        by_day.setdefault(when.date(), []).append(dict(kind='cost', t=when.isoformat(timespec='seconds'),
                                                      tx=tx, step=row.get('step'), ok=row.get('ok', True),
                                                      net_bnb=bnb, net_usd=usd))
    tracked = [local(r['time']) for r in costs.values() if r.get('tracked') and local(r.get('time'))]
    tracked_from = min(tracked).date() if tracked else None

    candles_by_day = {}
    for t in times:
        candles_by_day.setdefault(day_of_ms(t), []).append(dict(t=t, **signals[str(t)]))

    today = now.astimezone(ZONE).date()
    first = min(list(by_day) + list(candles_by_day) + [today])
    days = [first + timedelta(days=n) for n in range((today - first).days + 1)]
    rewrite = load_json(archive_dir / 'format.json', {}).get('day') != DAY_FORMAT
    summary, weeks, total = [], {}, 0.0
    for day in days:
        events = sorted(by_day.get(day, []), key=lambda e: e['t'])
        bars = candles_by_day.get(day, [])
        closes = [e for e in events if e['kind'] == 'close']
        pnl = sum(e['pnl'] for e in closes if e['verified'])
        total += pnl
        gas = [e for e in events if e['kind'] == 'gas']
        paid = [e for e in events if e.get('net_bnb') is not None]
        row = dict(day=day.isoformat(), pnl=round(pnl, 8), cumulative=round(total, 8),
                   closes=sum(e['verified'] for e in closes),
                   unverified=sum(not e['verified'] for e in closes),
                   opens=sum(e['kind'] == 'open' for e in events),
                   gas=len(gas), gas_usdt=round(sum(e['usdt'] or 0 for e in gas), 8),
                   fees=round(sum(e.get('fee') or 0 for e in events if e['kind'] == 'open'), 8),
                   net_bnb=round(sum(e['net_bnb'] for e in paid), 10),
                   net_usd=round(sum(e['net_usd'] or 0 for e in paid), 8), txs=len(paid),
                   costs_partial=tracked_from is None or day < tracked_from,
                   flips=sum(bool(b['action']) for b in bars),
                   end_side=bars[-1]['side'] if bars else None,
                   end_ut=bars[-1].get('ut') if bars else None,
                   end_desired=bars[-1].get('desired') if bars else None,
                   has_signals=bool(bars))
        summary.append(row)
        week = weeks.setdefault(day - timedelta(days=day.weekday()), dict(
            start=(day - timedelta(days=day.weekday())).isoformat(), days=0, pnl=0.0, fees=0.0,
            net_bnb=0.0, net_usd=0.0, txs=0, gas=0, gas_usdt=0.0, opens=0, costs_partial=False))
        week['days'] += 1
        week['costs_partial'] |= row['costs_partial']
        for key in ('pnl', 'fees', 'net_bnb', 'net_usd', 'txs', 'gas', 'gas_usdt', 'opens'):
            week[key] += row[key]
        path = out_dir / 'day' / f'{day.isoformat()}.json'
        if rewrite or day >= today - timedelta(days=1) or not path.exists():
            save_json(path, dict(day=day.isoformat(), candles=bars, events=events))
    for week in weeks.values():
        week['after_network'] = week['pnl'] - week['net_usd']
        for key, value in week.items():
            if isinstance(value, float):
                week[key] = round(value, 10)
    save_json(archive_dir / 'format.json', dict(day=DAY_FORMAT))
    save_json(out_dir / 'summary.json', dict(
        generated=now.astimezone(ZONE).isoformat(timespec='seconds'), today=today.isoformat(),
        note=note, notes=notes, now=current(status), costs_tracked_from=tracked_from and tracked_from.isoformat(),
        days=summary, weeks=[weeks[k] for k in sorted(weeks)]))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--status', required=True)
    parser.add_argument('--state')
    parser.add_argument('--archive', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--no-fetch', action='store_true', help='Do not download candles')
    args = parser.parse_args()
    build(load_json(args.status, None), load_json(args.state, None) if args.state else None,
          args.archive, args.out, fetch=not args.no_fetch)


if __name__ == '__main__':
    main()
