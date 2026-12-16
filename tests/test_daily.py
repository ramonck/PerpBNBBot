import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kilo_daily  # noqa: E402
from kilo_signals import Candle, STEP  # noqa: E402

NOW = datetime(2026, 12, 14, 15, 10, tzinfo=timezone.utc)          # 12:10 in São Paulo
CUTOFF = int(NOW.timestamp() * 1000) // STEP * STEP
E18, E8 = 10**18, 10**8

HISTORY = [
    dict(kind='open', tx='0xo1', time='2026-12-12T06:02:42+00:00', long=True, price=44812374566,
         margin=30 * E8, leverage=10 * E8, cost=3015 * 10**16),
    dict(kind='close', tx='0xc1', open_tx='0xo1', time='2026-12-14T09:37:05+00:00', reason='Native stop loss',
         credit=26348973040000000000, cost=3015 * 10**16, pnl=-3801026960000000000, confirmed=True,
         fill_price=44345658332),
    dict(kind='open', tx='0xo2', time='2026-12-14T14:07:09+00:00', long=False, price=44706886452,
         margin=10 * E8, leverage=10 * E8, cost=1005 * 10**16),
    # 02:30Z on the 14th is still 23:30 on the 13th in São Paulo (UTC-3).
    dict(kind='gas', tx='0xg1', time='2026-12-14T02:30:00+00:00', bnb=97 * 10**14, usdt=435 * 10**16),
]
STATUS = dict(updated='2026-12-14T15:09:58+00:00', phase='Holding existing position; native stop remains active',
              error=None, trend=-1, price=44806568000, usdt=16398973040000000000, margin=10 * E8,
              leverage=10 * E8, position=dict(product=5, leverage=10 * E8, price=44706886452,
                                              margin=10 * E8, long=False),
              native_stop=dict(index=1, price=45153040936, start=1), history=HISTORY[-2:])


def candles(count):
    first = CUTOFF - (count - 1) * STEP
    return [Candle(first + i * STEP, 447.0, 448.0, 446.0, 447.0 + (i % 7) / 10, 100.0) for i in range(count)]


def fake_signal(window, ut_side=0):
    """Short until 11:00 São Paulo (14:00Z) on the 14th, long after; actions mark the flip."""
    t = window[-1].time
    flip = int(datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc).timestamp() * 1000)
    side = 1 if t >= flip else -1
    return SimpleNamespace(side=side, action='FS / AL' if t == flip else '', allow_open=True,
                           ut_side=ut_side or side)


class DailyDataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.archive = Path(self.temp.name) / 'archive'
        self.out = Path(self.temp.name) / 'out'

    def tearDown(self):
        self.temp.cleanup()

    def build(self, **kw):
        with patch.object(kilo_daily, 'bot_signal', side_effect=fake_signal):
            return kilo_daily.build(STATUS, dict(history=HISTORY), self.archive, self.out,
                                    candles=kw.get('candles', candles(1200)), now=kw.get('now', NOW))

    def read(self, name):
        return json.loads((self.out / name).read_text(encoding='utf-8'))

    def test_days_are_grouped_in_sao_paulo_time_with_pnl_and_gas(self):
        self.build()
        summary = self.read('summary.json')
        days = {d['day']: d for d in summary['days']}
        self.assertEqual(summary['today'], '2026-12-14')
        self.assertEqual(list(days)[0], '2026-12-07')             # 7-day signal backfill sets the first day
        self.assertEqual(days['2026-12-14']['pnl'], -3.80102696)
        self.assertEqual(days['2026-12-14']['closes'], 1)
        self.assertEqual(days['2026-12-14']['opens'], 1)
        self.assertEqual(days['2026-12-13']['gas'], 1)              # 02:30Z is 23:30 on the 13th in São Paulo
        self.assertEqual(days['2026-12-13']['gas_usdt'], 4.35)
        self.assertEqual(days['2026-12-12']['opens'], 1)
        self.assertEqual(days['2026-12-14']['cumulative'], -3.80102696)
        self.assertEqual(days['2026-12-14']['flips'], 1)
        self.assertEqual(days['2026-12-14']['end_side'], 1)
        self.assertEqual(days['2026-12-13']['end_side'], -1)

    def test_day_file_has_candles_events_and_page_units(self):
        self.build()
        day = self.read('day/2026-12-14.json')
        self.assertEqual(len(day['candles']), 49)                   # closes at 00:00 .. 12:00 São Paulo
        flip = [c for c in day['candles'] if c['action']]
        self.assertEqual(len(flip), 1)
        close = next(e for e in day['events'] if e['kind'] == 'close')
        self.assertAlmostEqual(close['price'], 443.45658332)
        self.assertAlmostEqual(close['credit'], 26.34897304)
        self.assertTrue(close['verified'])
        self.assertEqual(close['t'], '2026-12-14T06:37:05-03:00')
        gas = self.read('day/2026-12-13.json')['events'][0]
        self.assertEqual((gas['kind'], gas['bnb'], gas['usdt']), ('gas', 0.0097, 4.35))

    def test_current_position_and_unrealized(self):
        self.build()
        now = self.read('summary.json')['now']
        self.assertEqual(now['position'], dict(long=False, margin=10, leverage=10, entry=447.06886452))
        self.assertAlmostEqual(now['unrealized'], 100 * (448.06568 / 447.06886452 - 1) * -1)
        self.assertAlmostEqual(now['stop'], 451.53040936)

    def test_second_run_only_adds_new_candles_and_keeps_old_day_files(self):
        self.build()
        old = self.out / 'day' / '2026-12-10.json'
        old.write_text('{"day":"2026-12-10","candles":[],"events":[],"kept":true}', encoding='utf-8')
        calls = []
        with patch.object(kilo_daily, 'bot_signal', side_effect=lambda w, ut=0: calls.append(1) or fake_signal(w, ut)):
            kilo_daily.build(STATUS, dict(history=HISTORY), self.archive, self.out,
                             candles=candles(1202), now=NOW)
        self.assertEqual(len(calls), 0)                             # same closed candles: nothing recomputed
        self.assertTrue(json.loads(old.read_text())['kept'])        # old day not rewritten

    def test_unverified_close_has_no_pnl(self):
        rows = [dict(HISTORY[1], confirmed=False, credit=0, pnl=None)]
        with patch.object(kilo_daily, 'bot_signal', side_effect=fake_signal):
            kilo_daily.build(STATUS, dict(history=rows), self.archive, self.out, candles=[], now=NOW)
        day = {d['day']: d for d in self.read('summary.json')['days']}['2026-12-14']
        self.assertEqual((day['pnl'], day['closes'], day['unverified']), (0, 0, 1))
        close = self.read('day/2026-12-14.json')['events'][0]
        self.assertIsNone(close['pnl'])

    def test_fetch_failure_keeps_archive_and_reports_note(self):
        self.build()
        before = json.loads((self.archive / 'signals.json').read_text())
        with patch.object(kilo_daily, 'fetch_candles', side_effect=RuntimeError('offline')):
            kilo_daily.build(STATUS, dict(history=HISTORY), self.archive, self.out, now=NOW)
        self.assertEqual(json.loads((self.archive / 'signals.json').read_text()), before)
        self.assertIn('offline', self.read('summary.json')['note'])
        self.assertEqual(self.read('summary.json')['notes'], [dict(code='signals', detail='offline')])

    def test_network_costs_fees_and_weeks(self):
        tracked = [dict(time='2026-12-14T14:07:09+00:00', tx='0xo2', step='open', ok=True,
                        gas=4 * 10**13, value=6 * 10**13),
                   dict(time='2026-12-14T14:20:00+00:00', tx='0xk1', step='cancel_stop', ok=True,
                        gas=2 * 10**13, value=0)]
        status = dict(STATUS, last_open=HISTORY[2])
        with patch.object(kilo_daily, 'bot_signal', side_effect=fake_signal):
            kilo_daily.build(status, dict(history=HISTORY, costs=tracked), self.archive, self.out,
                             candles=candles(1200), now=NOW)
        summary = self.read('summary.json')
        days = {d['day']: d for d in summary['days']}
        today = days['2026-12-14']
        self.assertAlmostEqual(today['net_bnb'], 0.00012)
        self.assertEqual(today['txs'], 2)
        self.assertGreater(today['net_usd'], 0)
        self.assertAlmostEqual(today['fees'], 0.05)
        self.assertFalse(today['costs_partial'])
        self.assertTrue(days['2026-12-13']['costs_partial'])          # before the bot recorded costs
        self.assertEqual(summary['costs_tracked_from'], '2026-12-14')
        events = self.read('day/2026-12-14.json')['events']
        opened = next(e for e in events if e['kind'] == 'open')
        self.assertAlmostEqual(opened['net_bnb'], 0.0001)
        self.assertAlmostEqual(opened['fee'], 0.05)
        cost = next(e for e in events if e['kind'] == 'cost')
        self.assertEqual((cost['step'], cost['net_bnb']), ('cancel_stop', 0.00002))
        week = {w['start']: w for w in summary['weeks']}['2026-12-14']       # Monday
        self.assertEqual(week['days'], 1)
        self.assertAlmostEqual(week['after_network'], week['pnl'] - week['net_usd'])
        self.assertEqual({w['start'] for w in summary['weeks']}, {'2026-12-07', '2026-12-14'})
        now = summary['now']
        self.assertAlmostEqual(now['open_fee'], 0.05)
        self.assertAlmostEqual(now['estimate'], now['unrealized'] - 0.1)

    def test_old_transactions_are_looked_up_once_and_cached(self):
        tx = '0x' + 'ab' * 32
        rows = [dict(HISTORY[2], tx=tx)]
        replies = {'eth_getTransactionReceipt': dict(status='0x1', gasUsed=hex(300_000), effectiveGasPrice=hex(10**8)),
                   'eth_getTransactionByHash': dict(value=hex(5 * 10**13), gasPrice=hex(10**8))}
        calls = []
        with patch.object(kilo_daily, 'chain', side_effect=lambda m, *a: calls.append(m) or replies[m]):
            for _ in range(2):
                kilo_daily.build(STATUS, dict(history=rows), self.archive, self.out, candles=[], now=NOW)
        self.assertEqual(len(calls), 2)                                  # second run uses the cache
        opened = self.read('day/2026-12-14.json')['events'][0]
        self.assertAlmostEqual(opened['net_bnb'], 0.00008)

    def test_bot_signal_is_the_bots_rule(self):
        from kilo_signals import Signal
        window = candles(500)
        last = Signal(window[-1].time, 0, 0, 0, 0, -1, -1, '')
        with patch.object(kilo_daily, 'defer_conflicting_entries', return_value=iter([last])) as defer, \
             patch.object(kilo_daily, 'ema_scalping', return_value=['p']) as ema:
            point = kilo_daily.bot_signal(window, ut_side=-1)
        self.assertEqual((point.side, point.ut_side), (-1, -1))
        ema.assert_called_once_with(window, confirmation_bars=2, trend_confirm_short_exit=True)
        defer.assert_called_once_with(window, ['p'])


if __name__ == '__main__':
    unittest.main()
