from typing import Optional

from models import ExecutionSignal, LotSizingDecision
from services.market_utils import clamp_volume


class LotSizingEngine:
    def _calculate_risk_lot(
        self,
        info,
        account_info,
        entry_price: float,
        stop_loss: Optional[float],
        risk_percent: float,
    ) -> tuple[Optional[float], Optional[float]]:
        if info is None or account_info is None or stop_loss is None:
            return None, None

        tick_size = float(getattr(info, "trade_tick_size", 0.0) or 0.0)
        tick_value = float(getattr(info, "trade_tick_value", 0.0) or 0.0)
        if tick_size <= 0 or tick_value <= 0:
            return None, None

        stop_distance = abs(float(entry_price) - float(stop_loss))
        if stop_distance <= 0:
            return None, None

        risk_amount = float(account_info.balance) * (float(risk_percent) / 100.0)
        stop_points = stop_distance / tick_size
        if stop_points <= 0:
            return None, risk_amount

        raw_lot = risk_amount / (stop_points * tick_value)
        return clamp_volume(info, raw_lot), risk_amount

    def calculate(
        self,
        signal: ExecutionSignal,
        config_data: dict,
        info,
        account_info,
        entry_price: float,
        stop_loss: Optional[float],
    ) -> LotSizingDecision:
        execution = config_data.get("execution", {})
        fixed_lot = float(signal.lot or execution.get("fixed_lot", 0.01) or 0.01)
        lot_mode = str(execution.get("lot_mode", "fixed") or "fixed")
        risk_percent = float(signal.risk or execution.get("risk_percent", 1.0) or 1.0)
        hybrid_cap = float(execution.get("hybrid_lot_cap", fixed_lot) or fixed_lot)

        fixed_lot = clamp_volume(info, fixed_lot)
        hybrid_cap = clamp_volume(info, hybrid_cap)

        if signal.lot is not None:
            return LotSizingDecision(
                lot=fixed_lot,
                mode="signal_override",
                rationale=f"Payload lot override used ({fixed_lot:.2f}).",
            )

        if lot_mode == "fixed":
            return LotSizingDecision(
                lot=fixed_lot,
                mode="fixed",
                rationale=f"Fixed lot mode used ({fixed_lot:.2f}).",
            )

        risk_lot, risk_amount = self._calculate_risk_lot(info, account_info, entry_price, stop_loss, risk_percent)
        if risk_lot is None:
            fallback_mode = "risk_percent_fallback" if lot_mode == "risk_percent" else "hybrid_fallback"
            return LotSizingDecision(
                lot=fixed_lot,
                mode=fallback_mode,
                rationale="Risk-based sizing unavailable because stop loss or symbol risk data was missing. Fixed lot used.",
                risk_amount=risk_amount,
            )

        if lot_mode == "risk_percent":
            return LotSizingDecision(
                lot=risk_lot,
                mode="risk_percent",
                rationale=f"Risk-based lot calculated from {risk_percent:.2f}% account risk.",
                risk_amount=risk_amount,
            )

        hybrid_lot = min(risk_lot, hybrid_cap)
        return LotSizingDecision(
            lot=hybrid_lot,
            mode="hybrid",
            rationale=(
                f"Hybrid sizing used risk lot {risk_lot:.2f} with direct cap {hybrid_cap:.2f}. "
                f"Final lot {hybrid_lot:.2f}."
            ),
            risk_amount=risk_amount,
        )
