from typing import Callable, Optional

from models import ExecutionSignal
from services.market_utils import format_price, price_distance_from_pips, round_price, timeframe_from_name


class StopLossEngine:
    def __init__(self, copy_rates_provider: Callable[[str, int, int, int], object]):
        self._copy_rates_provider = copy_rates_provider

    def _calculate_atr(self, symbol: str, timeframe_name: str, period: int) -> Optional[float]:
        timeframe = timeframe_from_name(timeframe_name)
        bars_needed = max(period + 5, 20)
        rates = self._copy_rates_provider(symbol, timeframe, 0, bars_needed)
        if rates is None or len(rates) <= period:
            return None

        true_ranges = []
        previous_close = None
        for row in rates:
            high = float(row["high"])
            low = float(row["low"])
            if previous_close is None:
                true_range = high - low
            else:
                true_range = max(high - low, abs(high - previous_close), abs(low - previous_close))
            true_ranges.append(true_range)
            previous_close = float(row["close"])

        if len(true_ranges) < period:
            return None
        atr_values = true_ranges[-period:]
        return sum(atr_values) / len(atr_values)

    def build(
        self,
        signal: ExecutionSignal,
        config_data: dict,
        info,
        action: str,
        entry_price: float,
    ) -> tuple[Optional[float], bool, list[str]]:
        stop_loss = config_data.get("stop_loss", {})
        notes = []

        if signal.sl is not None:
            explicit_sl = round_price(info, float(signal.sl))
            notes.append(f"Signal stop loss accepted at {format_price(info, explicit_sl)}.")
            return explicit_sl, False, notes

        if not stop_loss.get("enabled", True):
            notes.append("Auto stop loss disabled.")
            return None, False, notes

        mode = stop_loss.get("mode", "fixed_pips")
        price = None
        if mode == "atr":
            atr_value = self._calculate_atr(
                signal.symbol or "",
                stop_loss.get("atr_timeframe", "M15"),
                int(stop_loss.get("atr_period", 14) or 14),
            )
            if atr_value is not None:
                distance = float(stop_loss.get("atr_multiplier", 1.5) or 1.5) * atr_value
                price = entry_price - distance if action == "buy" else entry_price + distance
                notes.append(
                    f"ATR stop loss used ({stop_loss.get('atr_period', 14)} bars x {stop_loss.get('atr_multiplier', 1.5)})."
                )
            else:
                notes.append("ATR stop loss unavailable from MT5 history. Falling back to fixed pips.")

        if price is None:
            distance = price_distance_from_pips(info, stop_loss.get("fixed_pips", 10.0))
            if distance > 0:
                price = entry_price - distance if action == "buy" else entry_price + distance
                notes.append(f"Fixed-pip stop loss used ({float(stop_loss.get('fixed_pips', 10.0)):.1f} pips).")

        return (round_price(info, price) if price is not None else None), True, notes
