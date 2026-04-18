from typing import Any, Callable, Optional

from models import ExecutionSignal, WebhookPayload


STRATEGY_POSITIONS = {"long", "short", "flat"}
DIRECT_ACTIONS = {"buy", "sell", "close_buy", "close_sell", "close_all", "close_part"}
ACTION_ALIASES = {
    "long": "buy",
    "short": "sell",
    "closepart": "close_part",
    "close_partial": "close_part",
    "partial_close": "close_part",
}
STRATEGY_TRANSITIONS = {
    ("flat", "long"): ("buy",),
    ("flat", "short"): ("sell",),
    ("long", "flat"): ("close_buy",),
    ("short", "flat"): ("close_sell",),
    ("long", "short"): ("close_buy", "sell"),
    ("short", "long"): ("close_sell", "buy"),
}


class SignalParser:
    def __init__(self, log_callback: Optional[Callable[[str, str], None]] = None):
        self._log_callback = log_callback

    def _log(self, level: str, message: str):
        if not self._log_callback:
            return
        try:
            self._log_callback(level, message)
        except Exception:
            pass

    def _contains_unresolved_placeholder(self, value: Any) -> bool:
        return isinstance(value, str) and "{{" in value and "}}" in value

    def _unresolved_fields(self, values: dict[str, Any]) -> list[str]:
        return [
            field_name
            for field_name, field_value in values.items()
            if self._contains_unresolved_placeholder(field_value)
        ]

    def normalize_payload_sequence(
        self,
        payload: WebhookPayload,
        payload_hash: Optional[str] = None,
        source: str = "webhook",
        raw_payload: Optional[dict[str, Any]] = None,
    ) -> list[ExecutionSignal]:
        raw_action = ACTION_ALIASES.get(payload.action.strip().lower(), payload.action.strip().lower())
        unresolved_fields = self._unresolved_fields({"action": payload.action, "symbol": payload.symbol})
        if unresolved_fields:
            self._log(
                "ERROR",
                "TradingView placeholders were not expanded for "
                f"{', '.join(unresolved_fields)}. Paste the JSON into the alert Message field "
                "and recreate the alert after changing the strategy message.",
            )
            return []

        if raw_action == "close_all":
            return [
                ExecutionSignal(
                    action="close_all",
                    symbol=None,
                    raw_symbol=payload.symbol,
                    sl=payload.sl,
                    tp=payload.tp,
                    risk=payload.risk,
                    lot=payload.lot,
                    trade_id=payload.trade_id,
                    part=payload.part,
                    market_position=payload.market_position,
                    prev_market_position=payload.prev_market_position,
                    contracts=payload.contracts,
                    payload_hash=payload_hash,
                    source=source,
                    raw_payload=raw_payload or {},
                )
            ]

        strategy_context_requested = payload.market_position is not None or payload.prev_market_position is not None
        if not strategy_context_requested:
            if raw_action not in DIRECT_ACTIONS:
                self._log(
                    "ERROR",
                    "Unsupported direct action received. Expected one of "
                    f"{', '.join(sorted(DIRECT_ACTIONS | set(ACTION_ALIASES)))}; got {raw_action!r}.",
                )
                return []
            if raw_action == "close_part":
                if not payload.trade_id:
                    self._log("ERROR", "Partial close requires trade_id/tradeid with the MT5 position ticket.")
                    return []
                if payload.part is None or float(payload.part) <= 0:
                    self._log("ERROR", "Partial close requires part greater than 0, for example part=0.5.")
                    return []
                return [
                    ExecutionSignal(
                        action=raw_action,
                        symbol=payload.symbol,
                        raw_symbol=payload.symbol,
                        sl=payload.sl,
                        tp=payload.tp,
                        risk=payload.risk,
                        lot=payload.lot,
                        trade_id=payload.trade_id,
                        part=payload.part,
                        market_position=payload.market_position,
                        prev_market_position=payload.prev_market_position,
                        contracts=payload.contracts,
                        payload_hash=payload_hash,
                        source=source,
                        raw_payload=raw_payload or {},
                    )
                ]
            if raw_action != "close_all" and not payload.symbol:
                self._log(
                    "ERROR",
                    f"Direct action {raw_action!r} requires a symbol. Include symbol or ticker in the TradingView JSON.",
                )
                return []
            return [
                ExecutionSignal(
                    action=raw_action,
                    symbol=payload.symbol,
                    raw_symbol=payload.symbol,
                    sl=payload.sl,
                    tp=payload.tp,
                    risk=payload.risk,
                    lot=payload.lot,
                    trade_id=payload.trade_id,
                    part=payload.part,
                    market_position=payload.market_position,
                    prev_market_position=payload.prev_market_position,
                    contracts=payload.contracts,
                    payload_hash=payload_hash,
                    source=source,
                    raw_payload=raw_payload or {},
                )
            ]

        unresolved_fields = self._unresolved_fields(
            {
                "symbol": payload.symbol,
                "market_position": payload.market_position,
                "prev_market_position": payload.prev_market_position,
            }
        )
        if unresolved_fields:
            self._log(
                "ERROR",
                "TradingView placeholders were not expanded for "
                f"{', '.join(unresolved_fields)}. Paste the JSON into the alert Message field "
                "and recreate the alert after changing the strategy message.",
            )
            return []

        if payload.market_position is None or payload.prev_market_position is None:
            self._log(
                "ERROR",
                "Incomplete strategy alert payload. Include both market_position and prev_market_position "
                "placeholders in the TradingView JSON message.",
            )
            return []

        previous_position = payload.prev_market_position
        current_position = payload.market_position
        if previous_position not in STRATEGY_POSITIONS or current_position not in STRATEGY_POSITIONS:
            self._log(
                "ERROR",
                "Unsupported strategy position values received. Expected long, short, or flat; "
                f"got prev={previous_position!r}, current={current_position!r}.",
            )
            return []

        if not payload.symbol:
            self._log(
                "ERROR",
                "Strategy alert requires a symbol. Include symbol or ticker in the TradingView JSON.",
            )
            return []

        if payload.contracts is not None:
            if self._contains_unresolved_placeholder(payload.contracts):
                self._log(
                    "WARNING",
                    "The TradingView contracts placeholder was not expanded. Execution will continue, "
                    "but recreate the alert after updating the strategy message.",
                )
            else:
                self._log(
                    "INFO",
                    f"TradingView contracts={payload.contracts} received for {payload.symbol or 'unknown symbol'} "
                    "(logged for sizing transparency).",
                )

        normalized_actions = STRATEGY_TRANSITIONS.get((previous_position, current_position))
        if normalized_actions is None:
            if previous_position == current_position == "flat":
                self._log("WARNING", "Strategy alert reported no position change. Nothing to execute.")
            else:
                self._log(
                    "WARNING",
                    "Same-side strategy transitions are not expanded. "
                    f"Received {previous_position} -> {current_position}; scale-in alerts were ignored.",
                )
            return []

        self._log(
            "INFO",
            f"Normalized strategy alert for {payload.symbol or 'unknown symbol'}: "
            f"{previous_position} -> {current_position} => {', '.join(normalized_actions)}",
        )

        return [
            ExecutionSignal(
                action=normalized_action,
                symbol=payload.symbol,
                raw_symbol=payload.symbol,
                sl=payload.sl,
                tp=payload.tp,
                risk=payload.risk,
                lot=payload.lot,
                trade_id=payload.trade_id,
                part=payload.part,
                market_position=payload.market_position,
                prev_market_position=payload.prev_market_position,
                contracts=payload.contracts,
                payload_hash=payload_hash,
                source=source,
                raw_payload=raw_payload or {},
            )
            for normalized_action in normalized_actions
        ]
