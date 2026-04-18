import queue
import threading
import time

import MetaTrader5 as mt5

from config import load_config
from models import ExecutionSignal, WebhookPayload
from services.broker_execution import BrokerExecutionService
from services.event_logger import EventLogger
from services.lot_sizing import LotSizingEngine
from services.market_utils import format_price, normalize_level
from services.reverse_workflow import ReverseWorkflow
from services.sl_engine import StopLossEngine
from services.symbol_mapper import SymbolMapper
from services.tp_engine import TakeProfitEngine
from services.trailing_engine import TrailingEngine
from services.validation_pipeline import ValidationPipeline


class TaskTypes:
    CONNECT = "connect"
    DISCONNECT = "disconnect"
    EXECUTE = "execute"
    SHUTDOWN = "shutdown"


POSITION_MANAGEMENT_INTERVAL_SEC = 3.0
CONNECTION_WARNING_INTERVAL_SEC = 15.0
RECONNECT_ATTEMPT_INTERVAL_SEC = 5.0


class MT5Manager:
    def __init__(self, log_callback, status_callback):
        self.event_logger = EventLogger(log_callback)
        self.status_cb = status_callback
        self._queue = queue.Queue()
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._connected = False
        self._last_position_management_at = 0.0
        self._last_connection_warning_at = 0.0
        self._last_reconnect_attempt_at = 0.0

        self.broker = BrokerExecutionService(self.log)
        self.symbol_mapper = SymbolMapper()
        self.validation_pipeline = ValidationPipeline()
        self.lot_sizing = LotSizingEngine()
        self.stop_loss_engine = StopLossEngine(self.broker.copy_rates)
        self.take_profit_engine = TakeProfitEngine()
        self.trailing_engine = TrailingEngine()
        self.reverse_workflow = ReverseWorkflow()

        self._worker_thread.start()

    def log(self, level: str, message: str):
        self.event_logger.log(level, message, source="mt5")

    def connect(self):
        self._queue.put((TaskTypes.CONNECT, None))

    def disconnect(self):
        self._queue.put((TaskTypes.DISCONNECT, None))

    def shutdown(self):
        self._queue.put((TaskTypes.SHUTDOWN, None))
        self._worker_thread.join(timeout=2)

    def execute_signal(self, signal: ExecutionSignal):
        self._queue.put((TaskTypes.EXECUTE, signal))

    def _automation_paused(self) -> bool:
        return bool(load_config().get("automation", {}).get("paused", False))

    def execute_payload(self, payload):
        if isinstance(payload, ExecutionSignal):
            self.execute_signal(payload)
            return
        if isinstance(payload, WebhookPayload):
            signal = ExecutionSignal(
                action=payload.action.strip().lower(),
                symbol=payload.symbol,
                raw_symbol=payload.symbol,
                sl=payload.sl,
                tp=payload.tp,
                risk=payload.risk,
                lot=payload.lot,
                market_position=payload.market_position,
                prev_market_position=payload.prev_market_position,
                contracts=payload.contracts,
            )
            self.execute_signal(signal)

    def _worker_loop(self):
        while True:
            try:
                task, data = self._queue.get(timeout=1.0)
            except queue.Empty:
                if self._connected:
                    self._run_periodic_tasks()
                continue

            if task == TaskTypes.SHUTDOWN:
                if self._connected:
                    self.broker.shutdown()
                break
            if task == TaskTypes.CONNECT:
                self._handle_connect()
            elif task == TaskTypes.DISCONNECT:
                self._handle_disconnect()
            elif task == TaskTypes.EXECUTE:
                if self._automation_paused():
                    self.log("WARNING", "Automation paused: queued execution blocked.")
                elif not self._connected:
                    self.log("ERROR", "Cannot execute trade: MT5 is not connected.")
                else:
                    self._handle_execute(data)

            self._queue.task_done()

    def _run_periodic_tasks(self):
        self._check_connection()
        if self._connected and not self._automation_paused():
            self._manage_open_positions()

    def _check_connection(self):
        info = self.broker.terminal_info()
        if info is None or not info.connected:
            now = time.time()
            was_connected = self._connected
            self._connected = False
            if was_connected:
                self.status_cb(False)
            if was_connected or now - self._last_connection_warning_at >= CONNECTION_WARNING_INTERVAL_SEC:
                self.log("WARNING", "MT5 connection lost. Retrying in the background...")
                self._last_connection_warning_at = now
            if now - self._last_reconnect_attempt_at >= RECONNECT_ATTEMPT_INTERVAL_SEC:
                self._last_reconnect_attempt_at = now
                self._handle_connect()

    def _handle_connect(self):
        self.log("INFO", "Initializing MT5 connection...")
        ok = self.broker.initialize()
        if not ok:
            self.log("ERROR", f"MT5 initialization failed. Error code: {self.broker.last_error()}")
            self._connected = False
            self.status_cb(False)
            return
        self._connected = True
        self._last_connection_warning_at = 0.0
        self._last_reconnect_attempt_at = 0.0
        self.status_cb(True)
        self.log("SUCCESS", "Connected to MetaTrader 5 successfully.")

    def _handle_disconnect(self):
        if not self._connected:
            return
        self.broker.shutdown()
        self._connected = False
        self._last_connection_warning_at = 0.0
        self._last_reconnect_attempt_at = 0.0
        self.status_cb(False)
        self.log("INFO", "Disconnected from MetaTrader 5.")

    def _resolve_symbol(self, raw_symbol: str, config_data: dict):
        mapped_symbol = self.symbol_mapper.apply(raw_symbol, config_data)
        if mapped_symbol != raw_symbol:
            self.log("INFO", f"Symbol mapping applied: {raw_symbol} -> {mapped_symbol}")
        return self.broker.resolve_symbol(mapped_symbol)

    def _log_plan_notes(self, symbol: str, notes: list[str]):
        for note in notes:
            self.log("INFO", f"{symbol}: {note}")

    def _build_protection_values(self, signal: ExecutionSignal, config_data: dict, info, action: str, entry_price: float, tick=None):
        stop_loss, auto_sl_applied, sl_notes = self.stop_loss_engine.build(signal, config_data, info, action, entry_price)
        take_profit, auto_tp_applied, tp_notes = self.take_profit_engine.build(
            signal,
            config_data,
            info,
            action,
            entry_price,
            stop_loss,
        )
        sanitized_sl, sanitized_tp, adjustments = self.broker.sanitize_protection_prices(
            info,
            action,
            stop_loss,
            take_profit,
            tick=tick,
        )
        notes = sl_notes + tp_notes + adjustments
        return sanitized_sl, sanitized_tp, auto_sl_applied, auto_tp_applied, notes

    def _close_positions_for_action(self, symbol: str, action: str, config_data: dict) -> int:
        slippage = int(config_data.get("execution", {}).get("slippage", 10) or 10)
        if action == "close_buy":
            self.log("INFO", f"Closing all BUY positions for {symbol}")
            closed = self.broker.close_positions_for_symbol_and_type(symbol, mt5.ORDER_TYPE_BUY, slippage)
            self.log("SUCCESS", f"Closed {closed} BUY positions for {symbol}")
            return closed
        if action == "close_sell":
            self.log("INFO", f"Closing all SELL positions for {symbol}")
            closed = self.broker.close_positions_for_symbol_and_type(symbol, mt5.ORDER_TYPE_SELL, slippage)
            self.log("SUCCESS", f"Closed {closed} SELL positions for {symbol}")
            return closed
        return 0

    def _handle_execute(self, signal: ExecutionSignal):
        action = signal.action.lower()
        config_data = load_config()
        self.event_logger.set_max_events(int(config_data.get("logging", {}).get("max_events", 500) or 500))

        if action == "close_all":
            self.log("INFO", "Received command to close ALL positions.")
            closed = self.broker.close_all_positions(int(config_data.get("execution", {}).get("slippage", 10) or 10))
            if closed:
                self.log("SUCCESS", f"Closed {closed} positions successfully.")
            else:
                self.log("INFO", "No open positions to close.")
            return

        if action in {"close_part", "closepart"}:
            slippage = int(config_data.get("execution", {}).get("slippage", 10) or 10)
            part = float(signal.part or 0.0)
            trade_id = int(signal.trade_id or 0)
            self.log("INFO", f"Received partial close command for ticket {trade_id} with part={part:g}.")
            self.broker.close_position_part(trade_id, part, slippage)
            return

        symbol = self._resolve_symbol(signal.symbol, config_data)
        if not symbol:
            self.log("ERROR", f"Action '{action}' requires a valid resolved symbol. Skipped.")
            return
        
        if symbol != signal.symbol:
            self.log("INFO", f"Resolved signal '{signal.symbol}' to broker symbol '{symbol}'")
        
        signal.symbol = symbol

        if action in {"close_buy", "close_sell"}:
            self._close_positions_for_action(symbol, action, config_data)
            return

        if action not in {"buy", "sell"}:
            self.log("ERROR", f"Unknown action: {action}")
            return

        info, tick, _, entry_price = self.broker.get_market_context(symbol, action)
        if info is None:
            self.log("ERROR", f"Could not fetch symbol info for {symbol}.")
            return
        if entry_price <= 0:
            self.log("ERROR", f"Could not fetch a live {action.upper()} price for {symbol}.")
            return

        positions = self.broker.positions_get() or []
        reverse_close_count = 0
        reverse_symbol_close_count = 0
        if self.reverse_workflow.should_reverse(action, config_data):
            opposite_type = self.reverse_workflow.opposite_type_for_action(action)
            reverse_positions = [position for position in positions if position.symbol == symbol and position.type == opposite_type]
            reverse_close_count = len(reverse_positions)
            reverse_symbol_close_count = len(reverse_positions)

        account_info = self.broker.account_info()
        validation = self.validation_pipeline.validate_entry(
            signal,
            config_data,
            account_info,
            positions,
            info,
            tick,
            reverse_close_count=reverse_close_count,
            reverse_symbol_close_count=reverse_symbol_close_count,
        )
        if not validation.allowed:
            for reason in validation.reasons:
                self.log("WARNING", reason)
            return

        if self.reverse_workflow.should_reverse(action, config_data):
            reverse_action = "close_sell" if action == "buy" else "close_buy"
            self._close_positions_for_action(symbol, reverse_action, config_data)

        stop_loss, take_profit, auto_sl_applied, auto_tp_applied, plan_notes = self._build_protection_values(
            signal,
            config_data,
            info,
            action,
            entry_price,
            tick=tick,
        )
        self._log_plan_notes(symbol, plan_notes)

        lot_decision = self.lot_sizing.calculate(signal, config_data, info, account_info, entry_price, stop_loss)
        lot = lot_decision.lot
        self.log("INFO", lot_decision.rationale)

        execution_cfg = config_data.get("execution", {})
        if auto_sl_applied:
            self.log("INFO", f"Auto SL planned at {format_price(info, stop_loss)} for {symbol}.")
        if auto_tp_applied and take_profit is not None:
            self.log("INFO", f"Auto TP planned at {format_price(info, take_profit)} for {symbol}.")

        self.log("INFO", f"Sending order: {action.upper()} {lot:.2f} {symbol} @ {entry_price:.5f}")
        order_result = self.broker.place_market_order(
            action=action,
            symbol=symbol,
            lot=lot,
            slippage=int(execution_cfg.get("slippage", 10) or 10),
            sl=stop_loss,
            tp=take_profit,
            comment="TV Bridge",
        )
        if not order_result.get("success"):
            self.log("ERROR", order_result.get("message", "Trade failed."))
            return

        fill_mode = order_result.get("fill_mode")
        deferred = order_result.get("deferred_protection", False)
        self.validation_pipeline.mark_trade_executed(signal)
        suffix = ", protection deferred" if deferred else ""
        self.log(
            "SUCCESS",
            f"Trade executed: {action.upper()} {lot:.2f} {symbol} @ {order_result.get('price', entry_price):.5f} "
            f"(fill={fill_mode}{suffix})",
        )

    def _ensure_missing_protection(self, position, config_data: dict) -> bool:
        if self.broker.is_protection_retry_pending(position):
            return False

        info = self.broker.symbol_info(position.symbol)
        if info is None:
            return False

        action = "buy" if position.type == mt5.ORDER_TYPE_BUY else "sell"
        signal = ExecutionSignal(action=action, symbol=position.symbol, raw_symbol=position.symbol)
        computed_sl, computed_tp, _, _, notes = self._build_protection_values(signal, config_data, info, action, position.price_open)

        desired_sl = normalize_level(position.sl) or computed_sl
        desired_tp = normalize_level(position.tp) or computed_tp
        if normalize_level(position.sl) == desired_sl and normalize_level(position.tp) == desired_tp:
            return False

        self._log_plan_notes(position.symbol, notes)
        return self.broker.modify_position_protection(position, desired_sl, desired_tp, "Applied auto protection")

    def _apply_trailing(self, position, config_data: dict) -> bool:
        if self.broker.is_protection_retry_pending(position):
            return False
        info = self.broker.symbol_info(position.symbol)
        tick = self.broker.symbol_info_tick(position.symbol)
        if info is None or tick is None:
            return False

        trailing_decision = self.trailing_engine.build(position, config_data, info, tick)
        if not trailing_decision.should_update:
            return False
        ok = self.broker.modify_position_protection(
            position,
            trailing_decision.sl,
            normalize_level(position.tp),
            "Trailing stop moved",
        )
        if ok:
            sl_str = f"{trailing_decision.sl:.5f}" if trailing_decision.sl is not None else "N/A"
            self.log(
                "INFO",
                f"Trailing stop advanced: {position.symbol} ticket #{position.ticket} "
                f"| new SL = {sl_str} | {trailing_decision.reason}",
            )
        return ok

    def _manage_open_positions(self):
        now = time.time()
        if now - self._last_position_management_at < POSITION_MANAGEMENT_INTERVAL_SEC:
            return
        self._last_position_management_at = now

        config_data = load_config()
        self.event_logger.set_max_events(int(config_data.get("logging", {}).get("max_events", 500) or 500))
        positions = self.broker.positions_get()
        if not positions:
            return

        for position in positions:
            changed = False
            if config_data.get("stop_loss", {}).get("enabled", True) or config_data.get("take_profit", {}).get("enabled", True):
                changed = self._ensure_missing_protection(position, config_data)
            if not changed and config_data.get("trailing", {}).get("enabled", True):
                self._apply_trailing(position, config_data)

    def get_account_snapshot(self) -> dict:
        return self.broker.get_account_snapshot(self._connected)

    def get_positions_snapshot(self) -> list:
        return self.broker.get_positions_snapshot(self._connected)

    def get_recent_events(self, limit: int = 200) -> list[dict]:
        return self.event_logger.snapshot(limit)

    def get_automation_snapshot(self, open_positions: int | None = None) -> dict:
        config_data = load_config()
        automation_paused = bool(config_data.get("automation", {}).get("paused", False))
        if open_positions is None:
            open_positions = len(self.get_positions_snapshot())
        execution_state = "blocked" if automation_paused or not self._connected else ("live" if open_positions else "ready")
        snapshot = self.validation_pipeline.snapshot(config_data)
        execution = config_data.get("execution", {})
        snapshot.update(
            {
                "connected": self._connected,
                "broker_ready": self._connected,
                "mt5_ready": self._connected,
                "automation_paused": automation_paused,
                "execution_state": execution_state,
                "fixed_lot": float(execution.get("fixed_lot", 0.01) or 0.01),
                "risk_percent": float(execution.get("risk_percent", 1.0) or 1.0),
                "hybrid_lot_cap": float(execution.get("hybrid_lot_cap", 0.03) or 0.03),
                "open_positions": open_positions,
                "recent_events": len(self.get_recent_events(limit=500)),
            }
        )
        return snapshot
