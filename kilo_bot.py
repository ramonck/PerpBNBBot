import argparse
from dataclasses import replace
from datetime import datetime, timezone
from urllib.request import urlopen
import os
from kilo_chain import (
    Account, D, Path, json, time, keccak, to_checksum_address,
    W, U, B, P, K, M, O, SIZE, WEI, PRODUCT, read, rpc, tx, rawcall,
    estimate, bnb, usdt, position, fee, request_index, request_active, validate_wallet, rpc_request,
)
from kilo_signals import Candle, STEP, ema_scalping, defer_conflicting_entries, desired_side, ut_bot_state

TRIGGER = '0x256035e9099c266f2a9bd3bdebc4c3f5a623eaeb'
BOOK = '0x746c180268825b52fc5ea8057ecf3768037692e2'
CREATE_STOP = 'CreateDecreaseOrderV3(address,uint256,uint256,uint256,bool,uint256,bool,uint256,bytes)'
EXECUTE_STOP = 'ExecuteDecreaseOrder(address,uint256,uint256,uint256,bool,uint256,bool,uint256,uint256)'
EXECUTE_STOP_V3 = 'ExecuteDecreaseOrderV3(address,uint256,uint256,uint256,bool,uint256,bool,uint256,uint256,bytes)'
EXECUTE_CLOSE = 'ExecuteDecreasePositionV3(address,uint256,uint256,bool,uint256,uint256,uint256,uint256,uint256,bytes)'
WALLET_TOPIC = '0x'+W[2:].zfill(64)
PRODUCT_TYPES = ['uint256', 'address', 'uint256', 'uint256', 'uint256', 'bool'] + ['uint256'] * 6
# KiloEx docs: "minimum open margin should be no less than $20" (varies by leverage).
# No on-chain getter for it is known, so a smaller margin is never assumed to work.
DOCUMENTED_MIN_MARGIN = 20 * SIZE
# Auto gas: at most one USDT->BNB top-up per hour, and never above 0.05 BNB target.
GAS_COOLDOWN = 3600
MANUAL_MAX_AGE = 120     # seconds a manual command from the report page stays valid
GAS_STEPS = ('gas_approve', 'gas_swap', 'revoke_gas_allowance')
DEPOSIT_TOPICS = ['0x'+keccak(text='Transfer(address,address,uint256)').hex(),
                  None, '0x'+W[2:].zfill(64)]


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def save(path, record):
    temp = path.with_suffix('.tmp')
    with temp.open('w') as stream:
        json.dump(record, stream)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)


def pending_kilo_request():
    for direction in ('increase', 'decrease'):
        index = request_index(direction)
        if index and request_active(direction, index):
            return True
    return False


def entry_blocked():
    if position() or pending_kilo_request():
        return True
    open_orders, = read(BOOK, 'accountOrderSize(address)', ['uint256'], ['address'], [W])
    return bool(open_orders)


def product():
    p = read(M, 'getProduct(uint256)', PRODUCT_TYPES, ['uint256'], [PRODUCT])
    if not p[5] or p[1].lower() != O:
        raise RuntimeError('KiloEx product or oracle changed')
    return p


