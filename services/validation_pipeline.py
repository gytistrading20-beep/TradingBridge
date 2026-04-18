from datetime import datetime
from threading import RLock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from models import ExecutionSignal, ValidationDecision
from services.market_utils import spread_pips


class ValidationPipeline:
    def __init__(self):
        self._lock = RLock()
        self._recent_signals: dict[str, float] = {}
        self._symbol_cooldowns: dict[str, float] = {}
        self._daily_state = {
            "date": None,
            "start_equity": None,
            "peak_equity": None,
        }
        self._stats = {
            "duplicate_blocks": 0,
            "cooldown_blocks": 0,
            "risk_blocks": 0,
            "last_signal": "",
            "last_signal_at": "",
        }

    def _reset_daily_state_if_needed(self, account_info):
        today = datetime.now().date().isoformat()
        current_equity = float(getattr(account_info, "equity", 0.0) or 0.0) if account_info is not None else 0.0
        if self._daily_state["date"] != today:
            self._daily_state["date"] = today
            self._daily_state["start_equity"] = current_equity
            self._daily_state["peak_equity"] = current_equity
        elif current_equity > float(self._daily_state["peak_equity"] or 0.0):
            self._daily_state["peak_equity"] = current_equity

    def _signal_key(self, signal: ExecutionSignal) -> str:
        if signal.payload_hash:
            return signal.payload_hash
        return "|".join(
            [
                signal.action or "",
                signal.symbol or "",
                signal.market_position or "",
                signal.prev_market_position or "",
                signal.contracts or "",
            ]
        )

    def _parse_session_minutes(self, value: str):
        try:
            hour_text, minute_text = str(value or "").split(":", 1)
            hour = int(hour_text)
            minute = int(minute_text)
        except Exception:
            return None

        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return (hour * 60) + minute

    def _session_allowed(self, safeguards: dict) -> bool:
        if not safeguards.get("session_filter_enabled", False):
            return True

        timezone_name = str(safeguards.get("session_timezone", "UTC") or "UTC")
        try:
            timezone = ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError:
            timezone = ZoneInfo("UTC")

        now = datetime.now(timezone)
        current_minutes = now.hour * 60 + now.minute

        start_minutes = self._parse_session_minutes(safeguards.get("session_start", "00:00"))
        end_minutes = self._parse_session_minutes(safeguards.get("session_end", "23:59"))
        if start_minutes is None or end_minutes is None:
            return True

        if start_minutes <= end_minutes:
            return start_minutes <= current_minutes <= end_minutes
        return current_minutes >= start_minutes or current_minutes <= end_minutes

    def validate_entry(
        self,
        signal: ExecutionSignal,
        config_data: dict,
        account_info,
        positions: list,
        info,
        tick,
        reverse_close_count: int = 0,
        reverse_symbol_close_count: int = 0,
    ) -> ValidationDecision:
        safeguards = config_data.get("safeguards", {})
        with self._lock:
            self._reset_daily_state_if_needed(account_info)
            self._stats["last_signal"] = f"{signal.action.upper()} {signal.symbol or ''}".strip()
            self._stats["last_signal_at"] = datetime.now().strftime("%H:%M:%S")

            reasons = []
            now_ts = datetime.now().timestamp()
            for signal_key in list(self._recent_signals.keys()):
                if now_ts - self._recent_signals[signal_key] > 3600:
                    del self._recent_signals[signal_key]
            for symbol_key in list(self._symbol_cooldowns.keys()):
                if now_ts - self._symbol_cooldowns[symbol_key] > 86400:
                    del self._symbol_cooldowns[symbol_key]

            duplicate_window = int(safeguards.get("duplicate_signal_window_seconds", 5) or 0)
            if duplicate_window > 0:
                signal_key = self._signal_key(signal)
                previous_seen = self._recent_signals.get(signal_key)
                if previous_seen is not None and now_ts - previous_seen < duplicate_window:
                    self._stats["duplicate_blocks"] += 1
                    reasons.append(
                        f"Duplicate signal protection blocked {signal.action.upper()} {signal.symbol} "
                        f"within {duplicate_window}s."
                    )
                self._recent_signals[signal_key] = now_ts

            cooldown_seconds = int(safeguards.get("cooldown_seconds", 15) or 0)
            if cooldown_seconds > 0 and signal.symbol:
                last_trade_at = self._symbol_cooldowns.get(signal.symbol)
                if last_trade_at is not None and now_ts - last_trade_at < cooldown_seconds:
                    self._stats["cooldown_blocks"] += 1
                    reasons.append(
                        f"Cooldown is active for {signal.symbol}. Next entry allowed in "
                        f"{max(int(cooldown_seconds - (now_ts - last_trade_at)), 1)}s."
                    )

            if not self._session_allowed(safeguards):
                reasons.append("Session filter blocked the signal because the current time is outside the allowed window.")

            max_spread = float(safeguards.get("max_spread_pips", 0.0) or 0.0)
            if max_spread > 0 and info is not None and tick is not None:
                current_spread = spread_pips(info, tick)
                if current_spread > max_spread:
                    reasons.append(
                        f"Spread safeguard blocked the trade. Current spread {current_spread:.2f} pips > {max_spread:.2f}."
                    )

            current_open = len(positions)
            current_symbol_open = len([position for position in positions if getattr(position, "symbol", None) == signal.symbol])
            projected_open = current_open - reverse_close_count + 1
            projected_symbol_open = current_symbol_open - reverse_symbol_close_count + 1

            max_open_trades = int(safeguards.get("max_open_trades", 10) or 10)
            if projected_open > max_open_trades:
                reasons.append(f"Max open trades safeguard blocked the trade ({projected_open}/{max_open_trades}).")

            max_symbol_trades = int(safeguards.get("max_trades_per_symbol", 1) or 1)
            if projected_symbol_open > max_symbol_trades:
                reasons.append(
                    f"Max trades per symbol blocked {signal.symbol} ({projected_symbol_open}/{max_symbol_trades})."
                )

            current_equity = float(getattr(account_info, "equity", 0.0) or 0.0) if account_info is not None else 0.0
            start_equity = float(self._daily_state["start_equity"] or current_equity or 0.0)
            peak_equity = float(self._daily_state["peak_equity"] or current_equity or 0.0)

            max_daily_loss = float(safeguards.get("max_daily_loss", 0.0) or 0.0)
            if max_daily_loss > 0 and (start_equity - current_equity) >= max_daily_loss:
                self._stats["risk_blocks"] += 1
                reasons.append(
                    f"Max daily loss safeguard blocked new entries. Drawdown {start_equity - current_equity:.2f} "
                    f">= {max_daily_loss:.2f}."
                )

            equity_protection = float(safeguards.get("equity_protection_percent", 0.0) or 0.0)
            if equity_protection > 0 and peak_equity > 0:
                protected_equity = peak_equity * (1 - (equity_protection / 100.0))
                if current_equity <= protected_equity:
                    self._stats["risk_blocks"] += 1
                    reasons.append(
                        f"Equity protection blocked new entries. Equity {current_equity:.2f} is below "
                        f"the {equity_protection:.2f}% drawdown threshold from peak {peak_equity:.2f}."
                    )

            return ValidationDecision(allowed=not reasons, reasons=reasons)

    def mark_trade_executed(self, signal: ExecutionSignal):
        if not signal.symbol:
            return
        with self._lock:
            self._symbol_cooldowns[signal.symbol] = datetime.now().timestamp()

    def snapshot(self, config_data: dict) -> dict:
        execution = config_data.get("execution", {})
        stop_loss = config_data.get("stop_loss", {})
        take_profit = config_data.get("take_profit", {})
        trailing = config_data.get("trailing", {})
        safeguards = config_data.get("safeguards", {})
        with self._lock:
            return {
                "lot_mode": execution.get("lot_mode", "fixed"),
                "auto_reverse": bool(execution.get("auto_reverse", True)),
                "stop_loss_mode": stop_loss.get("mode", "fixed_pips"),
                "stop_loss_enabled": bool(stop_loss.get("enabled", True)),
                "take_profit_mode": take_profit.get("mode", "fixed_pips"),
                "take_profit_enabled": bool(take_profit.get("enabled", True)),
                "trailing_mode": trailing.get("mode", "fixed"),
                "trailing_enabled": bool(trailing.get("enabled", True)),
                "cooldown_seconds": int(safeguards.get("cooldown_seconds", 0) or 0),
                "max_open_trades": int(safeguards.get("max_open_trades", 0) or 0),
                "max_symbol_trades": int(safeguards.get("max_trades_per_symbol", 0) or 0),
                "duplicate_blocks": int(self._stats["duplicate_blocks"]),
                "cooldown_blocks": int(self._stats["cooldown_blocks"]),
                "risk_blocks": int(self._stats["risk_blocks"]),
                "last_signal": self._stats["last_signal"],
                "last_signal_at": self._stats["last_signal_at"],
            }
