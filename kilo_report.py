import json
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
if pos:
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
else:
    out.append('Position: flat')
if stop := state['native_stop']:
    out.append(f'KiloEx native stop: {money(stop["price"])} USD | order {stop["index"]}')
if pending := state['pending']:
    out.append(f'Pending transaction: {pending["step"]} | {pending["hash"]}')
if opened := state['last_open']:
    out.append(f'Last opening request: {opened["time"]} | {opened["tx"]}')
if closed := state['last_close']:
    out.append(f'Last close: {closed["time"]} | {closed["reason"]} | {closed["tx"]}')
    out.append(f'Wallet payout: {closed["credit"]/10**18:.8f} USDT | transfer confirmed: {closed["confirmed"]}')
    if closed['pnl'] is not None:
        out.append(f'Net USDT P&L excluding BNB network costs: {closed["pnl"]/10**18:+.8f} USDT')
else:
    out.append('Realized P&L: 0.00000000 USDT from closed trades (no confirmed closes since launch)')
dest.write_text('\n'.join(out)+'\n')
