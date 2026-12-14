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
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from kilo_signals import Candle, STEP, defer_conflicting_entries, ema_scalping

ZONE = ZoneInfo('America/Sao_Paulo')
WINDOW = 500            # the bot computes each signal from exactly 500 closed candles
BACKFILL_DAYS = 7
KEEP_DAYS = 120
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


def fetch_candles(limit):
    with urlopen(KLINES.format(limit), timeout=15) as response:
        rows = json.load(response)
    cutoff = int(time.time() * 1000) // STEP * STEP
    candles = [Candle(row[6] + 1, *map(float, row[1:6])) for row in rows if row[6] + 1 <= cutoff]
    if any(b.time - a.time != STEP for a, b in zip(candles, candles[1:])):
        raise RuntimeError('15-minute candle history has gaps')
    return candles


def bot_signal(window):
    """Exactly the bot's rule: the last point over 500 closed candles."""
    return list(defer_conflicting_entries(window, ema_scalping(window, trend_confirm_short_exit=True)))[-1]


def update_signals(archive, candles, now_ms):
    """Archive the bot's signal for every closed candle not seen yet (within the backfill)."""
    start = now_ms - BACKFILL_DAYS * 86_400_000
    added = 0
    for i in range(WINDOW - 1, len(candles)):
        candle = candles[i]
        if str(candle.time) in archive or candle.time < start:
            continue
        point = bot_signal(candles[i - WINDOW + 1:i + 1])
        archive[str(candle.time)] = dict(side=point.side, action=point.action, allow=point.allow_open,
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


def current(status):
    if not status:
        return None
    pos, price = status.get('position'), status.get('price')
    unreal = None
    if pos and price:
        notional = pos['margin'] * pos['leverage'] / 10**16
        unreal = notional * (price / pos['price'] - 1) * (1 if pos['long'] else -1)
    stop = status.get('native_stop')
    return dict(updated=status.get('updated'), phase=status.get('phase'), error=status.get('error'),
                trend=status.get('trend'), price=price and price / 10**8,
                usdt=status['usdt'] / 10**18 if status.get('usdt') is not None else None,
                margin=(status.get('margin') or 0) / 10**8, leverage=(status.get('leverage') or 0) / 10**8,
                position=pos and dict(long=pos['long'], margin=pos['margin'] / 10**8,
                                      leverage=pos['leverage'] / 10**8, entry=pos['price'] / 10**8),
                unrealized=unreal, stop=stop['price'] / 10**8 if stop and pos else None)


def build(status, state, archive_dir, out_dir, candles=None, now=None, fetch=True):
    now = now or datetime.now(timezone.utc)
    archive_dir, out_dir = Path(archive_dir), Path(out_dir)
    (out_dir / 'day').mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)
    signals = load_json(archive_dir / 'signals.json', {})
    note = None
    try:
        if candles is None and fetch:
            newest = max(map(int, signals), default=0)
            missing = (int(now.timestamp() * 1000) - newest) // STEP if newest else BACKFILL_DAYS * 96
            candles = fetch_candles(min(1500, WINDOW + max(int(missing), 1) + 2))
        if candles:
            update_signals(signals, candles, int(now.timestamp() * 1000))
    except Exception as error:   # stale signals beat no report
        note = f'Sinais EMA não atualizados nesta execução: {error}'
    keep = int((now - timedelta(days=KEEP_DAYS)).timestamp() * 1000)
    signals = {t: s for t, s in signals.items() if int(t) >= keep}
    save_json(archive_dir / 'signals.json', signals)

    history = (state or {}).get('history') or (status or {}).get('history') or []
    by_day = {}
    for row in history:
        item = event(row)
        if item:
            by_day.setdefault(item[0], []).append(item[1])
    candles_by_day = {}
    for t in sorted(signals, key=int):
        s = signals[t]
        candles_by_day.setdefault(day_of_ms(int(t)), []).append(dict(t=int(t), **s))

    today = now.astimezone(ZONE).date()
    first = min(list(by_day) + list(candles_by_day) + [today])
    days = [first + timedelta(days=n) for n in range((today - first).days + 1)]
    summary, total, last_side = [], 0.0, None
    for day in days:
        events = sorted(by_day.get(day, []), key=lambda e: e['t'])
        bars = candles_by_day.get(day, [])
        closes = [e for e in events if e['kind'] == 'close']
        pnl = sum(e['pnl'] for e in closes if e['verified'])
        total += pnl
        gas = [e for e in events if e['kind'] == 'gas']
        if bars:
            last_side = bars[-1]['side']
        summary.append(dict(day=day.isoformat(), pnl=round(pnl, 8), cumulative=round(total, 8),
                            closes=sum(e['verified'] for e in closes),
                            unverified=sum(not e['verified'] for e in closes),
                            opens=sum(e['kind'] == 'open' for e in events),
                            gas=len(gas), gas_usdt=round(sum(e['usdt'] or 0 for e in gas), 8),
                            flips=sum(bool(b['action']) for b in bars),
                            end_side=bars[-1]['side'] if bars else None, has_signals=bool(bars)))
        path = out_dir / 'day' / f'{day.isoformat()}.json'
        if day >= today - timedelta(days=1) or not path.exists():
            save_json(path, dict(day=day.isoformat(), candles=bars, events=events))
    save_json(out_dir / 'summary.json', dict(
        generated=now.astimezone(ZONE).isoformat(timespec='seconds'), today=today.isoformat(),
        note=note, now=current(status), days=summary))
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
