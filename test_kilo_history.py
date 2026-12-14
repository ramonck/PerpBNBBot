import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import kilo_bot as bot
from kilo_bot import Bot


def abi(*values):
    return '0x' + ''.join(f'{word:064x}' for word in values)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.bot = Bot.__new__(Bot)
        self.bot.state = {'stop': {'price': 44353070280, 'index': 0, 'start': 5},
                          'last_open': {'tx': '0x123', 'cost': 30150000000000000000, 'long': True}}
        self.fill = dict(address=bot.BOOK, transactionHash='0xabc', logIndex='0x2',
                         topics=[bot.topic(bot.EXECUTE_STOP_V3), bot.WALLET_TOPIC],
                         data=abi(0,5,30000000000,1,44353070280,0,1,44345658332,288,0))
        self.receipt = dict(status='0x1', blockNumber='0x64', blockHash='0xbeef', logs=[
            self.fill, dict(address=bot.U, topics=[bot.DEPOSIT_TOPICS[0], '0xabc', bot.WALLET_TOPIC],
                            data=abi(26348973040000000000))])
        self.block = dict(hash='0xbeef', timestamp=hex(1797241025))

    def inspected(self):
        with patch.object(bot,'matching_logs', return_value=iter([self.fill])) as matching, \
             patch.object(bot,'rpc',side_effect=[self.receipt,self.block]):
            close = self.bot.inspect_close()
            self.assertIn(bot.EXECUTE_STOP_V3, matching.call_args.args[1])
            self.assertIn(bot.EXECUTE_STOP, matching.call_args.args[1])
        return close

    def test_v3_stop_records_payout_separately_from_pnl(self):
        close = self.inspected()
        self.assertEqual(close['reason'],'Native stop loss')
        self.assertEqual(close['fill_price'],44345658332)
        self.assertEqual(close['pnl'],-3801026960000000000)
        with patch.object(self.bot,'inspect_close',return_value=close), patch.object(self.bot,'persist'):
            self.bot.record_close()
            self.bot.record_close()
        self.assertEqual([entry['kind'] for entry in self.bot.state['history']], ['open','close'])

    def test_reverted_receipt_does_not_confirm_close(self):
        self.receipt['status'] = '0x0'
        with patch.object(bot,'matching_logs',return_value=iter([self.fill])), \
             patch.object(bot,'rpc',return_value=self.receipt):
            with self.assertRaisesRegex(RuntimeError,'successful keeper'):
                self.bot.inspect_close()

    def test_wrong_stop_is_ignored(self):
        self.fill['data'] = abi(1,5,30000000000,1,44353070280,0,1,44345658332,288,0)
        with patch.object(bot,'matching_logs',return_value=iter([self.fill])), \
             patch.object(bot,'rpc') as rpc:
            with self.assertRaisesRegex(RuntimeError,'confirmed KiloEx closing event'):
                self.bot.inspect_close()
            rpc.assert_not_called()

    def test_missing_payout_does_not_report_zero_or_total_loss(self):
        self.receipt['logs'].pop()
        close = self.inspected()
        self.assertFalse(close['confirmed'])
        self.assertIsNone(close['pnl'])

    def test_report_open_unreconciled_and_closed(self):
        now = datetime.now(timezone.utc).isoformat()
        fields = dict(updated=now, phase='Needs attention', error=None,
                      margin=10**9, leverage=10**9, price=None, trend=-1, usdt=None,
                      position=None, position_observed=True, native_stop=None, pending={},
                      last_open=dict(tx='0x123', time=now), last_close=None)
        with tempfile.TemporaryDirectory() as temp:
            src, dst = Path(temp)/'status.json', Path(temp)/'report.txt'
            def render(**overrides):
                src.write_text(json.dumps(dict(fields, **overrides)))
                subprocess.run([sys.executable, str(Path(__file__).with_name('kilo_report.py')),
                                str(src), str(dst)], check=True)
                return dst.read_text()
            self.assertIn('close not reconciled',render())
            self.assertIn('Position: not verified',render(position_observed=False))
            self.assertIn('test signal only',render(position=dict(long=True,margin=10**9,
                         leverage=10**9,price=44345658332),ema_flip=True))
            closed = render(last_close=self.inspected())
            self.assertIn('Latest trade closed',closed)
            self.assertIn('-3.80102696 USDT', closed)
            self.assertIn('26.34897304 USDT',closed)

    def test_ema_flip_requires_fresh_opposite_closed_candle(self):
        self.assertTrue(bot.ema_flip({'long':True}, SimpleNamespace(time=9,side=-1),9))
        self.assertFalse(bot.ema_flip({'long':True}, SimpleNamespace(time=8,side=-1),9))
        self.assertFalse(bot.ema_flip({'long':True}, SimpleNamespace(time=9,side=1),9))
        self.assertTrue(bot.ema_flip({'long':False}, SimpleNamespace(time=9,side=1),9))


if __name__ == '__main__':
    unittest.main()
