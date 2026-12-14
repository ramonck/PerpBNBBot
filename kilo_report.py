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
if state['error']:
    out.append(f'Detail: {state["error"]}')
if state['usdt'] is not None:
    out.append(f'Wallet USDT: {state["usdt"]/10**18:.8f}')
pos, price = state['position'], state['price']
opened, closed = state.get('last_open') or {}, state.get('last_close') or {}
close_matches_open = bool(closed and opened and (
    closed.get('open_tx') == opened.get('tx') if closed.get('open_tx')
    else closed['time'] >= opened['time']))
if age > 90 or not state.get('position_observed', True):
    out.append('Position: not verified now (last observation may be outdated)')
    pos = None
elif pos:
    side = 'LONG' if pos['long'] else 'SHORT'
    notional = pos['margin'] * pos['leverage'] / 10**16
    out.append(f'Position: {side} | margin {money(pos["margin"])} USDT | notional {notional:.4f} USDT')
    out.append(f'Entry: {money(pos["price"])} USD')
    if price:
        gross = notional*(price/pos['price']-1)*(1 if pos['long'] else -1)
        out.append(f'Oracle price: {money(price)} USD | estimated unrealized P&L before fees: {gross:+.4f} USDT')
        opened = state.get('last_open') or {}
        if opened.get('cost') is not None:
            open_fee = opened['cost']/10**18 - pos['margin']/10**8
            out.append(f'Estimated open P&L after opening fee: {gross-open_fee:+.4f} USDT'
                       ' (before closing fee, funding and BNB gas)')
    if state.get('ema_flip'):
        out.append('EMA flip: opposite 15m candle confirmed | test signal only; no order sent by this rule')
else:
    out.append('Position: FLAT (no open KiloEx BNB position)')
    if opened and not close_matches_open:
        out.append('Latest trade: close not reconciled; reason and realized P&L not verified')
if stop := state['native_stop']:
    label = 'Tracked stop' if pos else 'Last tracked stop (not necessarily active)'
    out.append(f'{label}: {money(stop["price"])} USD | order {stop["index"]}')
if pending := state['pending']:
    out.append(f'Pending transaction: {pending["step"]} | {pending["hash"]}')
if opened:
    out.append(f'Last confirmed entry (request hash): {opened["time"]} | {opened["tx"]}')
usdt = lambda value: Decimal(value) / 10**18
if closed:
    label = 'Latest trade closed' if close_matches_open else 'Previous confirmed close'
    out.append(f'{label}: {closed["time"]} | {closed["reason"]} | {closed["tx"]}')
    if closed.get('fill_price'):
        out.append(f'KiloEx execution price: {money(closed["fill_price"])} USD')
    if closed.get('confirmed'):
        out.append(f'Wallet payout (includes returned collateral): {usdt(closed["credit"]):.8f} USDT')
        if closed.get('cost') is not None:
            out.append(f'Original wallet debit: {usdt(closed["cost"]):.8f} USDT')
    else:
        out.append('Wallet payout: not verified')
    if closed.get('confirmed') and closed.get('pnl') is not None:
        out.append(f'Realized P&L on that close, excluding BNB gas: {usdt(closed["pnl"]):+.8f} USDT')
else:
    out.append('Realized P&L: no verified close in bot history')
if history := state.get('history'):
    out.append('Recent KiloEx history (tracked fills):')
    for row in reversed(history):
        label = 'OPEN confirmed' if row['kind'] == 'open' else 'CLOSE confirmed'
        if row['kind'] == 'close':
            label += f' ({row["reason"]})'
        out.append(f'  {label} | {row["time"]} | {row["tx"]}')
dest.write_text('\n'.join(out)+'\n')
