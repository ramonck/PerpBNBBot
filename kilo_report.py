import json
from decimal import Decimal
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

src, dest = map(Path, sys.argv[1:])
zone = ZoneInfo('America/Sao_Paulo')
now = datetime.now(timezone.utc)
if not src.exists():
    dest.write_text('perpbnbbot | KiloEx BNB/USD perpetual | BNB Chain\n'
                    f'Report generated: {now.astimezone(zone).isoformat(timespec="seconds")}\n'
                    'Status: waiting for first bot update\n')
    sys.exit(0)
state = json.loads(src.read_text())
updated = datetime.fromisoformat(state['updated'])
age = int((now-updated).total_seconds())
money = lambda value: f'{value / 10**8:.4f}'
out = ['perpbnbbot | KiloEx BNB/USD perpetual | BNB Chain',
       f'Report generated (São Paulo): {now.astimezone(zone).isoformat(timespec="seconds")}',
       f'Bot status updated (São Paulo): {updated.astimezone(zone).isoformat(timespec="seconds")}',
       f'Status: {state["phase"]}' if age <= 90 else f'Status: stale ({age}s) | last reported {state["phase"]}',
       f'Configured margin: {money(state["margin"])} USDT | leverage: {state["leverage"]/10**8:g}x',
       f'EMA trend: { {1:"LONG",-1:"SHORT"}.get(state["trend"],"Unavailable") }']
if state.get('ut_side') is not None:
    names = {1: 'LONG', -1: 'SHORT', 0: 'FLAT'}
    out.append(f'UT Bot 30m: {names.get(state["ut_side"], "Unavailable")} | '
               f'desired: {names.get(state.get("desired"), "Unavailable")}')
if block := state.get('entry_block'):
    out.append(f'Entry block: {"LONG" if block.get("side") == 1 else "SHORT"} '
               f'({block.get("reason", "stop")}) until the signal resets')
if (state.get('breakeven') or {}).get('done'):
    out.append(f'Breakeven stop active at {money(state["breakeven"]["price"])} USD')
if state.get('margin_note'):
    out.append(f'Margin note: {state["margin_note"]}')
if state['error']:
    out.append(f'Detail: {state["error"]}')
if state['usdt'] is not None:
    out.append(f'Wallet USDT: {state["usdt"]/10**18:.8f}')
pos, price = state['position'], state['price']
opened, closed = state.get('last_open') or {}, state.get('last_close') or {}
if age > 90 or not state.get('position_observed', True):
    out.append('Position: not verified now (last observation may be outdated)')
    pos = None
    observed = False
else:
    observed = True
if pos:
    side = 'LONG' if pos['long'] else 'SHORT'
    notional = pos['margin'] * pos['leverage'] / 10**16
    out.append(f'Position: {side} | margin {money(pos["margin"])} USDT | notional {notional:.4f} USDT')
    out.append(f'Entry: {money(pos["price"])} USD')
    if price:
        gross = notional*(price/pos['price']-1)*(1 if pos['long'] else -1)
        out.append(f'Oracle price: {money(price)} USD | estimated unrealized P&L before fees: {gross:+.4f} USDT')
        if opened.get('cost') is not None:
            open_fee = opened['cost']/10**18 - pos['margin']/10**8
            out.append(f'Estimated open P&L after opening fee: {gross-open_fee:+.4f} USDT'
                       ' (before closing fee, funding and BNB gas)')
    if state.get('ema_flip'):
        out.append('EMA flip: opposite closed 15m candle confirmed | reversal close is handled by the bot')
elif observed:
    out.append('Position: FLAT (no open KiloEx BNB position)')
if reversal := state.get('reversal'):
    target = 'LONG' if reversal['side'] == 1 else 'SHORT'
    out.append(f'EMA reversal in progress: close first, then open {target} only after verified settlement'
               f' | signal candle closed {datetime.fromtimestamp(reversal["signal_time"]/1000, zone).isoformat()}')
if stop := state['native_stop']:
    label = 'Tracked stop' if pos else 'Last tracked stop (not necessarily active)'
    out.append(f'{label}: {money(stop["price"])} USD | order {stop["index"]}')
if pending := state['pending']:
    out.append(f'Pending transaction: {pending["step"]} | {pending["hash"]}')
usdt = lambda value: Decimal(value) / 10**18


def local(stamp):
    """Show a stored UTC timestamp in São Paulo time, like the report header."""
    try:
        return datetime.fromisoformat(stamp).astimezone(zone).isoformat(timespec='seconds')
    except (TypeError, ValueError):
        return 'time unknown'


def verified(close):
    """A close is verified only with a unique wallet credit and a known entry debit."""
    return bool(close.get('confirmed') and close.get('credit') and close.get('cost') is not None
                and close.get('pnl') is not None and close.get('tx') and close.get('time'))


def describe_close(close, indent=''):
    if verified(close):
        return [f'{indent}CLOSED | {local(close["time"])} | {close["reason"]} | close tx {close["tx"]}',
                f'{indent}  Collateral returned to wallet (includes result): {usdt(close["credit"]):.8f} USDT',
                f'{indent}  Realized P&L before BNB gas: {usdt(close["pnl"]):+.8f} USDT']
    detail = [f'{indent}CLOSE UNVERIFIED | {local(close.get("time"))} | '
              f'{close.get("reason", "reason unknown")} | close tx {close.get("tx", "unknown")}']
    detail.append(f'{indent}  Collateral returned and realized P&L: not verified (no unique wallet payout or entry debit)')
    return detail


# One line set per tracked trade, newest first: OPEN, CLOSED or CLOSE UNVERIFIED.
history = state.get('history') or []
opens = [row for row in history if row['kind'] == 'open']
closes = {row.get('open_tx'): row for row in history if row['kind'] == 'close' and row.get('open_tx')}
if opened.get('tx') and opened['tx'] not in {row.get('tx') for row in opens}:
    opens.append(opened)
if closed.get('open_tx') and closed['open_tx'] not in closes:
    closes[closed['open_tx']] = closed
trades = []
for row in opens:
    close = closes.pop(row.get('tx'), None)
    trades.append((row, close))
for close in closes.values():
    trades.append((None, close))
for row in history:
    if row['kind'] == 'close' and not row.get('open_tx'):
        trades.append((None, row))
trades.sort(key=lambda trade: (trade[1] or trade[0]).get('time', ''), reverse=True)
out.append('KiloEx trades tracked by the bot (newest first):' if trades else
           'KiloEx trades: no tracked trade in bot history')
for entry, close in trades:
    side = '' if not entry or 'long' not in entry else (' LONG' if entry['long'] else ' SHORT')
    opening = f'opened {local(entry["time"])} | open tx {entry["tx"]}' if entry else 'opening not in recent history'
    if close:
        lines = describe_close(close, '  ')
        lines[0] += f' |{side} {opening}'
        out.extend(lines)
    elif pos and entry.get('tx') == opened.get('tx'):
        out.append(f'  OPEN |{side} {opening}')
    elif not observed and entry.get('tx') == opened.get('tx'):
        out.append(f'  OPEN (position not verified now) |{side} {opening}')
    else:
        out.append(f'  CLOSE UNVERIFIED |{side} {opening}')
        out.append('    Position is gone but no close event was reconciled; reason and realized P&L not verified')
dest.write_text('\n'.join(out)+'\n')