def funded_amount(margin, leverage, rate):
    commission = (margin * leverage * rate + SIZE**2 - 1) // SIZE**2
    return (margin + commission) * (WEI // SIZE)


def signal():
    # 1500 candles: the EMA uses the last 500, the UT Bot 30m timing needs the
    # longer history for its ATR-300 warmup (600 closed 15m candles minimum).
    url = 'https://fapi.asterdex.com/fapi/v3/klines?symbol=BNBUSDT&interval=15m&limit=1500'
    with urlopen(url, timeout=7) as response:
        rows = json.load(response)
    cutoff = int(time.time() * 1000) // STEP * STEP
    candles = [Candle(row[6]+1, *map(float, row[1:6])) for row in rows if row[6]+1 <= cutoff]
    if (len(candles) < 1300 or candles[-1].time != cutoff
            or any(b.time-a.time != STEP for a,b in zip(candles, candles[1:]))):
        raise RuntimeError('15-minute candle history is incomplete')
    window = candles[-500:]
    point = list(defer_conflicting_entries(window, ema_scalping(
        window, confirmation_bars=2, trend_confirm_short_exit=True)))[-1]
    ut = ut_bot_state(candles)
    if not ut:
        raise RuntimeError('UT Bot 30m history is incomplete')
    return replace(point, ut_side=ut)


def mark():
    _, price, _, updated, _ = read(O, 'latestRoundData()',
                                  ['uint80','int256','uint256','uint256','uint80'])
    if price <= 0 or not -3 <= time.time()-updated <= 300:
        raise RuntimeError(f'BNB oracle stale ({int(time.time()-updated)} seconds)')
    return price


def topic(signature):
    return '0x'+keccak(text=signature).hex()


def words(log):
    data = bytes.fromhex(log['data'][2:])
    return [int.from_bytes(data[i:i+32], 'big') for i in range(0,len(data),32)]


def matching_logs(address, signatures, start):
    topics = [topic(sig) for sig in signatures]
    latest = int(rpc('eth_blockNumber'),16)
    for end in range(latest, start-1, -2000):
        body = {'jsonrpc':'2.0','id':1,'method':'eth_getLogs','params':[{
            'address':address,'fromBlock':hex(max(start,end-1999)), 'toBlock':hex(end),
            'topics':[topics,WALLET_TOPIC]}]}
        reply = rpc_request(body)
        if "error" in reply:
            raise RuntimeError("Could not read BNB Chain logs")
        logs = reply["result"]
        yield from reversed(logs)


def stop_order(index):
    return read(BOOK,'getDecreaseOrder(address,uint256)',
                ['uint256','uint256','bool','uint256','bool','uint256'],
                ['address','uint256'],[W,index])


def stop_fees():
    fees = read(TRIGGER,'minExecutionFees()',['uint256','uint256'])
    if not all(0 < value <= 2 * 10**14 for value in fees):
        raise RuntimeError('Unexpected KiloEx stop execution fees')
    if read(TRIGGER,'positionRouter()',['address'])[0].lower() != K:
        raise RuntimeError('KiloEx stop router changed')
    if read(TRIGGER,'orderBook()',['address'])[0].lower() != BOOK:
        raise RuntimeError('KiloEx stop order book changed')
    return fees


class Bot:
    def __init__(self, args):
        validate_wallet()
        self.auto_fund_bnb = args.auto_fund_bnb
        self.margin = int(args.margin_usdt * SIZE)
        # Optional dynamic sizing: each new entry uses this share of the free USDT,
        # never less than --margin-usdt.
        self.margin_bps = int(args.margin_pct * 100)
        if not 0 <= self.margin_bps <= 9000:
            raise RuntimeError('Invalid --margin-pct: use 0 (off) to 90')
        self.margin_ok = self.margin >= DOCUMENTED_MIN_MARGIN or args.allow_below_documented_min_margin
        self.leverage = int(args.leverage * SIZE)
        self.stop_bps = args.stop_bps
        # Move the native stop to the entry price once the trade is this many bps
        # in profit (0 disables). UT timing gates entries/exits on the 30m wave.
        self.breakeven_bps = getattr(args, 'breakeven_bps', 100)
        if not 0 <= self.breakeven_bps < 10000:
            raise RuntimeError('Invalid --breakeven-bps: use 0 (off) to 9999')
        self.ut_timing = not getattr(args, 'no_ut_timing', False)
        self.reserve = int(args.reserve_bnb * WEI)
        self.auto_gas = args.auto_gas
        self.gas_threshold = int(args.gas_threshold_bnb * WEI)
        self.gas_target = int(args.gas_target_bnb * WEI)
        if self.auto_gas and not self.reserve < self.gas_threshold < self.gas_target <= WEI // 20:
            raise RuntimeError('Invalid gas top-up configuration: need reserve < threshold < target <= 0.05 BNB')
        # Optional manual commands from the report page (written by report_refresh.py).
        self.manual_file = Path(args.manual_command_file) if getattr(args, 'manual_command_file', None) else None
        self.base = Path(os.environ['STATE_DIRECTORY'])
        self.path = self.base / 'kilo-state.json'
        self.status_path = self.base / 'kilo-status.json'
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.point = None
        self.price = None
        self.pos = None
        self.position_observed = False
        self.balance = None
        self.signer = None
        if int(rpc('eth_chainId'),16) != 56:
            raise RuntimeError('Expected BNB Chain')
        p = product()
        if not (SIZE <= self.margin and p[2] <= self.leverage <= p[3]
                and 0 < self.stop_bps < 10000 and self.reserve >= 10**15):
            raise RuntimeError('Invalid KiloEx configuration')
        if not args.check:
            creds = Path(os.environ['CREDENTIALS_DIRECTORY'])
            key = Account.decrypt(json.loads((creds/'wallet-keyfile').read_text()),
                                  (creds/'wallet-password').read_text().rstrip('\r\n'))
            self.signer = Account.from_key(key)
            if self.signer.address.lower() != W:
                raise RuntimeError('Unexpected wallet')

    def desired(self, point=None):
        """Side the strategy wants held now: EMA trend while UT agrees, else flat."""
        point = point or self.point
        if point is None:
            return 0
        return desired_side(point) if getattr(self, 'ut_timing', True) else point.side

    def set_entry_block(self, side, reason):
        if side:
            self.state['entry_block'] = dict(side=side, reason=reason, time=now())

    def refresh_entry_block(self):
        """Migrate legacy state and clear an entry block whose wait is over.

        A stop block clears once the desired state passes through flat or flips;
        a manual-close block clears once the EMA side changes. State written by
        the old rule (entered/side, flat, no block) is treated as a stop block on
        that side, so an upgrade never re-enters a side the old bot had closed.
        """
        if not self.state.get('strategy_v2'):
            if (not self.pos and self.state.get('entered') and self.state.get('side')
                    and 'entry_block' not in self.state):
                self.set_entry_block(self.state['side'], 'stop')
            self.state['strategy_v2'] = True
            self.persist()
        block = self.state.get('entry_block')
        if not block or self.point is None:
            return
        if block.get('reason') == 'manual':
            clear = bool(self.point.side) and self.point.side != block['side']
        else:
            clear = self.desired() != block['side']
        if clear:
            del self.state['entry_block']
            self.persist()

    def entry_margin(self):
        """Margin for the next entry: the configured minimum, or the dynamic share when larger."""
        if not self.margin_bps or self.balance is None:
            return self.margin
        cent = SIZE // 100
        share = self.balance * self.margin_bps // 10000 // (WEI // SIZE) // cent * cent
        return max(self.margin, share)

    def manual_command(self):
        """A fresh, unseen manual command ('open' or 'close') from the report page, or None."""
        if not self.manual_file:
            return None
        try:
            cmd = json.loads(self.manual_file.read_text())
        except (OSError, ValueError):
            return None
        if (not isinstance(cmd, dict) or cmd.get('action') not in ('open', 'close')
                or not isinstance(cmd.get('id'), str) or cmd['id'] == self.state.get('manual_seen')):
            return None
        self.state['manual_seen'] = cmd['id']
        self.persist()
        if not isinstance(cmd.get('time'), (int, float)) or abs(time.time() - cmd['time']) > MANUAL_MAX_AGE:
            print(f'{now()} Manual {cmd["action"]} ignored: stale command', flush=True)
            return None
        print(f'{now()} Manual {cmd["action"]} command received', flush=True)
        return cmd

    def margin_note(self):
        if self.margin >= DOCUMENTED_MIN_MARGIN:
            return None
        if self.margin_ok:
            return ('Margin is below the KiloEx documented 20 USDT minimum; entries enabled by operator '
                    'override, minimum not verified on chain')
        return ('New entries paused: margin is below the KiloEx documented 20 USDT minimum and the '
                'minimum could not be verified on chain; margin was not increased')

    def persist(self):
        save(self.path, self.state)

    def log_history(self, kind, entry):
        history = self.state.setdefault('history', [])
        if not any(row['kind'] == kind and row['tx'] == entry['tx'] for row in history):
            history.append(dict(entry, kind=kind))

    def log_cost(self, order, receipt):
        """Bookkeeping only: BNB this wallet paid for one mined transaction (never blocks trading)."""
        try:
            costs = self.state.setdefault('costs', [])
            if any(row['tx'] == order['hash'] for row in costs):
                return
            ok = int(receipt['status'],16) == 1
            gas = int(receipt['gasUsed'],16) * int(receipt.get('effectiveGasPrice') or '0x0',16)
            # msg.value is the KiloEx keeper execution fee; a reverted call refunds it.
            value = order.get('value') if ok else 0
            costs.append(dict(time=now(), tx=order['hash'], step=order['step'], ok=ok,
                              gas=gas, value=value))
        except Exception as error:
            print(f'{now()} cost bookkeeping skipped: {error}', flush=True)

    def status(self, phase, error=None):
        order = self.state.get('order', {})
        save(self.status_path, dict(updated=now(), phase=phase, error=error, bot='perpbnbbot',
             margin=self.margin, margin_pct=self.margin_bps / 100 or None,
             next_margin=self.entry_margin() if not self.pos else None,
             leverage=self.leverage, margin_note=self.margin_note(), price=self.price,
             stop_bps=self.stop_bps, position=self.pos, usdt=self.balance,
             trend=None if self.point is None else self.point.side,
             ut_side=None if self.point is None else self.point.ut_side,
             desired=None if self.point is None else self.desired(),
             entry_block=self.state.get('entry_block'), breakeven=self.state.get('breakeven'),
             ema_flip=ema_flip(self.pos, self.point, int(time.time()*1000)//STEP*STEP),
             position_observed=self.position_observed, history=self.state.get('history', [])[-10:],
             pending={k:order[k] for k in ('step','hash','index','reason') if k in order},
             gas_topup=self.state.get('gas'), gas_last=self.state.get('gas_last'),
             native_stop=self.state.get('stop'), reversal=self.state.get('reversal'), last_open=self.state.get('last_open'), last_close=self.state.get('last_close')))

    def submit(self, step, item, **metadata):
        rawcall(item)
        gas, gas_price = estimate(item, 1_000_000 if step == "open" else 650_000)
        value = int(item['value'],16)
        balance = bnb()
        # Closing and gas top-ups (only sent while flat) may dip into the closing reserve.
        exempt = step == 'close' or step in GAS_STEPS
        if balance < value + gas * gas_price + (0 if exempt else self.reserve):
            raise RuntimeError('Insufficient BNB for transaction and closing reserve')
        nonce = int(rpc('eth_getTransactionCount',W,'latest'),16)
        if nonce != int(rpc('eth_getTransactionCount',W,'pending'),16):
            raise RuntimeError('Wallet has a pending transaction')
        signed = self.signer.sign_transaction(dict(to=to_checksum_address(item['to']),
            data=item['data'], value=value, chainId=56, nonce=nonce, gas=gas, gasPrice=gas_price))
        h = '0x'+bytes(signed.hash).hex()
        self.state['order'] = dict(step=step, hash=h, nonce=nonce, value=value, **metadata)
        self.persist()
        print(f'{now()} {step} submitted {h}', flush=True)
        got = rpc('eth_sendRawTransaction','0x'+bytes(signed.raw_transaction).hex())
        if got.lower() != h:
            raise RuntimeError('Unexpected transaction hash')

    def register_stop(self, receipt, order):
        stops = [log for log in receipt['logs'] if log['address'].lower() == BOOK
                 and log['topics'][:2] == [topic(CREATE_STOP), WALLET_TOPIC]]
        if len(stops) != 1:
            raise RuntimeError('Opening receipt lacks a unique native stop order')
        index, product_id, _, long, trigger, above, *_ = words(stops[0])
        if (product_id, bool(long), trigger, bool(above)) != (
                PRODUCT, order['long'], order['trigger'], not order['long']):
            raise RuntimeError('Native stop event differs from the order')
        self.state['stop'] = dict(index=index, price=trigger,
                                  start=int(receipt['blockNumber'],16))
        self.persist()

    def register_breakeven_stop(self, receipt, order):
        """Adopt the breakeven stop from its creation event; queue the old stop
        for cancellation. The new stop is created first so the position is never
        left without a native stop while the move settles."""
        stops = [log for log in receipt['logs'] if log['address'].lower() == BOOK
                 and log['topics'][:2] == [topic(CREATE_STOP), WALLET_TOPIC]]
        if len(stops) != 1:
            raise RuntimeError('Breakeven receipt lacks a unique native stop order')
        index, product_id, margin, long, trigger, above, *_ = words(stops[0])
        if (product_id, margin, bool(long), trigger, bool(above)) != (
                PRODUCT, order['margin'], order['long'], order['trigger'], not order['long']):
            raise RuntimeError('Breakeven stop event differs from the order')
        old = self.state.get('stop') or {}
        if old.get('index') is not None and old['index'] != index:
            extra = self.state.setdefault('extra_stops', [])
            if old['index'] not in extra:
                extra.append(old['index'])
        self.state['stop'] = dict(index=index, price=trigger,
                                  start=int(receipt['blockNumber'],16))
        self.state['breakeven'] = dict(open_tx=order.get('open_tx'), price=trigger, done=True,
                                       old_index=old.get('index'), old_price=old.get('price'),
                                       old_start=old.get('start'))
        self.persist()
        print(f'{now()} Breakeven stop active at {trigger / SIZE}', flush=True)

    def cancel_extra_stop(self):
        """Cancel one replaced stop (left over from a breakeven move), if any.

        Returns True when a cancellation was submitted. Runs before signal
        decisions so a leftover order never blocks a reversal entry for long.
        """
        extra = self.state.get('extra_stops') or []
        while extra and not stop_order(extra[0])[0]:
            extra.pop(0)   # already gone (executed or cancelled): nothing to do
            self.state['extra_stops'] = extra
            self.persist()
        if not extra:
            return False
        self.submit('cancel_stop', tx(BOOK, 'cancelDecreaseOrder(uint256)',
                    ['uint256'], [extra[0]]), index=extra[0], extra=True)
        return True

    def maybe_breakeven(self, sign):
        """Move the native stop to the entry price once far enough in profit.

        Returns a status phase when it acted (or is waiting on BNB), else None.
        """
        bps = getattr(self, 'breakeven_bps', 100)
        if not bps or not self.pos or self.price is None:
            return None
        entry = self.pos['price']
        if sign * (self.price - entry) * 10000 < entry * bps:
            return None
        opened = self.state.get('last_open') or {}
        open_tx = opened.get('tx') if opened.get('price') == entry else None
        done = self.state.get('breakeven') or {}
        failed = self.state.get('breakeven_failed') or {}
        if (done.get('done') and done.get('open_tx') == open_tx and done.get('price') == entry) \
                or failed.get('open_tx') == open_tx and failed:
            return None
        _, stop_fee = stop_fees()
        types = ['uint256', 'uint256', 'bool', 'uint256', 'bool', 'uint256', 'bytes']
        values = [PRODUCT, self.pos['margin'], self.pos['long'], entry,
                  not self.pos['long'], stop_fee, bytes(1)]
        try:
            self.submit('breakeven_stop',
                        tx(BOOK, 'createDecreaseOrderV3(' + ','.join(types) + ')',
                           types, values, stop_fee),
                        reason='Breakeven stop', long=self.pos['long'], trigger=entry,
                        margin=self.pos['margin'], open_tx=open_tx)
        except RuntimeError as error:
            if 'Insufficient BNB' not in str(error):
                raise
            # The original stop stays live; retry when the wallet is topped up
            # instead of failing every cycle.
            return 'Breakeven stop waiting: insufficient BNB, original stop remains active'
        return 'Breakeven stop requested at entry price'

    def inspect_close(self, order=None, start=None):
        stop = self.state.get('stop')
        fill = None
        if order:
            fill = next((log for log in matching_logs(K,(EXECUTE_CLOSE,),start)
                         if words(log)[0] == PRODUCT and words(log)[5] == order['index']), None)
        # The tracked stop, plus the stop it replaced at breakeven: either may be
        # the one that executed if both were briefly live in the book.
        candidates = [stop] if stop else []
        breakeven = self.state.get('breakeven') or {}
        if breakeven.get('old_index') is not None:
            candidates.append(dict(index=breakeven['old_index'], price=breakeven['old_price'],
                                   start=breakeven.get('old_start') or 0))
        for candidate in candidates:
            if fill is not None:
                break
            fill = next((log for log in matching_logs(BOOK,(EXECUTE_STOP, EXECUTE_STOP_V3),
                                                    max(start or 0, candidate.get('start') or 0))
                         if words(log)[:2] == [candidate['index'],PRODUCT]
                         and words(log)[4] == candidate['price']
                         and words(log)[3] == int(self.state['last_open']['long'])), None)
        if fill is None:
            raise RuntimeError('Awaiting confirmed KiloEx closing event')
        fill_hash = fill['transactionHash']
        receipt = rpc('eth_getTransactionReceipt', fill_hash)
        if not receipt or receipt.get('status') != '0x1':
            raise RuntimeError('Awaiting successful keeper settlement receipt')
        if not any(log.get('logIndex') == fill.get('logIndex')
                   and log['address'].lower() == fill['address'].lower()
                   and log['topics'] == fill['topics'] and log['data'] == fill['data']
                   for log in receipt['logs']):
            raise RuntimeError('KiloEx close event missing from settlement receipt')
        block = rpc('eth_getBlockByNumber', receipt['blockNumber'], False)
        if not block or block.get('hash') != receipt.get('blockHash'):
            raise RuntimeError('KiloEx settlement block could not be verified')
        transfers = [int(log['data'],16) for log in receipt['logs']
                     if log['address'].lower() == U and len(log['topics']) == 3
                     and log['topics'][0] == DEPOSIT_TOPICS[0]
                     and log['topics'][2] == WALLET_TOPIC]
        # Do not attribute a batched or ambiguous credit to one close.
        credit = transfers[0] if len(transfers) == 1 else 0
        entry_cost = self.state.get('last_open', {}).get('cost')
        native = fill['address'].lower() == BOOK
        breakeven = self.state.get('breakeven') or {}
        reason = order['reason'] if not native else (
            'Breakeven stop' if breakeven.get('done') and words(fill)[4] == breakeven.get('price')
            else 'Native stop loss')
        return dict(time=datetime.fromtimestamp(int(block['timestamp'],16), timezone.utc).isoformat(),
                    tx=fill_hash, open_tx=self.state.get('last_open', {}).get('tx'),
                    credit=credit, cost=entry_cost,
                    pnl=None if entry_cost is None or not credit else credit-entry_cost,
                    confirmed=bool(credit), reason=reason,
                    fill_price=words(fill)[7] if native else None)

    def record_close(self, order=None, start=None):
        close = self.inspect_close(order, start)
        opened = self.state.get('last_open')
        if opened and opened.get('tx'):
            self.log_history('open', opened)
        self.state['last_close'] = close
        self.log_history('close', close)
        # After a stop (or a manual close) the same side stays blocked until the
        # signal resets; bounce exits and EMA reversals may re-enter.
        side = 1 if (opened or {}).get('long') else -1
        if close['reason'] in ('Native stop loss', 'Breakeven stop', 'Stop loss'):
            self.set_entry_block(side, 'stop')
        elif close['reason'] == 'Manual close':
            self.set_entry_block(side, 'manual')
        self.state.pop('manual_position', None)
        self.state.pop('breakeven', None)
        self.state.pop('breakeven_failed', None)
        if not close['confirmed']:
            self.state['blocked'] = 'Close recorded but a unique USDT payout could not be verified'
        self.persist()

    def settle(self):
        order = self.state.get('order')
        if not order:
            return False
        step = order['step']
        receipt = rpc('eth_getTransactionReceipt', order['hash'])
        if not receipt:
            return True
        self.log_cost(order, receipt)
        if int(receipt['status'],16) != 1:
            if step == 'breakeven_stop':
                # The original stop still protects the position; do not retry the
                # move for this trade and do not block the bot over it.
                self.state['breakeven_failed'] = dict(open_tx=order.get('open_tx'), tx=order['hash'],
                                                      time=now())
                print(f'{now()} Breakeven stop creation reverted; keeping the original stop', flush=True)
            elif step == 'cancel_stop' and order.get('extra'):
                # A replaced stop that refuses to cancel is retried next cycle; the
                # breakeven stop is already live, so this never blocks trading.
                print(f'{now()} Replaced stop cancellation reverted; will retry', flush=True)
            else:
                self.state['blocked'] = f'{step} reverted: {order["hash"]}'
        elif step == 'swap':
            if self.balance != order['target']:
                self.state['blocked'] = 'USDT swap balance differs from exact output'
            else:
                self.state['startup_funded'] = True
        elif step == 'gas_swap':
            self.state.pop('gas', None)
            self.state['gas_last'] = time.time()
            spent = order['balance'] - self.balance if order.get('balance') is not None else None
            self.log_history('gas', dict(time=now(), tx=order['hash'], bnb=order.get('out'), usdt=spent))
            print(f'{now()} BNB gas top-up settled {order["hash"]}', flush=True)
        elif step == 'cancel_stop':
            if stop_order(order['index'])[0]:
                raise RuntimeError('Native stop cancellation is not confirmed')
            if order.get('extra'):
                extra = self.state.get('extra_stops') or []
                self.state['extra_stops'] = [index for index in extra if index != order['index']]
            else:
                self.state.pop('stop',None)
        elif step == 'breakeven_stop':
            self.register_breakeven_stop(receipt, order)
        elif step in ('open','close'):
            direction = 'increase' if step == 'open' else 'decrease'
            if step == 'open' and not self.state.get('stop'):
                self.register_stop(receipt,order)
            if request_active(direction, order['index']):
                return True
            positions = position()
            self.pos = positions[0] if len(positions) == 1 else None
            if len(positions) > 1:
                raise RuntimeError("Multiple KiloEx BNB positions after keeper settlement")
            self.balance = usdt()
            if step == 'open':
                if (not self.pos or self.pos['long'] != order['long']
                        or self.pos['margin'] != order.get('margin', self.margin) or self.pos['leverage'] != self.leverage):
                    self.state['blocked'] = 'Keeper did not confirm expected opening fill'
                else:
                    self.state['last_open'] = dict(self.pos, time=now(), tx=order['hash'], cost=order['balance']-self.balance)
                    self.log_history('open', self.state['last_open'])
                    self.state['entered'] = True
                    self.state['side'] = 1 if self.pos['long'] else -1
                    self.state.pop('reversal', None)
                    self.state.pop('breakeven', None)
                    self.state.pop('breakeven_failed', None)
                    if order.get('reason') == 'Manual open':
                        # A manual position holds through UT bounces; the EMA flip
                        # reversal and the breakeven move still apply to it.
                        self.state['manual_position'] = dict(open_tx=order['hash'], side=self.state['side'])
                    else:
                        self.state.pop('manual_position', None)
            else:
                if self.pos:
                    self.state['blocked'] = 'Keeper did not confirm a full close'
                else:
                    self.record_close(order,int(receipt['blockNumber'],16))
        del self.state['order']
        self.persist()
        return False

    def order(self, step, is_long, reason):
        if step == 'open' and entry_blocked():
            self.status('Entry blocked: KiloEx position or order exists')
            return False
        ef = fee()
        if not 0 < ef <= 2 * 10**14:
            raise RuntimeError('Unexpected KiloEx execution fee')
        for direction in ('increase', 'decrease'):
            index = request_index(direction)
            if index and request_active(direction,index):
                raise RuntimeError(f'Untracked pending KiloEx {direction} request')
        if step == 'open':
            # Consume this closed candle before signing so no retry or restart reuses it.
            self.state['entry_signal'] = self.point.time
            ef, stop_fee = stop_fees()
            trigger = self.price*(10000-self.stop_bps if is_long else 10000+self.stop_bps)//10000
            types = ['uint256','uint256','uint256','bool','uint256','uint256','bytes32','uint256','uint256','bytes']
            margin = self.entry_margin()
            values = [PRODUCT,margin,self.leverage,is_long,
                      self.price*(1005 if is_long else 995)//1000,ef,bytes(32),trigger,0,bytes(1)]
            method, direction = 'createIncreasePositionWithCloseTriggerOrdersV3', 'increase'
            destination, value = TRIGGER, ef+stop_fee
            extra = dict(margin=margin)
        else:
            types = ['uint256','uint256','bool','uint256','uint256','bytes']
            values = [PRODUCT,self.pos['margin'],is_long,
                      self.price*(990 if is_long else 1010)//1000,ef,bytes(1)]
            method, direction = 'createDecreasePositionV3', 'decrease'
            destination, value = K, ef
            trigger = None
            extra = {}
        index = request_index(direction)+1
        self.submit(step, tx(destination,method+'('+','.join(types)+')',types,values,value),
                    index=index, reason=reason, long=is_long, balance=self.balance, trigger=trigger, **extra)
        return True

    def fund(self, required):
        target = required + WEI // 10
        out = target - self.balance
        amounts, = read(P,'getAmountsIn(uint256,address[])',['uint256[]'],
                        ['uint256','address[]'],[out,[B,U]])
        value = (amounts[0]*1005+999)//1000
        if value * self.price > out * SIZE * 103 // 100:
            raise RuntimeError('BNB/USDT swap estimate exceeds oracle value by more than 3%')
        deadline = int(rpc('eth_getBlockByNumber','latest',False)['timestamp'],16)+90
        self.submit('swap',tx(P,'swapETHForExactTokens(uint256,address[],address,uint256)',
                    ['uint256','address[]','address','uint256'],[out,[B,U],W,deadline],value),
                    target=target)

    def top_up_gas(self):
        """While flat, swap USDT for BNB when BNB is below the threshold.

        Returns a status phase when a top-up step was sent or is waiting, else None.
        """
        gas = self.state.get('gas')
        balance = bnb()
        if balance >= self.gas_threshold:
            if gas:
                self.state.pop('gas')
                self.persist()
            return None
        if not gas:
            if time.time() - self.state.get('gas_last', 0) < GAS_COOLDOWN:
                return None
            out = self.gas_target - balance
            amounts, = read(P,'getAmountsIn(uint256,address[])',['uint256[]'],
                            ['uint256','address[]'],[out,[U,B]])
            max_in = (amounts[0]*1005+999)//1000
            if max_in * 100 > out * self.price // SIZE * 103:
                raise RuntimeError('USDT/BNB swap estimate exceeds oracle value by more than 3%')
            required = funded_amount(self.margin, self.leverage, product()[4])
            if self.balance - max_in < required:
                print(f'{now()} Low BNB, but USDT cannot cover a gas top-up and the next entry', flush=True)
                return None
            gas = self.state['gas'] = dict(out=out, max_in=max_in, requested=now())
            self.persist()
        allowance = read(U,'allowance(address,address)',['uint256'],['address','address'],[W,P])[0]
        if allowance < gas['max_in']:
            self.submit('gas_approve',tx(U,'approve(address,uint256)',['address','uint256'],[P,gas['max_in']]))
            return 'BNB gas top-up: USDT approval requested'
        amounts, = read(P,'getAmountsIn(uint256,address[])',['uint256[]'],
                        ['uint256','address[]'],[gas['out'],[U,B]])
        if amounts[0] > gas['max_in']:
            self.state.pop('gas')
            self.persist()
            return 'BNB gas top-up: price moved, re-quoting'
        deadline = int(rpc('eth_getBlockByNumber','latest',False)['timestamp'],16)+90
        self.submit('gas_swap',tx(P,'swapTokensForExactETH(uint256,uint256,address[],address,uint256)',
                    ['uint256','uint256','address[]','address','uint256'],
                    [gas['out'],gas['max_in'],[U,B],W,deadline]),
                    out=gas['out'], balance=self.balance)
        return 'BNB gas top-up: USDT to BNB swap requested'

    def run_once(self, check=False):
        self.position_observed = False
        found = position()
        if len(found) > 1:
            raise RuntimeError('Multiple open KiloEx BNB positions')
        self.pos = found[0] if found else None
        self.position_observed = True
        self.balance = usdt()
        if not check and self.settle():
            self.status('Waiting for on-chain order confirmation')
            return
        if self.state.get('blocked'):
            raise RuntimeError(self.state['blocked'])
        if not check and pending_kilo_request():
            self.status('Holding existing KiloEx order')
            return
        if not self.pos and not check and self.state.get('stop'):
            last_open = self.state.get('last_open', {}).get('time','')
            last_close = self.state.get('last_close', {}).get('time','')
            if last_open > last_close:
                self.record_close()
                if self.state.get('blocked'):
                    raise RuntimeError(self.state['blocked'])
        # A stop replaced at breakeven is cancelled before any signal decision,
        # whether the position is still open or already flat.
        if not check and self.cancel_extra_stop():
            self.status('Cancelling replaced native stop')
            return
        if not self.pos and not check and self.state.get('stop'):
            stop = self.state['stop']
            if stop_order(stop['index'])[0]:
                self.submit('cancel_stop',tx(BOOK,'cancelDecreaseOrder(uint256)',
                            ['uint256'],[stop['index']]),index=stop['index'])
                self.status('Cancelling unused native stop')
                return
            del self.state['stop']
            self.persist()
        if not check and read(U,'allowance(address,address)',['uint256'],
                              ['address','address'],[W,TRIGGER])[0]:
            self.submit('revoke_trigger_allowance',tx(U,'approve(address,uint256)',
                        ['address','uint256'],[TRIGGER,0]))
            self.status('Removing unused USDT allowance')
            return
        if not check and not self.state.get('gas') and read(U,'allowance(address,address)',['uint256'],
                              ['address','address'],[W,P])[0]:
            self.submit('revoke_gas_allowance',tx(U,'approve(address,uint256)',
                        ['address','uint256'],[P,0]))
            self.status('Removing leftover gas top-up USDT allowance')
            return
        self.price = mark()
        stopped = False
        if self.pos:
            sign = 1 if self.pos['long'] else -1
            stopped = sign*(self.pos['price']-self.price)*10000 >= self.pos['price']*self.stop_bps
            native = self.state.get('stop')
            native_live = native and stop_order(native['index'])[0] == PRODUCT
            if stopped and not check and not native_live:
                self.order('close', self.pos['long'], 'Stop loss')
                self.status('Stop close requested')
                return
        cutoff = int(time.time()*1000)//STEP*STEP
        if self.point is None or cutoff != self.point.time:
            self.point = signal()
        side = self.point.side
        desired = self.desired()
        if not check:
            self.refresh_entry_block()
        manual = None if check else self.manual_command()
        if manual and manual['action'] == 'close':
            if not self.pos:
                self.status('Manual close ignored: no open position')
                return
            # A manual close is final: no reversal follows, and the bot waits for a fresh trend.
            self.state.pop('reversal', None)
            self.state.pop('manual_open', None)
            self.persist()
            if self.order('close', self.pos['long'], 'Manual close'):
                self.status('Manual close requested')
            return
        if manual and manual['action'] == 'open':
            if self.pos:
                self.status('Manual open ignored: a position is already open')
                return
            if not side:
                self.status('Manual open ignored: EMA has no side')
                return
            self.state['manual_open'] = dict(side=side, requested=time.time())
            self.persist()
        if check:
            print(json.dumps(dict(position=self.pos, margin=self.margin, next_margin=self.entry_margin(), leverage=self.leverage,
                usdt=self.balance, bnb=bnb(), price=self.price, signal=side, ut_side=self.point.ut_side,
                desired=desired, margin_note=self.margin_note(),
                execution_fee=fee(), native_stop_fees=stop_fees(), stop_breached=stopped)))
            return
        if self.pos:
            if not self.state.get('entered'):
                self.state.update(entered=True, side=sign)
                self.persist()
            if reversal_due(self.pos, self.point, cutoff) and not self.margin_ok:
                # Never half-reverse: keep the position (and its native stop) when the
                # opposite entry could not be opened at the configured margin.
                if native_live:
                    self.status('EMA flip held: opposite entry not allowed at configured margin')
                    return
            elif reversal_due(self.pos, self.point, cutoff):
                # Persist the intent before the close is signed, so a restart resumes
                # the same reversal instead of treating the flat wallet as a new entry.
                self.state['reversal'] = dict(signal_time=self.point.time, side=self.point.side,
                                              from_long=self.pos['long'], requested=now(),
                                              open_tx=self.state.get('last_open', {}).get('tx'))
                self.persist()
                if self.order('close', self.pos['long'], 'EMA reversal'):
                    self.status('EMA reversal: closing position before opposite entry')
                return
            if (getattr(self, 'ut_timing', True) and not self.state.get('manual_position')
                    and side == sign and desired == 0):
                # Countertrend bounce: the EMA trend is intact but the UT wave
                # turned against it. Close and wait flat; re-entry on the same
                # side is allowed as soon as UT realigns (no entry block).
                if self.order('close', self.pos['long'], 'UT bounce exit'):
                    self.status('UT bounce exit: closing until UT realigns with the EMA trend')
                return
            if not native_live:
                self.order('close',self.pos['long'],'Native protection missing')
                self.status('Closing position without verified native protection')
                return
            if desired == sign or self.state.get('manual_position'):
                phase = self.maybe_breakeven(sign)
                if phase:
                    self.status(phase)
                    return
            self.status('Holding existing position; native stop remains active')
            return
        if self.state.get('last_open') and not self.state.get('last_close'):
            raise RuntimeError('Position disappeared outside a tracked close')
        if self.state.get('last_open', {}).get('time','') > self.state.get('last_close', {}).get('time',''):
            raise RuntimeError('Position disappeared outside a tracked close')
        if self.auto_gas:
            phase = self.top_up_gas()
            if phase:
                self.status(phase)
                return
        if not self.margin_ok:
            self.status('Flat, new entries paused: margin below KiloEx documented minimum')
            return
        if self.state.get('reversal'):
            waiting = self.reversal_pending_reason()
            if waiting:
                self.status(f'EMA reversal: {waiting}')
                return
        wanted = self.state.get('manual_open')
        if wanted and (time.time() - wanted['requested'] > MANUAL_MAX_AGE * 3 or wanted['side'] != side):
            self.state.pop('manual_open')
            self.persist()
            wanted = None
            print(f'{now()} Manual open dropped: expired or EMA side changed', flush=True)
        # A manual open follows the EMA side alone; every other entry needs the
        # desired state (EMA trend with UT timing aligned, unless disabled).
        entry_side = wanted['side'] if wanted else desired
        if not wanted:
            block = self.state.get('entry_block') or {}
            if not entry_side or block.get('side') == entry_side or not self.point.allow_open:
                self.status('Flat, waiting for fresh trend')
                return
            if self.point.time == self.state.get('entry_signal'):
                self.status('Flat, entry already used for this closed candle')
                return
        if entry_blocked():
            self.status('Entry blocked: KiloEx position or order exists')
            return
        required = funded_amount(self.entry_margin(), self.leverage, product()[4])
        if self.balance < required:
            if not self.auto_fund_bnb or self.state.get('entered') or self.state.get('startup_funded'):
                self.status('Flat, insufficient USDT for configured margin and fee')
                return
            self.fund(required)
            self.status('BNB to USDT funding swap requested')
            return
        allowance = read(U,'allowance(address,address)',['uint256'],['address','address'],[W,K])[0]
        if allowance != required:
            self.submit('approve',tx(U,'approve(address,uint256)',['address','uint256'],[K,required]))
            self.status('USDT approval requested')
            return
        reason = 'Manual open' if wanted else 'EMA reversal' if self.state.get('reversal') else 'EMA trend'
        if self.order('open', entry_side == 1, reason):
            if wanted:
                self.state.pop('manual_open', None)
                self.persist()
            self.status('Manual open requested' if wanted else 'Opening order requested')

    def reversal_pending_reason(self):
        """Return why an opposite entry must still wait, or None when it may open now."""
        reversal = self.state['reversal']
        closed = self.state.get('last_close') or {}
        if self.state.get('order'):
            return 'waiting for pending bot transaction'
        if (not closed or closed.get('open_tx') != reversal.get('open_tx')
                or closed.get('time', '') < reversal['requested'] or not closed.get('confirmed')):
            return 'waiting for verified close settlement'
        if self.state.get('stop') or self.state.get('extra_stops'):
            return 'waiting for leftover native stop cancellation'
        if entry_blocked():
            return 'waiting until position, pending requests and orders are clear'
        # Recheck against the newest closed 15m candle (refreshed by run_once each candle).
        fresh = self.point
        if fresh is None or fresh.time != int(time.time()*1000)//STEP*STEP:
            fresh = self.point = signal()
        if fresh.side != reversal['side'] or fresh.time < reversal['signal_time']:
            self.state.pop('reversal')
            # The EMA flipped back to the side just closed: wait for a fresh
            # trend change instead of immediately re-entering it.
            self.set_entry_block(fresh.side, 'manual')
            self.persist()
            return 'cancelled, signal no longer valid after the close'
        if self.desired(fresh) != reversal['side']:
            # UT timing has not aligned with the new trend yet; the reversal
            # stays armed and opens when it does.
            return 'waiting for UT Bot alignment'
        if not fresh.allow_open:
            return 'waiting for deferred entry window'
        return None


def reversal_due(pos, point, cutoff):
    """An open position meets an opposite EMA side on the latest closed 15m candle."""
    return ema_flip(pos, point, cutoff)


def ema_flip(pos, point, cutoff):
    if not pos or point is None or point.time != cutoff:
        return False
    return point.side == (-1 if pos['long'] else 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--margin-usdt', type=D, default=D('30'),
                        help='Minimum margin per entry in USDT (default 30)')
    parser.add_argument('--margin-pct', type=D, default=D('60'),
                        help='Size each new entry at this %% of free USDT (default 60, 0 = off); '
                             '--margin-usdt is the minimum')
    parser.add_argument('--leverage', type=D, default=D('10'))
    parser.add_argument('--stop-bps', type=int, default=100)
    parser.add_argument('--breakeven-bps', type=int, default=100,
                        help='Move the native stop to the entry price after this many bps '
                             'in profit (default 100; 0 disables)')
    parser.add_argument('--no-ut-timing', action='store_true',
                        help='Enter/hold on the EMA trend alone, without UT Bot 30m timing')
    parser.add_argument('--reserve-bnb', type=D, default=D('0.005'))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true', help='Read-only, no key required')
    mode.add_argument('--history-check', action='store_true', help='Read-only close receipt inspection')
    mode.add_argument('--live', action='store_true', help='Enable real on-chain transactions')
    parser.add_argument('--allow-below-documented-min-margin', action='store_true',
                        help='Open new positions with margin under the KiloEx documented 20 USDT minimum')
    parser.add_argument('--auto-fund-bnb', action='store_true', help='Allow a one-time BNB-to-USDT swap')
    parser.add_argument('--auto-gas', action='store_true',
                        help='While flat, swap USDT for BNB when BNB falls below --gas-threshold-bnb')
    parser.add_argument('--gas-threshold-bnb', type=D, default=D('0.007'))
    parser.add_argument('--gas-target-bnb', type=D, default=D('0.015'))
    parser.add_argument('--manual-command-file',
                        help='Read open/close commands from the report page here (off when unset)')
    args = parser.parse_args()
    args.check = args.check or args.history_check
    bot = Bot(args)
    if args.history_check:
        if position() or pending_kilo_request():
            raise RuntimeError('Close inspection requires a flat BNB position and no pending request')
        if not bot.state.get('stop'):
            raise RuntimeError('No unresolved KiloEx stop to inspect')
        print(json.dumps(bot.inspect_close()))
        return
    if args.check:
        if bot.state.get('order'):
            raise RuntimeError('Existing bot transaction in progress')
        bot.run_once(check=True)
        return
    observe_first = True
    while True:
        try:
            if observe_first:
                bot.run_once(check=True)
                observe_first = False
            else:
                bot.run_once()
        except Exception as error:
            print(f'{now()} {error}', flush=True)
            bot.status('Needs attention', str(error))
        time.sleep(5)


if __name__ == '__main__':
    main()
