import unittest

from models import WebhookPayload
from server import _parse_plaintext_webhook
from services.signal_parser import SignalParser


class SignalParserTests(unittest.TestCase):
    def setUp(self):
        self.messages = []
        self.parser = SignalParser(lambda level, message: self.messages.append((level, message)))

    def test_blocks_unresolved_direct_placeholders(self):
        payload = WebhookPayload(action="{{strategy.order.action}}", symbol="{{ticker}}")

        result = self.parser.normalize_payload_sequence(payload)

        self.assertEqual(result, [])
        self.assertEqual(self.messages[-1][0], "ERROR")

    def test_blocks_unknown_direct_action(self):
        payload = WebhookPayload(action="scale_in", symbol="EURUSD")

        result = self.parser.normalize_payload_sequence(payload)

        self.assertEqual(result, [])
        self.assertIn("Unsupported direct action", self.messages[-1][1])

    def test_plain_text_closepart_webhook_is_parsed(self):
        result = _parse_plaintext_webhook("closepart tradeid=2847 part=0.5")

        self.assertEqual(result, {"action": "closepart", "trade_id": 2847, "part": 0.5})

    def test_closepart_normalizes_to_partial_close_signal(self):
        payload = WebhookPayload(action="closepart", tradeid=2847, part=0.5)

        result = self.parser.normalize_payload_sequence(payload)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].action, "close_part")
        self.assertEqual(result[0].trade_id, 2847)
        self.assertEqual(result[0].part, 0.5)

    def test_plain_text_long_alias_uses_symbol_and_slprice(self):
        payload = WebhookPayload(action="long", symbol="NAS100FT", slprice=26454.53, tradeid=2851)

        result = self.parser.normalize_payload_sequence(payload)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].action, "buy")
        self.assertEqual(result[0].symbol, "NAS100FT")
        self.assertEqual(result[0].sl, 26454.53)
        self.assertEqual(result[0].trade_id, 2851)

    def test_blocks_direct_trade_without_symbol(self):
        payload = WebhookPayload(action="buy")

        result = self.parser.normalize_payload_sequence(payload)

        self.assertEqual(result, [])
        self.assertIn("requires a symbol", self.messages[-1][1])

    def test_expands_strategy_reversal(self):
        payload = WebhookPayload(
            action="ignored",
            symbol="BTCUSD",
            market_position="short",
            prev_market_position="long",
        )

        result = self.parser.normalize_payload_sequence(payload)

        self.assertEqual([signal.action for signal in result], ["close_buy", "sell"])

    def test_blocks_strategy_alert_without_symbol(self):
        payload = WebhookPayload(
            action="ignored",
            market_position="short",
            prev_market_position="long",
        )

        result = self.parser.normalize_payload_sequence(payload)

        self.assertEqual(result, [])
        self.assertIn("requires a symbol", self.messages[-1][1])


if __name__ == "__main__":
    unittest.main()
