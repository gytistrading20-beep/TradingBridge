from typing import Optional

from models import ExecutionSignal
from services.market_utils import format_price, price_distance_from_pips, round_price


class TakeProfitEngine:
    def build(
        self,
        signal: ExecutionSignal,
        config_data: dict,
        info,
        action: str,
        entry_price: float,
        stop_loss: Optional[float],
    ) -> tuple[Optional[float], bool, list[str]]:
        take_profit = config_data.get("take_profit", {})
        notes = []

        if signal.tp is not None:
            explicit_tp = round_price(info, float(signal.tp))
            notes.append(f"Signal take profit accepted at {format_price(info, explicit_tp)}.")
            return explicit_tp, False, notes

        if not take_profit.get("enabled", True):
            notes.append("Auto take profit disabled.")
            return None, False, notes

        mode = take_profit.get("mode", "fixed_pips")
        if mode == "trailing_only":
            notes.append("Take profit left empty because trailing-only mode is enabled.")
            return None, True, notes

        if mode == "risk_reward":
            if stop_loss is None:
                notes.append("Risk:reward take profit unavailable without a stop loss. Take profit left empty.")
                return None, True, notes
            risk_distance = abs(entry_price - stop_loss)
            ratio = float(take_profit.get("risk_reward_ratio", 2.0) or 2.0)
            price = entry_price + (risk_distance * ratio) if action == "buy" else entry_price - (risk_distance * ratio)
            notes.append(f"Risk:reward take profit used at {ratio:.2f}R.")
            return round_price(info, price), True, notes

        distance = price_distance_from_pips(info, take_profit.get("fixed_pips", 20.0))
        if distance <= 0:
            notes.append("Fixed take profit distance was zero. Take profit left empty.")
            return None, True, notes

        price = entry_price + distance if action == "buy" else entry_price - distance
        notes.append(f"Fixed-pip take profit used ({float(take_profit.get('fixed_pips', 20.0)):.1f} pips).")
        return round_price(info, price), True, notes
