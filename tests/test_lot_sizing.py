import unittest
from types import SimpleNamespace

from models import ExecutionSignal
from services.lot_sizing import LotSizingEngine


class LotSizingTests(unittest.TestCase):
    def test_hybrid_cap_is_respected_even_when_fixed_lot_is_higher(self):
        engine = LotSizingEngine()
        info = SimpleNamespace(
            trade_tick_size=0.0001,
            trade_tick_value=1.0,
            volume_step=0.01,
            volume_min=0.01,
            volume_max=100.0,
        )
        account = SimpleNamespace(balance=10000.0)
        signal = ExecutionSignal(action="buy", symbol="EURUSD", raw_symbol="EURUSD")
        config_data = {
            "execution": {
                "lot_mode": "hybrid",
                "fixed_lot": 1.0,
                "risk_percent": 1.0,
                "hybrid_lot_cap": 0.25,
            }
        }

        result = engine.calculate(
            signal=signal,
            config_data=config_data,
            info=info,
            account_info=account,
            entry_price=1.2000,
            stop_loss=1.1900,
        )

        self.assertEqual(result.mode, "hybrid")
        self.assertEqual(result.lot, 0.25)


if __name__ == "__main__":
    unittest.main()
