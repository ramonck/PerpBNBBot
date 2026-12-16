import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from eth_abi import decode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kilo_bot  # noqa: E402
from kilo_bot import Bot, STEP, SIZE  # noqa: E402
from kilo_signals import Candle, Signal, defer_conflicting_entries, desired_side, ut_bot_series, ut_bot_state  # noqa: E402

NOW_MS = 1_797_000_000_000 // STEP * STEP + 60_000   # one minute after a 15m close
CUTOFF = NOW_MS // STEP * STEP
LONG_POS = dict(product=5, leverage=10 * SIZE, price=600 * SIZE, margin=30 * SIZE, long=True)
SHORT_10 = dict(product=5, leverage=10 * SIZE, price=600 * SIZE, margin=10 * SIZE, long=False)


def point(side, time=CUTOFF, allow_open=True, ut_side=None):
    # UT aligned with the EMA side unless a test says otherwise.
    return Signal(time, 0, 0, 0, 0, side, side, '', allow_open=allow_open,
                  ut_side=side if ut_side is None else ut_side)


class Chain:
    """Fake KiloEx view: one BNB position, pending requests and order-book orders."""

    def __init__(self, pos=None):
        self.pos = pos
        self.pending = False
        self.book_orders = 0
        self.signal = point(-1)
        self.mark = 600 * SIZE
        self.bnb = 10**17
        self.gas_allowance = 0
        self.gas_premium = 1003   # router quote vs oracle, per mille

    def read(self, to, sig, *_):
        if sig.startswith('allowance'):
            spender = _[2][1]
            if to == kilo_bot.U and spender == kilo_bot.TRIGGER:
                return (0,)
            if to == kilo_bot.U and spender == kilo_bot.P:
                return (self.gas_allowance,)
            return (self.allowance,)
        if sig.startswith('getAmountsIn'):
            out = _[2][0]
            return ([out * 600 * self.gas_premium // 1000, out],)
        if sig.startswith('accountOrderSize'):
            return (self.book_orders,)
        raise AssertionError(sig)


class ReversalHarness(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.chain = Chain(dict(LONG_POS))
        self.chain.allowance = 0
        self.orders = []
        self.submits = []
        self.required = 0
        self.funded = []
        self.bot = self.make_bot({
            'entered': True, 'side': 1,
            'last_open': dict(LONG_POS, tx='0xopen1', time='2026-12-14T10:00:00+00:00', cost=30_15 * 10**16),
            'stop': dict(index=7, price=594 * SIZE, start=1)})

    def tearDown(self):
        self.temp.cleanup()

    def make_bot(self, state):
        bot = Bot.__new__(Bot)
        bot.margin, bot.leverage, bot.stop_bps = 10 * SIZE, 10 * SIZE, 100
        bot.breakeven_bps, bot.ut_timing = 100, True
        bot.margin_bps = 0
        bot.manual_file = None
        bot.auto_fund_bnb, bot.reserve, bot.signer = False, 10**15, None
        bot.margin_ok = True   # operator override; the guard has its own tests
        bot.auto_gas, bot.gas_threshold, bot.gas_target = False, 7 * 10**15, 15 * 10**15
        bot.base = Path(self.temp.name)
        bot.path, bot.status_path = bot.base / 'kilo-state.json', bot.base / 'kilo-status.json'
        bot.state, bot.point, bot.price, bot.pos = state, None, None, None
        bot.position_observed, bot.balance = False, None
        bot.persist()
        return bot

    def restart(self):
        return self.make_bot(json.loads(self.bot.path.read_text()))

    def cycle(self, bot=None, stop_live=False):
        bot = bot or self.bot
        chain = self.chain

        def fake_order(step, is_long, reason):
            if step == 'open' and kilo_bot.entry_blocked():
                return False
            if step == 'open':
                bot.state['entry_signal'] = bot.point.time
            self.orders.append((step, is_long, reason, bot.margin if step == 'open' else bot.pos['margin']))
            bot.state['order'] = dict(step=step, hash=f'0x{len(self.orders)}', index=len(self.orders),
                                      reason=reason, long=is_long)
            bot.persist()
            return True

        with ExitStack() as stack:
            p = lambda name, **kw: stack.enter_context(patch.object(kilo_bot, name, **kw))
            p('position', side_effect=lambda: [chain.pos] if chain.pos else [])
            p('usdt', return_value=50 * 10**18)
            p('pending_kilo_request', side_effect=lambda: chain.pending)
            p('read', side_effect=chain.read)
            p('mark', side_effect=lambda: chain.mark)
            p('stop_order', return_value=(5 if stop_live else 0,))
            p('signal', side_effect=lambda: chain.signal)
            p('product', return_value=[0, 0, SIZE, 100 * SIZE, 0, True])
            p('funded_amount', side_effect=lambda *a: self.funded.append(a[0]) or self.required)
            p('bnb', side_effect=lambda: chain.bnb)
            p('rpc', return_value={'timestamp': '0x1'})
            stack.enter_context(patch.object(kilo_bot.time, 'time', return_value=NOW_MS / 1000))
            stack.enter_context(patch.object(bot, 'order', side_effect=fake_order))
            stack.enter_context(patch.object(bot, 'settle', return_value=bool(bot.state.get('order'))))
            stack.enter_context(patch.object(bot, 'submit', side_effect=lambda step, item, **kw:
                                             self.submits.append((step, item))))
            bot.run_once()
        return json.loads(bot.status_path.read_text())['phase']

    def settle_close(self, confirmed=True):
        """Keeper filled our close: wallet flat, close receipt verified (or not)."""
        self.chain.pos = None
        order = self.bot.state.pop('order')
        close = dict(time=kilo_bot.now(), tx='0xclose1', open_tx='0xopen1',
                     credit=31 * 10**18 if confirmed else 0, cost=30_15 * 10**16,
                     pnl=85 * 10**16 if confirmed else None, confirmed=confirmed, reason=order['reason'])
        self.bot.state['last_close'] = close
        if not confirmed:
            self.bot.state['blocked'] = 'Close recorded but a unique USDT payout could not be verified'
        self.bot.persist()

class ReversalTests(ReversalHarness):
    def test_opposite_signal_closes_existing_position_with_its_own_margin(self):
        phase = self.cycle(stop_live=True)
        self.assertEqual(self.orders, [('close', True, 'EMA reversal', 30 * SIZE)])
        self.assertIn('closing position', phase)
        saved = json.loads(self.bot.path.read_text())
        self.assertEqual(saved['reversal']['side'], -1)
        self.assertEqual(saved['reversal']['signal_time'], CUTOFF)

    def test_stale_signal_does_not_reverse(self):
        self.chain.signal = point(-1, time=CUTOFF - STEP)   # not the latest closed candle
        self.bot.point = self.chain.signal
        with patch.object(kilo_bot, 'signal', return_value=self.chain.signal):
            self.assertFalse(kilo_bot.reversal_due(LONG_POS, self.chain.signal, CUTOFF))

    def test_full_reversal_waits_for_every_condition_then_opens_once(self):
        self.cycle(stop_live=True)
        # Close request still in flight, before and after a restart: nothing new.
        self.assertIn('Waiting for on-chain', self.cycle(stop_live=True))
        self.bot = self.restart()
        self.assertIn('Waiting for on-chain', self.cycle(stop_live=True))
        self.assertEqual(len(self.orders), 1)
        self.settle_close()
        # Keeper request still active on KiloEx although our receipt is in: hold.
        self.chain.pending = True
        self.assertIn('Holding existing KiloEx order', self.cycle(stop_live=True))
        self.chain.pending = False
        # Leftover native stop on the order book: cancelled first, no entry.
        self.cycle(stop_live=True)
        self.assertEqual(len(self.orders), 1)
        self.bot.state.pop('stop')
        self.bot.persist()
        # Untracked order still in the KiloEx book: wait.
        self.chain.book_orders = 1
        self.assertIn('orders are clear', self.cycle())
        self.chain.book_orders = 0
        self.chain.allowance = 1   # differs from the exact amount needed
        self.assertIn('USDT approval requested', self.cycle())
        self.assertEqual(len(self.orders), 1)
        self.chain.allowance = 0   # funded_amount is mocked to 0: exact approval now
        phase = self.cycle()
        self.assertEqual(phase, 'Opening order requested')
        self.assertEqual(self.orders[-1], ('open', False, 'EMA reversal', 10 * SIZE))
        # Repeated cycles and a restart with the open in flight do not re-enter.
        self.cycle()
        self.bot = self.restart()
        self.cycle()
        self.assertEqual([o[0] for o in self.orders], ['close', 'open'])
        # Open fills: the same signal repeating later stays a hold.
        self.bot.state.pop('order')
        self.bot.state.pop('reversal')
        self.bot.state.update(side=-1, last_open=dict(SHORT_10, tx='0xopen2', time='2026-12-14T13:05:00+00:00'))
        self.chain.pos = dict(SHORT_10)
        self.bot.state['stop'] = dict(index=8, price=606 * SIZE, start=2)
        self.assertIn('Holding existing position', self.cycle(stop_live=True))
        self.assertEqual(len(self.orders), 2)

    def test_unverified_close_never_opens_opposite(self):
        self.cycle(stop_live=True)
        self.settle_close(confirmed=False)
        self.bot.state.pop('stop')
        with self.assertRaisesRegex(RuntimeError, 'payout could not be verified'):
            self.cycle()
        self.assertEqual([o[0] for o in self.orders], ['close'])

    def test_signal_flips_back_before_open_cancels_reversal(self):
        self.cycle(stop_live=True)
        self.settle_close()
        self.bot.state.pop('stop')
        self.chain.signal = point(1, time=CUTOFF)
        self.bot.point = self.chain.signal
        self.assertIn('no longer valid', self.cycle())
        self.assertNotIn('reversal', self.bot.state)
        self.assertIn('waiting for fresh trend', self.cycle())
        self.assertEqual([o[0] for o in self.orders], ['close'])

    def test_deferred_entry_window_waits_without_cancelling(self):
        self.cycle(stop_live=True)
        self.settle_close()
        self.bot.state.pop('stop')
        self.chain.signal = self.bot.point = point(-1, allow_open=False)
        self.assertIn('deferred entry window', self.cycle())
        self.assertIn('reversal', self.bot.state)
        self.assertEqual([o[0] for o in self.orders], ['close'])


class MarginGuardTests(ReversalHarness):
    def test_flip_is_held_when_new_margin_is_below_documented_minimum(self):
        self.bot.margin_ok = False
        self.assertIn('EMA flip held', self.cycle(stop_live=True))
        self.assertEqual(self.orders, [])
        self.assertNotIn('reversal', self.bot.state)
        status = json.loads(self.bot.status_path.read_text())
        self.assertIn('could not be verified on chain', status['margin_note'])

    def test_flat_wallet_does_not_open_below_documented_minimum(self):
        self.bot.margin_ok = False
        self.chain.pos = None
        self.bot.state.pop('stop')
        self.bot.state['last_close'] = dict(time=kilo_bot.now(), open_tx='0xopen1', confirmed=True)
        self.assertIn('new entries paused', self.cycle())
        self.assertEqual(self.orders, [])

    def test_existing_position_without_native_stop_still_closes(self):
        self.bot.margin_ok = False
        self.cycle(stop_live=False)
        self.assertEqual(self.orders, [('close', True, 'Native protection missing', 30 * SIZE)])


class GasTopUpTests(ReversalHarness):
    """Auto gas: USDT -> BNB top-up while flat."""

    def setUp(self):
        super().setUp()
        self.chain.pos = None
        self.bot.state.pop('stop')
        self.bot.state['last_close'] = dict(time=kilo_bot.now(), open_tx='0xopen1', confirmed=True)
        self.bot.auto_gas = True
        self.bot.reserve = 5 * 10**15
        self.chain.bnb = 53 * 10**14            # 0.0053 BNB, below the 0.007 threshold

    def test_low_bnb_approves_exact_amount_then_swaps_then_settles(self):
        self.assertEqual(self.cycle(), 'BNB gas top-up: USDT approval requested')
        gas = self.bot.state['gas']
        self.assertEqual(gas['out'], 15 * 10**15 - 53 * 10**14)
        self.assertEqual(self.submits[-1][0], 'gas_approve')
        self.assertEqual(self.orders, [])     # no entry while topping up
        # Restart mid-flow keeps the same request.
        self.bot = self.restart()
        self.bot.auto_gas, self.bot.reserve = True, 5 * 10**15   # flags come back from argv
        self.assertEqual(self.bot.state['gas'], gas)
        self.chain.gas_allowance = gas['max_in']
        wallet = '0x' + '45' * 20
        with patch.object(kilo_bot, 'W', wallet):
            self.assertEqual(self.cycle(), 'BNB gas top-up: USDT to BNB swap requested')
        step, item = self.submits[-1]
        self.assertEqual(step, 'gas_swap')
        self.assertEqual(item['to'], kilo_bot.P)
        self.assertEqual(item['value'], hex(0))
        data = bytes.fromhex(item['data'][2:])
        self.assertEqual(data[:4], kilo_bot.keccak(
            text='swapTokensForExactETH(uint256,uint256,address[],address,uint256)')[:4])
        out, max_in, path, to, _ = decode(['uint256', 'uint256', 'address[]', 'address', 'uint256'], data[4:])
        self.assertEqual((out, max_in, to), (gas['out'], gas['max_in'], wallet))
        self.assertEqual([a.lower() for a in path], [kilo_bot.U, kilo_bot.B])
        self.assertLessEqual(max_in, out * 600 * 1009 // 1000)   # 0.3% quote + 0.5% slippage cap
        # Settlement clears the request and starts the cooldown.
        self.bot.state['order'] = dict(step='gas_swap', hash='0xg', out=gas['out'], balance=55 * 10**18)
        self.bot.balance = 50 * 10**18
        with patch.object(kilo_bot, 'rpc', return_value={'status': '0x1'}):
            self.assertFalse(self.bot.settle())
        self.assertNotIn('gas', self.bot.state)
        self.assertIn('gas_last', self.bot.state)
        logged = [row for row in self.bot.state['history'] if row['kind'] == 'gas']
        self.assertEqual(len(logged), 1)
        self.assertEqual((logged[0]['tx'], logged[0]['bnb'], logged[0]['usdt']), ('0xg', gas['out'], 5 * 10**18))

    def test_leftover_router_allowance_is_revoked(self):
        self.chain.gas_allowance = 5
        self.assertEqual(self.cycle(), 'Removing leftover gas top-up USDT allowance')
        self.assertEqual(self.submits[-1][0], 'revoke_gas_allowance')

    def test_enough_bnb_goes_straight_to_entry(self):
        self.chain.bnb = 8 * 10**15
        self.assertEqual(self.cycle(), 'Opening order requested')
        self.assertNotIn('gas', self.bot.state)
        self.assertEqual([s[0] for s in self.submits], [])

    def test_bad_quote_versus_oracle_is_refused(self):
        self.chain.gas_premium = 1040
        with self.assertRaisesRegex(RuntimeError, 'exceeds oracle value'):
            self.cycle()
        self.assertEqual(self.submits, [])
        self.assertNotIn('gas', self.bot.state)

    def test_price_moved_after_approval_requotes(self):
        self.cycle()
        self.chain.gas_allowance = self.bot.state['gas']['max_in']
        self.chain.gas_premium = 1015
        self.assertEqual(self.cycle(), 'BNB gas top-up: price moved, re-quoting')
        self.assertNotIn('gas', self.bot.state)
        self.assertEqual([s[0] for s in self.submits], ['gas_approve'])

    def test_cooldown_skips_top_up(self):
        self.bot.state['gas_last'] = NOW_MS / 1000 - 60
        self.assertEqual(self.cycle(), 'Opening order requested')
        self.assertEqual(self.submits, [])

    def test_top_up_never_eats_next_entry_margin(self):
        self.required = 50 * 10**18 - 10**18   # wallet has 50 USDT; top-up costs ~5.8
        self.cycle()
        self.assertNotIn('gas', self.bot.state)
        self.assertFalse([s for s in self.submits if s[0] in kilo_bot.GAS_STEPS])

    def test_off_by_default(self):
        self.bot.auto_gas = False
        self.assertEqual(self.cycle(), 'Opening order requested')
        self.assertEqual(self.submits, [])

    def test_bad_configuration_rejected(self):
        args = SimpleNamespace(auto_fund_bnb=False, margin_usdt=10, margin_pct=kilo_bot.D('0'),
                               allow_below_documented_min_margin=True,
                               leverage=10, stop_bps=100, reserve_bnb=kilo_bot.D('0.005'), auto_gas=True,
                               gas_threshold_bnb=kilo_bot.D('0.004'), gas_target_bnb=kilo_bot.D('0.015'))
        with patch.object(kilo_bot, 'validate_wallet'), \
             self.assertRaisesRegex(RuntimeError, 'Invalid gas top-up'):
            Bot(args)


class DynamicMarginTests(ReversalHarness):
    def test_share_of_free_usdt_with_configured_minimum(self):
        bot = self.bot
        self.assertEqual(bot.entry_margin(), 10 * SIZE)                     # off: fixed margin
        bot.margin_bps = 4000
        for usdt, margin in (('16.40', '10'), ('50', '20'), ('33.337', '13.33'), (None, '10')):
            bot.balance = None if usdt is None else int(kilo_bot.D(usdt) * 10**18)
            self.assertEqual(bot.entry_margin(), int(kilo_bot.D(margin) * SIZE), usdt)

    def test_open_order_sends_and_records_dynamic_margin(self):
        bot = self.bot
        bot.margin_bps, bot.balance, bot.price = 4000, 50 * 10**18, 600 * SIZE
        bot.point = point(1)
        sent = {}
        with patch.object(kilo_bot, 'entry_blocked', return_value=False), \
             patch.object(kilo_bot, 'fee', return_value=10**14), \
             patch.object(kilo_bot, 'stop_fees', return_value=(10**14, 10**14)), \
             patch.object(kilo_bot, 'request_index', return_value=3), \
             patch.object(kilo_bot, 'request_active', return_value=False), \
             patch.object(kilo_bot, 'tx', side_effect=lambda *a: sent.setdefault('values', a[3])), \
             patch.object(bot, 'submit', side_effect=lambda step, item, **kw: sent.update(kw)):
            self.assertTrue(bot.order('open', True, 'EMA trend'))
        self.assertEqual(sent['values'][1], 20 * SIZE)
        self.assertEqual(sent['margin'], 20 * SIZE)

    def test_entry_funds_the_dynamic_margin(self):
        self.chain.pos = None
        self.bot.state = {}
        self.bot.margin_bps = 4000
        self.chain.signal = point(1)
        with patch.object(kilo_bot, 'entry_blocked', return_value=False):
            self.assertEqual(self.cycle(), 'Opening order requested')
        self.assertEqual(self.funded[-1], 20 * SIZE)                        # 40% of 50 USDT

    def test_settled_open_accepts_the_margin_it_sent(self):
        bot = self.bot
        bot.state['order'] = dict(step='open', hash='0xo', index=1, long=True, margin=20 * SIZE,
                                  balance=50 * 10**18)
        filled = dict(LONG_POS, margin=20 * SIZE)
        with patch.object(kilo_bot, 'rpc', return_value={'status': '0x1'}), \
             patch.object(kilo_bot, 'request_active', return_value=False), \
             patch.object(kilo_bot, 'position', return_value=[filled]), \
             patch.object(kilo_bot, 'usdt', return_value=29 * 10**18):
            self.assertFalse(bot.settle())
        self.assertNotIn('blocked', bot.state)
        self.assertEqual(bot.state['last_open']['margin'], 20 * SIZE)


class SubmitReserveTests(unittest.TestCase):
    def submit(self, step, bnb_balance):
        bot = Bot.__new__(Bot)
        bot.reserve, bot.state = 5 * 10**15, {}
        bot.persist = lambda: None
        bot.signer = MagicMock()
        bot.signer.sign_transaction.return_value = SimpleNamespace(hash=b'\x01' * 32, raw_transaction=b'\x02')
        replies = {'eth_getTransactionCount': '0x1', 'eth_sendRawTransaction': '0x' + '01' * 32}
        with patch.object(kilo_bot, 'rawcall'), \
             patch.object(kilo_bot, 'estimate', return_value=(100_000, 10**8)), \
             patch.object(kilo_bot, 'bnb', return_value=bnb_balance), \
             patch.object(kilo_bot, 'rpc', side_effect=lambda m, *a: replies[m]):
            bot.submit(step, dict(to=kilo_bot.P, data='0x', value=hex(0)))

    def test_gas_steps_may_use_reserve_but_entries_may_not(self):
        self.submit('gas_swap', 3 * 10**15)
        self.submit('gas_approve', 3 * 10**15)
        with self.assertRaisesRegex(RuntimeError, 'Insufficient BNB'):
            self.submit('approve', 3 * 10**15)


class CostBookkeepingTests(unittest.TestCase):
    def setUp(self):
        self.bot = Bot.__new__(Bot)
        self.bot.state = {}

    def test_mined_transaction_records_gas_and_execution_fee_once(self):
        order = dict(step='open', hash='0xa', value=3 * 10**14)
        receipt = dict(status='0x1', gasUsed=hex(500_000), effectiveGasPrice=hex(10**8))
        self.bot.log_cost(order, receipt)
        self.bot.log_cost(order, receipt)
        [row] = self.bot.state['costs']
        self.assertEqual((row['tx'], row['step'], row['ok'], row['gas'], row['value']),
                         ('0xa', 'open', True, 5 * 10**13, 3 * 10**14))

    def test_reverted_transaction_pays_gas_but_gets_value_back(self):
        self.bot.log_cost(dict(step='close', hash='0xb', value=10**14),
                          dict(status='0x0', gasUsed=hex(21_000), effectiveGasPrice=hex(10**8)))
        row = self.bot.state['costs'][0]
        self.assertEqual((row['ok'], row['gas'], row['value']), (False, 21_000 * 10**8, 0))

    def test_malformed_receipt_never_raises(self):
        self.bot.log_cost(dict(step='open', hash='0xc'), dict(status='0x1'))
        self.assertEqual(self.bot.state['costs'], [])


class ManualCommandTests(ReversalHarness):
    def command(self, action, cid='c1', age=0):
        path = Path(self.temp.name) / 'control.json'
        path.write_text(json.dumps(dict(id=cid, action=action, time=NOW_MS / 1000 - age)))
        self.bot.manual_file = path

    def test_manual_close_closes_and_drops_any_reversal(self):
        self.bot.state['reversal'] = dict(side=-1)
        self.chain.signal = point(1)
        self.command('close')
        self.assertEqual(self.cycle(stop_live=True), 'Manual close requested')
        self.assertEqual(self.orders[-1][:3], ('close', True, 'Manual close'))
        self.assertNotIn('reversal', self.bot.state)

    def test_same_command_runs_once_and_stale_commands_are_ignored(self):
        self.chain.signal = point(1)
        self.command('close')
        self.cycle(stop_live=True)
        self.bot.state.pop('order', None)
        self.assertEqual(self.cycle(stop_live=True), 'Holding existing position; native stop remains active')
        self.assertEqual(len(self.orders), 1)
        self.command('close', cid='c2', age=kilo_bot.MANUAL_MAX_AGE + 5)
        self.cycle(stop_live=True)
        self.assertEqual(len(self.orders), 1)

    def test_manual_open_follows_ema_side_without_waiting_for_a_fresh_trend(self):
        self.chain.pos = None
        self.bot.state = {'entered': True, 'side': 1}          # same side as EMA: normally waits
        self.chain.signal = point(1)
        with patch.object(kilo_bot, 'entry_blocked', return_value=False):
            self.assertEqual(self.cycle(), 'Flat, waiting for fresh trend')
            self.command('open')
            self.assertEqual(self.cycle(), 'Manual open requested')
        self.assertEqual(self.orders[-1][:3], ('open', True, 'Manual open'))
        self.assertNotIn('manual_open', self.bot.state)

    def test_manual_open_ignored_with_a_position_or_when_ema_side_changes(self):
        self.chain.signal = point(1)
        self.command('open')
        self.assertEqual(self.cycle(stop_live=True), 'Manual open ignored: a position is already open')
        self.assertEqual(self.orders, [])
        self.chain.pos = None
        self.bot.manual_file = None
        self.bot.state = {'entered': True, 'side': 1, 'manual_open': dict(side=-1, requested=NOW_MS / 1000)}
        with patch.object(kilo_bot, 'entry_blocked', return_value=False):
            self.assertEqual(self.cycle(), 'Flat, waiting for fresh trend')
        self.assertNotIn('manual_open', self.bot.state)
        self.assertEqual(self.orders, [])


class DeferralWindowTests(unittest.TestCase):
    def test_entry_stays_blocked_until_eligible(self):
        points = [Signal(t * STEP, 0, 0, 0, 0, 1 if t else 0, 1 if t else -1, 'AL' if t == 1 else '')
                  for t in range(8)]
        candles = [SimpleNamespace(time=p.time) for p in points]
        reversals = [(STEP, (False, True))] + [(t * STEP, (False, False)) for t in range(2, 8)]
        with patch('kilo_signals.reversal_signals', return_value=reversals):
            got = list(defer_conflicting_entries(candles, points))
        allow = [p.allow_open for p in got]
        self.assertEqual(allow[1:6], [False] * 5)   # 5 candles after the opposing reversal
        self.assertTrue(got[6].allow_open)
        self.assertEqual(got[6].action, 'AL')


class ReportTests(unittest.TestCase):
    def render(self, **overrides):
        now = datetime.now(timezone.utc).isoformat()
        fields = dict(updated=now, phase='ok', error=None, margin=10 * SIZE, leverage=10 * SIZE,
                      price=None, trend=-1, usdt=None, position=None, position_observed=True,
                      native_stop=None, pending={}, last_open=None, last_close=None, history=[])
        fields.update(overrides)
        with tempfile.TemporaryDirectory() as temp:
            src, dst = Path(temp) / 's.json', Path(temp) / 'r.txt'
            src.write_text(json.dumps(fields))
            subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'kilo_report.py'),
                            str(src), str(dst)], check=True)
            return dst.read_text()

    def test_three_states(self):
        o1 = dict(kind='open', tx='0xo1', time='2026-12-14T10:00:00+00:00', long=True)
        c1 = dict(kind='close', tx='0xc1', open_tx='0xo1', time='2026-12-14T11:00:00+00:00',
                  reason='EMA reversal', credit=31 * 10**18, cost=3015 * 10**16, pnl=85 * 10**16, confirmed=True)
        o2 = dict(kind='open', tx='0xo2', time='2026-12-14T11:05:00+00:00', long=False)
        c2 = dict(kind='close', tx='0xc2', open_tx='0xo2', time='2026-12-14T12:00:00+00:00',
                  reason='Native stop loss', credit=0, cost=1005 * 10**16, pnl=None, confirmed=False)
        o3 = dict(kind='open', tx='0xo3', time='2026-12-14T12:05:00+00:00', long=True)
        report = self.render(history=[o1, c1, o2, c2, o3], last_open=o3, last_close=c2,
                             position=dict(long=True, margin=10 * SIZE, leverage=10 * SIZE, price=600 * SIZE))
        self.assertIn('OPEN | LONG opened 2026-12-14T09:05:00-03:00 | open tx 0xo3', report)
        self.assertIn('CLOSED | 2026-12-14T08:00:00-03:00 | EMA reversal | close tx 0xc1', report)
        self.assertIn('Collateral returned to wallet (includes result): 31.00000000 USDT', report)
        self.assertIn('Realized P&L before BNB gas: +0.85000000 USDT', report)
        self.assertIn('CLOSE UNVERIFIED | 2026-12-14T09:00:00-03:00 | Native stop loss | close tx 0xc2', report)
        unverified = report.split('CLOSE UNVERIFIED')[1]
        self.assertNotIn('+0.0', unverified)
        self.assertNotIn('0.00000000', unverified)
        self.assertLess(report.index('0xo3'), report.index('0xc2'))
        self.assertLess(report.index('0xc2'), report.index('0xc1'))

    def test_vanished_position_is_close_unverified(self):
        o1 = dict(kind='open', tx='0xo1', time='2026-12-14T10:00:00+00:00', long=True)
        report = self.render(history=[o1], last_open=o1)
        self.assertIn('CLOSE UNVERIFIED | LONG', report)
        self.assertIn('realized P&L not verified', report)
        self.assertNotIn('Realized P&L before', report)

    def test_confirmed_credit_without_entry_cost_is_not_verified(self):
        c = dict(kind='close', tx='0xc', open_tx='0xo', time='2026-12-14T11:00:00+00:00',
                 reason='EMA reversal', credit=31 * 10**18, cost=None, pnl=None, confirmed=True)
        report = self.render(history=[c], last_close=c)
        self.assertIn('CLOSE UNVERIFIED', report)
        self.assertNotIn('Realized P&L before', report)


class MarginTests(ReversalHarness):
    def test_default_margin_is_thirty_usdt_at_sixty_percent(self):
        with patch.object(sys, 'argv', ['kilo_bot.py', '--check']), \
             patch.object(kilo_bot, 'Bot') as bot:
            bot.return_value.state = {}
            bot.return_value.run_once.return_value = None
            kilo_bot.main()
        args = bot.call_args.args[0]
        self.assertEqual((args.margin_usdt, args.margin_pct), (30, 60))
        self.assertEqual((args.breakeven_bps, args.no_ut_timing), (100, False))

    def test_entry_margin_minimum_and_sixty_percent_examples(self):
        bot = self.bot
        bot.margin, bot.margin_bps = 30 * SIZE, 6000
        for free, margin in ((40, 30), (50, 30), (100, 60), (200, 120)):
            bot.balance = free * 10**18
            self.assertEqual(bot.entry_margin(), margin * SIZE, free)


class UtBotTests(unittest.TestCase):
    def candles(self, prices):
        start = 3600000 * 10000
        return [Candle(start + (i + 1) * STEP, price, price + 1, price - 1, price, 100.0)
                for i, price in enumerate(prices)]

    def test_dual_engine_state_flips_on_crosses(self):
        flat = self.candles([100.0] * 640)
        self.assertEqual(ut_bot_state(flat[:500]), 0)      # ATR-300 warmup not done
        self.assertEqual(ut_bot_state(flat), 1)
        dropped = self.candles([100.0] * 640 + [90.0] * 10)
        self.assertEqual(ut_bot_state(dropped), -1)
        recovered = self.candles([100.0] * 640 + [90.0] * 10 + [130.0] * 10)
        self.assertEqual(ut_bot_state(recovered), 1)
        series = ut_bot_series(recovered)
        self.assertEqual(series[recovered[639].time], 1)
        self.assertEqual(series[recovered[-1].time], 1)

    def test_desired_side_needs_ut_agreement(self):
        self.assertEqual(desired_side(point(1, ut_side=1)), 1)
        self.assertEqual(desired_side(point(1, ut_side=-1)), 0)
        self.assertEqual(desired_side(point(-1, ut_side=0)), 0)


class BounceAndBlockTests(ReversalHarness):
    def test_bounce_exit_then_reentry_when_ut_realigns(self):
        self.chain.signal = point(1, ut_side=-1)           # EMA long, UT short: bounce
        phase = self.cycle(stop_live=True)
        self.assertEqual(self.orders, [('close', True, 'UT bounce exit', 30 * SIZE)])
        self.assertIn('UT bounce exit', phase)
        self.assertNotIn('reversal', self.bot.state)
        self.assertNotIn('entry_block', self.bot.state)
        self.settle_close()
        self.bot.state.pop('stop')
        self.assertIn('waiting for fresh trend', self.cycle())   # still flat while UT disagrees
        self.assertEqual(len(self.orders), 1)
        self.chain.signal = self.bot.point = point(1, ut_side=1)
        self.assertEqual(self.cycle(), 'Opening order requested')
        self.assertEqual(self.orders[-1][:3], ('open', True, 'EMA trend'))

    def test_stop_block_waits_until_desired_passes_through_flat(self):
        self.chain.pos = None
        self.bot.state.pop('stop')
        self.bot.state.update(strategy_v2=True, entry_block=dict(side=1, reason='stop'),
                              last_close=dict(time=kilo_bot.now(), open_tx='0xopen1', confirmed=True))
        self.chain.signal = point(1, ut_side=1)
        self.assertIn('waiting for fresh trend', self.cycle())
        self.assertEqual(self.orders, [])
        self.chain.signal = self.bot.point = point(1, ut_side=-1)   # desired flat: block clears
        self.cycle()
        self.assertNotIn('entry_block', self.bot.state)
        self.chain.signal = self.bot.point = point(1, ut_side=1)
        self.assertEqual(self.cycle(), 'Opening order requested')

    def test_manual_position_holds_through_bounce(self):
        self.bot.state['manual_position'] = dict(open_tx='0xopen1', side=1)
        self.chain.signal = point(1, ut_side=-1)
        self.assertIn('Holding existing position', self.cycle(stop_live=True))
        self.assertEqual(self.orders, [])


class BreakevenTests(ReversalHarness):
    def test_breakeven_creates_new_stop_then_cancels_old(self):
        self.chain.signal = point(1, ut_side=1)
        self.chain.mark = 607 * SIZE                       # +1.17% from the 600 entry
        with patch.object(kilo_bot, 'stop_fees', return_value=(10**14, 10**14)):
            phase = self.cycle(stop_live=True)
        self.assertIn('Breakeven stop requested', phase)
        step, item = self.submits[-1]
        self.assertEqual(step, 'breakeven_stop')
        self.assertEqual(item['to'], kilo_bot.BOOK)
        self.assertEqual(item['value'], hex(10**14))
        data = bytes.fromhex(item['data'][2:])
        self.assertEqual(data[:4], kilo_bot.keccak(
            text='createDecreaseOrderV3(uint256,uint256,bool,uint256,bool,uint256,bytes)')[:4])
        values = decode(['uint256', 'uint256', 'bool', 'uint256', 'bool', 'uint256', 'bytes'], data[4:])
        self.assertEqual(values, (5, 30 * SIZE, True, 600 * SIZE, False, 10**14, b'\x00'))
        # Settlement adopts the new stop and queues the old one for cancellation.
        self.bot.state['order'] = dict(step='breakeven_stop', hash='0xbe', margin=30 * SIZE,
                                       long=True, trigger=600 * SIZE, open_tx='0xopen1')
        words = [9, 5, 30 * SIZE, 1, 600 * SIZE, 0, 10**14, 0]
        log = dict(address=kilo_bot.BOOK,
                   topics=[kilo_bot.topic(kilo_bot.CREATE_STOP), kilo_bot.WALLET_TOPIC],
                   data='0x' + b''.join(w.to_bytes(32, 'big') for w in words).hex())
        receipt = dict(status='0x1', blockNumber='0x10', logs=[log])
        with patch.object(kilo_bot, 'rpc', return_value=receipt):
            self.assertFalse(self.bot.settle())
        self.assertEqual(self.bot.state['stop'], dict(index=9, price=600 * SIZE, start=16))
        self.assertEqual(self.bot.state['extra_stops'], [7])
        self.assertTrue(self.bot.state['breakeven']['done'])
        self.assertEqual(self.bot.state['breakeven']['old_index'], 7)
        # Next cycle cancels the replaced stop before any signal decision.
        self.assertIn('Cancelling replaced native stop', self.cycle(stop_live=True))
        self.assertEqual([s[0] for s in self.submits], ['breakeven_stop', 'cancel_stop'])

    def test_breakeven_disabled_with_zero(self):
        self.bot.breakeven_bps = 0
        self.chain.signal = point(1, ut_side=1)
        self.chain.mark = 607 * SIZE
        self.assertIn('Holding existing position', self.cycle(stop_live=True))
        self.assertEqual(self.submits, [])

    def test_breakeven_revert_and_low_bnb_do_not_block(self):
        self.bot.state['order'] = dict(step='breakeven_stop', hash='0xbe', open_tx='0xopen1')
        with patch.object(kilo_bot, 'rpc', return_value=dict(status='0x0', logs=[])):
            self.assertFalse(self.bot.settle())
        self.assertNotIn('blocked', self.bot.state)
        self.assertEqual(self.bot.state['breakeven_failed']['open_tx'], '0xopen1')
        self.bot.pos, self.bot.price = dict(LONG_POS), 607 * SIZE
        self.bot.state.pop('breakeven_failed')
        with patch.object(kilo_bot, 'stop_fees', return_value=(10**14, 10**14)), \
             patch.object(self.bot, 'submit',
                          side_effect=RuntimeError('Insufficient BNB for transaction and closing reserve')):
            phase = self.bot.maybe_breakeven(1)
        self.assertIn('insufficient BNB', phase)


if __name__ == '__main__':
    unittest.main()
