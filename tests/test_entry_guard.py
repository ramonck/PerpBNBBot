import unittest
from unittest.mock import patch

import kilo_bot


class EntryGuardTests(unittest.TestCase):
    def test_blocks_existing_position_without_rechecking_orders(self):
        with patch.object(kilo_bot, "position", return_value=[{"long": True}]),              patch.object(kilo_bot, "pending_kilo_request") as pending:
            self.assertTrue(kilo_bot.entry_blocked())
            pending.assert_not_called()

    def test_blocks_pending_market_request(self):
        with patch.object(kilo_bot, "position", return_value=[]),              patch.object(kilo_bot, "pending_kilo_request", return_value=True),              patch.object(kilo_bot, "read") as read:
            self.assertTrue(kilo_bot.entry_blocked())
            read.assert_not_called()

    def test_order_book_and_fail_closed(self):
        with patch.object(kilo_bot, "position", return_value=[]),              patch.object(kilo_bot, "pending_kilo_request", return_value=False),              patch.object(kilo_bot, "read", side_effect=[(1,), (0,), RuntimeError("RPC")]):
            self.assertTrue(kilo_bot.entry_blocked())
            self.assertFalse(kilo_bot.entry_blocked())
            with self.assertRaises(RuntimeError):
                kilo_bot.entry_blocked()


if __name__ == "__main__":
    unittest.main()
