import unittest
from types import SimpleNamespace

import MetaTrader5 as mt5

from services.broker_execution import BrokerExecutionService


class BrokerProtectionTests(unittest.TestCase):
    def setUp(self):
        self.messages = []
        self.service = BrokerExecutionService(lambda level, message: self.messages.append((level, message)))

    def test_crypto_spread_is_included_when_adjusting_buy_stop(self):
        info = SimpleNamespace(
            point=0.01,
            trade_tick_size=0.01,
            digits=2,
            trade_stops_level=0,
            trade_freeze_level=0,
            bid=100.0,
            ask=101.7,
        )
        tick = SimpleNamespace(bid=100.0, ask=101.7)

        sl, tp, adjustments = self.service.sanitize_protection_prices(info, "buy", 99.95, None, tick=tick)

        self.assertAlmostEqual(sl, 98.30)
        self.assertIsNone(tp)
        self.assertEqual(adjustments, ["SL adjusted to 98.30 to satisfy broker stop distance"])

    def test_stop_adjustments_round_away_from_market_tick_grid(self):
        info = SimpleNamespace(
            point=0.01,
            trade_tick_size=0.10,
            digits=2,
            trade_stops_level=0,
            trade_freeze_level=0,
            bid=100.0,
            ask=100.1,
        )
        tick = SimpleNamespace(bid=100.0, ask=100.1)

        buy_sl, _, _ = self.service.sanitize_protection_prices(info, "buy", 99.95, None, tick=tick)
        sell_sl, _, _ = self.service.sanitize_protection_prices(info, "sell", 100.15, None, tick=tick)

        self.assertAlmostEqual(buy_sl, 99.90)
        self.assertAlmostEqual(sell_sl, 100.20)

    def test_adjusted_trailing_stop_never_loosens_existing_stop(self):
        info = SimpleNamespace(point=0.01, trade_tick_size=0.01, digits=2)
        buy_position = SimpleNamespace(type=mt5.ORDER_TYPE_BUY, sl=100.0)
        sell_position = SimpleNamespace(type=mt5.ORDER_TYPE_SELL, sl=100.0)

        self.assertTrue(self.service._would_loosen_position_sl(buy_position, 99.98, info))
        self.assertFalse(self.service._would_loosen_position_sl(buy_position, 100.02, info))
        self.assertTrue(self.service._would_loosen_position_sl(sell_position, 100.02, info))
        self.assertFalse(self.service._would_loosen_position_sl(sell_position, 99.98, info))

    def test_partial_close_uses_ticket_and_fractional_volume(self):
        class PartialCloseService(BrokerExecutionService):
            def __init__(self):
                super().__init__(lambda level, message: None)
                self.sent_requests = []

            def positions_get(self, symbol=None):
                return [
                    SimpleNamespace(
                        ticket=2847,
                        symbol="BTCUSD",
                        type=mt5.ORDER_TYPE_BUY,
                        volume=2.0,
                    )
                ]

            def symbol_info(self, symbol):
                return SimpleNamespace(volume_step=0.01, volume_min=0.01, volume_max=100.0)

            def symbol_info_tick(self, symbol):
                return SimpleNamespace(bid=75000.0, ask=75001.0)

            def _send_deal_request(self, request):
                self.sent_requests.append(dict(request))
                return SimpleNamespace(retcode=mt5.TRADE_RETCODE_DONE), request.get("type_filling")

        service = PartialCloseService()

        result = service.close_position_part(2847, 0.5, 10)

        self.assertTrue(result)
        self.assertEqual(len(service.sent_requests), 1)
        request = service.sent_requests[0]
        self.assertEqual(request["position"], 2847)
        self.assertEqual(request["symbol"], "BTCUSD")
        self.assertEqual(request["volume"], 1.0)
        self.assertEqual(request["type"], mt5.ORDER_TYPE_SELL)
        self.assertEqual(request["price"], 75000.0)

    def test_partial_close_can_match_mt5_position_identifier(self):
        class IdentifierCloseService(BrokerExecutionService):
            def __init__(self):
                super().__init__(lambda level, message: None)
                self.sent_requests = []

            def positions_get(self, symbol=None):
                return [
                    SimpleNamespace(
                        ticket=90001,
                        identifier=2852,
                        symbol="NAS100ft",
                        type=mt5.ORDER_TYPE_SELL,
                        volume=0.2,
                    )
                ]

            def symbol_info(self, symbol):
                return SimpleNamespace(volume_step=0.01, volume_min=0.01, volume_max=100.0)

            def symbol_info_tick(self, symbol):
                return SimpleNamespace(bid=26454.0, ask=26455.0)

            def _send_deal_request(self, request):
                self.sent_requests.append(dict(request))
                return SimpleNamespace(retcode=mt5.TRADE_RETCODE_DONE), request.get("type_filling")

        service = IdentifierCloseService()

        result = service.close_position_part(2852, 0.5, 10)

        self.assertTrue(result)
        request = service.sent_requests[0]
        self.assertEqual(request["position"], 90001)
        self.assertEqual(request["volume"], 0.1)
        self.assertEqual(request["type"], mt5.ORDER_TYPE_BUY)
        self.assertEqual(request["price"], 26455.0)

    def test_missing_partial_close_logs_visible_position_ids(self):
        messages = []

        class MissingCloseService(BrokerExecutionService):
            def __init__(self):
                super().__init__(lambda level, message: messages.append((level, message)))

            def positions_get(self, symbol=None):
                return [
                    SimpleNamespace(
                        ticket=90001,
                        identifier=2852,
                        symbol="NAS100ft",
                        type=mt5.ORDER_TYPE_SELL,
                        volume=0.2,
                    )
                ]

        service = MissingCloseService()

        result = service.close_position_part(2853, 0.5, 10)

        self.assertFalse(result)
        self.assertIn("ticket=90001", messages[-1][1])
        self.assertIn("identifier=2852", messages[-1][1])


if __name__ == "__main__":
    unittest.main()
