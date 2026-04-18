import math
import re
import threading
import time
from typing import Callable, Optional

import MetaTrader5 as mt5

from services.market_utils import (
    format_price,
    market_price_from_tick,
    minimum_stop_distance,
    normalize_level,
    point_size,
    protection_step_distance,
    protection_safety_buffer,
    quote_prices,
    round_price_down,
    round_price_up,
)


PROTECTION_PRECHECK_MAX_ATTEMPTS = 6
PROTECTION_SEND_MAX_ATTEMPTS = 3
PROTECTION_RETRY_COOLDOWN_SEC = 20.0
ORDER_CHECK_DONE_RETCODE = 0
TRADE_RETCODE_NO_CHANGES = getattr(mt5, "TRADE_RETCODE_NO_CHANGES", 10025)
TRADE_RETCODE_POSITION_MISSING = 10036


class BrokerExecutionService:
    def __init__(self, log_callback: Callable[[str, str], None]):
        self.log = log_callback
        self._mt5_lock = threading.RLock()
        self._symbol_cache: dict[str, str] = {}
        self._protection_retry_after: dict[int, float] = {}

    def terminal_info(self):
        with self._mt5_lock:
            return mt5.terminal_info()

    def account_info(self):
        with self._mt5_lock:
            return mt5.account_info()

    def last_error(self):
        with self._mt5_lock:
            return mt5.last_error()

    def symbol_info(self, symbol: str):
        with self._mt5_lock:
            return mt5.symbol_info(symbol)

    def symbol_info_tick(self, symbol: str):
        with self._mt5_lock:
            return mt5.symbol_info_tick(symbol)

    def positions_get(self, symbol: Optional[str] = None):
        with self._mt5_lock:
            return mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()

    def copy_rates(self, symbol: str, timeframe, start_pos: int, count: int):
        with self._mt5_lock:
            return mt5.copy_rates_from_pos(symbol, timeframe, start_pos, count)

    def initialize(self) -> bool:
        with self._mt5_lock:
            return bool(mt5.initialize())

    def shutdown(self):
        with self._mt5_lock:
            mt5.shutdown()

    def symbol_select(self, symbol: str, enabled: bool = True) -> bool:
        with self._mt5_lock:
            return bool(mt5.symbol_select(symbol, enabled))

    def _normalize_symbol_key(self, value: str) -> str:
        return re.sub(r"[^A-Z0-9]+", "", str(value or "").upper())

    def resolve_symbol(self, raw_symbol: str) -> Optional[str]:
        if not raw_symbol:
            return None

        raw_symbol_upper = raw_symbol.upper().replace("/", "")
        raw_symbol_key = self._normalize_symbol_key(raw_symbol_upper)

        for cache_key in [raw_symbol_upper, raw_symbol_key]:
            if cache_key and cache_key in self._symbol_cache:
                return self._symbol_cache[cache_key]

        info = self.symbol_info(raw_symbol)
        if info is not None:
            self._symbol_cache[raw_symbol_upper] = info.name
            if raw_symbol_key:
                self._symbol_cache[raw_symbol_key] = info.name
            return info.name

        info_upper = self.symbol_info(raw_symbol_upper)
        if info_upper is not None:
            self._symbol_cache[raw_symbol_upper] = info_upper.name
            if raw_symbol_key:
                self._symbol_cache[raw_symbol_key] = info_upper.name
            return info_upper.name

        self.log("INFO", f"Direct match for {raw_symbol} not found. Scanning broker symbols...")
        with self._mt5_lock:
            symbols = mt5.symbols_get()
        if symbols is None:
            self.log("ERROR", "Failed to get symbols from broker.")
            return None

        normalized_matches = []
        scored_matches = []
        for symbol in symbols:
            symbol_name = str(getattr(symbol, "name", "") or "")
            if not symbol_name:
                continue

            symbol_upper = symbol_name.upper()
            symbol_key = self._normalize_symbol_key(symbol_name)
            description = str(getattr(symbol, "description", "") or "")
            path = str(getattr(symbol, "path", "") or "")
            search_text = f"{symbol_upper} {description.upper()} {path.upper()}"

            if symbol_upper == raw_symbol_upper:
                normalized_matches = [symbol_name]
                break
            if raw_symbol_key and symbol_key == raw_symbol_key:
                normalized_matches.append(symbol_name)
                continue

            score = 0
            if symbol_upper.startswith(raw_symbol_upper) and len(symbol_upper) - len(raw_symbol_upper) <= 6:
                score = max(score, 300 - (len(symbol_upper) - len(raw_symbol_upper)))
            if raw_symbol_key and symbol_key.startswith(raw_symbol_key) and len(symbol_key) - len(raw_symbol_key) <= 6:
                score = max(score, 280 - (len(symbol_key) - len(raw_symbol_key)))
            if raw_symbol_upper in search_text:
                score = max(score, 220)
            if raw_symbol_key and raw_symbol_key in symbol_key:
                score = max(score, 240)

            if score > 0:
                is_visible = bool(getattr(symbol, "visible", False))
                if is_visible:
                    score += 25
                
                # Boost symbols with live price data
                tick = self.symbol_info_tick(symbol_name)
                if tick and (tick.bid > 0 or tick.ask > 0):
                    score += 50
                
                scored_matches.append((score, symbol_name))

        best_match = None
        if normalized_matches:
            best_match = sorted(normalized_matches, key=lambda name: (len(name), name))[0]
            self.log("INFO", f"Resolved symbol '{raw_symbol}' to '{best_match}' via normalized match")
        elif scored_matches:
            scored_matches.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
            best_match = scored_matches[0][1]
            self.log("INFO", f"Resolved symbol '{raw_symbol}' to '{best_match}'")

        if best_match:
            self._symbol_cache[raw_symbol_upper] = best_match
            if raw_symbol_key:
                self._symbol_cache[raw_symbol_key] = best_match
            return best_match

        self.log("ERROR", f"Could not find a valid broker symbol for '{raw_symbol}'")
        return None

    def get_market_context(self, symbol: str, action: str):
        if not self.symbol_select(symbol, True):
            return None, None, None, 0.0
        
        info = None
        tick = None
        price = 0.0
        
        # Retry loop to wait for live ticks (useful for newly selected symbols)
        for attempt in range(4):
            info = self.symbol_info(symbol)
            tick = self.symbol_info_tick(symbol)
            if info is not None:
                price = market_price_from_tick(info, tick, action)
                if price > 0:
                    break
            
            if attempt < 3:
                time.sleep(0.3)
                
        if info is None:
            return None, None, None, 0.0
            
        return info, tick, symbol, price

    def sanitize_protection_prices(
        self,
        info,
        action: str,
        sl: Optional[float],
        tp: Optional[float],
        tick=None,
        extra_buffer: float = 0.0,
    ):
        sl = normalize_level(sl)
        tp = normalize_level(tp)

        point = point_size(info)
        extra_buffer = max(float(extra_buffer or 0.0), 0.0)
        buffer = max(minimum_stop_distance(info) + protection_safety_buffer(info, tick) + extra_buffer, point)
        bid, ask = quote_prices(info, tick)
        if buffer <= 0 or (bid <= 0 and ask <= 0):
            return sl, tp, []

        adjustments = []
        if action == "buy":
            max_sl = round_price_down(info, bid - buffer)
            min_tp = round_price_up(info, max(ask + point + extra_buffer, bid + buffer))
            if sl is not None and sl > max_sl:
                sl = max_sl
                adjustments.append(f"SL adjusted to {format_price(info, sl)} to satisfy broker stop distance")
            if tp is not None and tp < min_tp:
                tp = min_tp
                adjustments.append(f"TP adjusted to {format_price(info, tp)} to stay above market")
        else:
            min_sl = round_price_up(info, ask + buffer)
            max_tp = round_price_down(info, min(bid - point - extra_buffer, ask - buffer))
            if sl is not None and sl < min_sl:
                sl = min_sl
                adjustments.append(f"SL adjusted to {format_price(info, sl)} to satisfy broker stop distance")
            if tp is not None and tp > max_tp:
                tp = max_tp
                adjustments.append(f"TP adjusted to {format_price(info, tp)} to stay below market")

        return sl, tp, adjustments

    def _position_action(self, position_type: int) -> str:
        return "buy" if position_type == mt5.ORDER_TYPE_BUY else "sell"

    def _protection_retry_key(self, position) -> int:
        return int(getattr(position, "ticket", 0) or 0)

    def is_protection_retry_pending(self, position) -> bool:
        retry_key = self._protection_retry_key(position)
        retry_at = self._protection_retry_after.get(retry_key, 0.0)
        if retry_at <= 0:
            return False
        if retry_at <= time.time():
            self._protection_retry_after.pop(retry_key, None)
            return False
        return True

    def _clear_protection_retry(self, position):
        retry_key = self._protection_retry_key(position)
        if retry_key:
            self._protection_retry_after.pop(retry_key, None)

    def _schedule_protection_retry(self, position):
        retry_key = self._protection_retry_key(position)
        if retry_key:
            self._protection_retry_after[retry_key] = time.time() + PROTECTION_RETRY_COOLDOWN_SEC

    def _is_accepted_protection_retcode(self, retcode: Optional[int]) -> bool:
        return retcode in (ORDER_CHECK_DONE_RETCODE, mt5.TRADE_RETCODE_DONE, TRADE_RETCODE_NO_CHANGES)

    def _build_position_protection_request(self, position, sl: Optional[float], tp: Optional[float]) -> dict:
        return {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": position.symbol,
            "position": position.ticket,
            "sl": float(sl or 0.0),
            "tp": float(tp or 0.0),
        }

    def _check_position_protection_request(self, position, sl: Optional[float], tp: Optional[float]):
        request = self._build_position_protection_request(position, sl, tp)
        with self._mt5_lock:
            result = mt5.order_check(request)
        if result is None:
            return None, f"order_check unavailable (last_error={self.last_error()})"
        retcode = getattr(result, "retcode", None)
        return (int(retcode) if retcode is not None else None), getattr(result, "comment", "No response")

    def _would_loosen_position_sl(self, position, candidate_sl: Optional[float], info) -> bool:
        current_sl = normalize_level(getattr(position, "sl", None))
        candidate_sl = normalize_level(candidate_sl)
        if current_sl is None or candidate_sl is None:
            return False

        point = point_size(info)
        if position.type == mt5.ORDER_TYPE_BUY:
            return candidate_sl < current_sl - point
        return candidate_sl > current_sl + point

    def _prepare_position_protection(self, position, sl: Optional[float], tp: Optional[float], extra_buffer: float = 0.0):
        info = self.symbol_info(position.symbol)
        tick = self.symbol_info_tick(position.symbol)
        if info is None:
            return None, None, None, [], -1, "Symbol info unavailable", 0.0, None

        action = self._position_action(position.type)
        base_sl = normalize_level(sl)
        base_tp = normalize_level(tp)
        step = protection_step_distance(info, tick)
        extra_buffer = max(float(extra_buffer or 0.0), 0.0)
        logged_adjustments = []
        last_sl = base_sl
        last_tp = base_tp
        last_retcode = mt5.TRADE_RETCODE_DONE
        last_comment = "Ready"

        for _ in range(PROTECTION_PRECHECK_MAX_ATTEMPTS):
            tick = self.symbol_info_tick(position.symbol)
            candidate_sl, candidate_tp, adjustments = self.sanitize_protection_prices(
                info,
                action,
                base_sl,
                base_tp,
                tick=tick,
                extra_buffer=extra_buffer,
            )
            for adjustment in adjustments:
                if adjustment not in logged_adjustments:
                    logged_adjustments.append(adjustment)

            retcode, comment = self._check_position_protection_request(position, candidate_sl, candidate_tp)
            last_sl, last_tp = candidate_sl, candidate_tp
            last_retcode, last_comment = retcode, comment

            if retcode is None or self._is_accepted_protection_retcode(retcode) or retcode != mt5.TRADE_RETCODE_INVALID_STOPS:
                return info, candidate_sl, candidate_tp, logged_adjustments, retcode, comment, step, extra_buffer

            extra_buffer += step

        return info, last_sl, last_tp, logged_adjustments, last_retcode, last_comment, step, extra_buffer

    def modify_position_protection(self, position, sl: Optional[float], tp: Optional[float], reason: str) -> bool:
        if self.is_protection_retry_pending(position):
            return False

        sl = normalize_level(sl)
        tp = normalize_level(tp)
        if sl is None and tp is None:
            return False

        logged_adjustments = set()
        extra_buffer = 0.0
        last_retcode = -1
        last_comment = "No response"
        last_info = None

        for _ in range(PROTECTION_SEND_MAX_ATTEMPTS):
            info, candidate_sl, candidate_tp, adjustments, check_retcode, check_comment, step, used_extra_buffer = (
                self._prepare_position_protection(position, sl, tp, extra_buffer=extra_buffer)
            )
            if info is None:
                return False

            last_info = info
            for adjustment in adjustments:
                if adjustment not in logged_adjustments:
                    logged_adjustments.add(adjustment)
                    self.log("INFO", f"{reason} for {position.symbol}: {adjustment}")

            if self._would_loosen_position_sl(position, candidate_sl, info):
                self._clear_protection_retry(position)
                return False

            if check_retcode is not None and not self._is_accepted_protection_retcode(check_retcode):
                last_retcode = check_retcode
                last_comment = check_comment
                break

            request = self._build_position_protection_request(position, candidate_sl, candidate_tp)
            with self._mt5_lock:
                result = mt5.order_send(request)

            if result is None:
                self.log("ERROR", f"{reason} failed for {position.symbol}. order_send returned None (last_error={self.last_error()}).")
                self._schedule_protection_retry(position)
                return False

            last_retcode = int(getattr(result, "retcode", -1) or -1)
            last_comment = getattr(result, "comment", "No response")
            if self._is_accepted_protection_retcode(last_retcode):
                self._clear_protection_retry(position)
                if last_retcode == TRADE_RETCODE_NO_CHANGES:
                    return True
                self.log(
                    "SUCCESS",
                    f"{reason} for {position.symbol}: "
                    f"SL={format_price(info, candidate_sl)}, TP={format_price(info, candidate_tp)}",
                )
                return True

            if last_retcode != mt5.TRADE_RETCODE_INVALID_STOPS:
                break

            extra_buffer = used_extra_buffer + step

        if last_retcode == TRADE_RETCODE_POSITION_MISSING:
            self._clear_protection_retry(position)
            return False

        if last_retcode == mt5.TRADE_RETCODE_INVALID_STOPS:
            self._schedule_protection_retry(position)
            self.log(
                "WARNING",
                f"{reason} deferred for {position.symbol}. Retcode: {last_retcode}, Comment: {last_comment}. "
                f"Will retry in {int(PROTECTION_RETRY_COOLDOWN_SEC)}s.",
            )
            return False

        info = last_info or self.symbol_info(position.symbol)
        self._schedule_protection_retry(position)
        self.log(
            "ERROR",
            f"{reason} failed for {position.symbol}. Retcode: {last_retcode}, Comment: {last_comment}. "
            f"Last SL={format_price(info, sl) if info else sl}, TP={format_price(info, tp) if info else tp}",
        )
        return False

    def latest_position_for_symbol_and_type(self, symbol: str, position_type: int):
        positions = self.positions_get(symbol=symbol)
        if not positions:
            return None

        matching_positions = [position for position in positions if position.type == position_type]
        if not matching_positions:
            return None

        def sort_key(position):
            return (
                int(getattr(position, "time_update_msc", 0) or 0),
                int(getattr(position, "time_msc", 0) or 0),
                int(getattr(position, "time_update", 0) or 0),
                int(getattr(position, "time", 0) or 0),
                int(getattr(position, "ticket", 0) or 0),
            )

        matching_positions.sort(key=sort_key, reverse=True)
        return matching_positions[0]

    def _send_deal_request(self, request: dict):
        result = None
        used_fill_mode = None
        for fill_mode in [mt5.ORDER_FILLING_IOC, mt5.ORDER_FILLING_FOK, mt5.ORDER_FILLING_RETURN]:
            request["type_filling"] = fill_mode
            with self._mt5_lock:
                result = mt5.order_send(request)

            if result is None:
                return None, fill_mode

            used_fill_mode = fill_mode
            if result.retcode == mt5.TRADE_RETCODE_DONE:
                return result, used_fill_mode

            if result.retcode in [mt5.TRADE_RETCODE_INVALID_FILL, mt5.TRADE_RETCODE_REJECT]:
                self.log("INFO", f"Fill mode {fill_mode} rejected ({result.retcode}), trying next...")
                continue

            break

        return result, used_fill_mode

    def place_market_order(
        self,
        action: str,
        symbol: str,
        lot: float,
        slippage: int,
        sl: Optional[float] = None,
        tp: Optional[float] = None,
        comment: str = "TV Bridge",
    ) -> dict:
        info, tick, resolved_symbol, price = self.get_market_context(symbol, action)
        if info is None:
            return {"success": False, "message": f"Could not fetch symbol info for {symbol}."}
        if price <= 0:
            return {"success": False, "message": f"Could not fetch a live {action.upper()} price for {symbol}."}

        order_type = mt5.ORDER_TYPE_BUY if action == "buy" else mt5.ORDER_TYPE_SELL
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": resolved_symbol,
            "volume": float(lot),
            "type": order_type,
            "price": price,
            "deviation": int(slippage),
            "magic": 234000,
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
        }
        if sl is not None:
            request["sl"] = float(sl)
        if tp is not None:
            request["tp"] = float(tp)

        result, fill_mode = self._send_deal_request(request)
        if result is None:
            return {
                "success": False,
                "message": f"mt5.order_send() returned None (last_error={self.last_error()}).",
                "price": price,
                "info": info,
                "tick": tick,
            }

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            return {
                "success": True,
                "deferred_protection": False,
                "result": result,
                "price": price,
                "fill_mode": fill_mode,
                "info": info,
                "tick": tick,
            }

        requested_protection = "sl" in request or "tp" in request
        if result.retcode == mt5.TRADE_RETCODE_INVALID_STOPS and requested_protection:
            self.log(
                "WARNING",
                f"Broker rejected inline SL/TP for {resolved_symbol}. Retrying without stops and will apply protection after fill.",
            )
            fallback_request = dict(request)
            fallback_request.pop("sl", None)
            fallback_request.pop("tp", None)
            result, fill_mode = self._send_deal_request(fallback_request)
            if result is None:
                return {
                    "success": False,
                    "message": f"Fallback order_send returned None (last_error={self.last_error()}).",
                    "price": price,
                    "info": info,
                    "tick": tick,
                }
            if result.retcode == mt5.TRADE_RETCODE_DONE:
                position = None
                if sl is not None or tp is not None:
                    position = self.latest_position_for_symbol_and_type(resolved_symbol, order_type)
                    if position is not None:
                        self.modify_position_protection(position, sl, tp, "Applied post-fill protection")
                    else:
                        self.log("WARNING", f"Trade filled for {resolved_symbol}, but no open position was found to attach SL/TP.")
                return {
                    "success": True,
                    "deferred_protection": True,
                    "result": result,
                    "price": price,
                    "fill_mode": fill_mode,
                    "info": info,
                    "tick": tick,
                    "position": position,
                }

        return {
            "success": False,
            "message": f"Trade failed. Retcode: {result.retcode}, Comment: {result.comment}",
            "result": result,
            "price": price,
            "fill_mode": fill_mode,
            "info": info,
            "tick": tick,
        }

    def close_positions_for_symbol_and_type(self, symbol: str, position_type: int, slippage: int) -> int:
        positions = self.positions_get()
        if not positions:
            return 0

        closed_count = 0
        for position in positions:
            if position.symbol.upper() != symbol.upper() or position.type != position_type:
                continue
            tick = self.symbol_info_tick(symbol)
            if tick is None:
                self.log("ERROR", f"Failed to close position {position.ticket} for {symbol}. No live tick available.")
                continue
                
            price = tick.ask if position.type == mt5.ORDER_TYPE_SELL else tick.bid
            close_type = mt5.ORDER_TYPE_BUY if position.type == mt5.ORDER_TYPE_SELL else mt5.ORDER_TYPE_SELL
            
            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": position.volume,
                "type": close_type,
                "position": position.ticket,
                "price": price,
                "deviation": int(slippage),
                "magic": 234000,
                "comment": "TV Bridge Close",
                "type_time": mt5.ORDER_TIME_GTC,
            }
            
            result, _ = self._send_deal_request(request)
            if result and result.retcode == mt5.TRADE_RETCODE_DONE:
                closed_count += 1
            else:
                retcode = result.retcode if result else -1
                comment = getattr(result, "comment", "Unknown Error") if result else "None"
                self.log("ERROR", f"Failed to close position {position.ticket}. Retcode: {retcode}, Msg: {comment}")
        return closed_count

    def _volume_digits(self, volume_step: float) -> int:
        step_text = f"{float(volume_step):.10f}".rstrip("0").rstrip(".")
        return len(step_text.split(".", 1)[1]) if "." in step_text else 0

    def _partial_close_volume(self, info, position_volume: float, part: float) -> float:
        position_volume = float(position_volume or 0.0)
        part = float(part or 0.0)
        if position_volume <= 0 or part <= 0:
            return 0.0

        desired_volume = position_volume * part if part <= 1.0 else part
        volume_step = float(getattr(info, "volume_step", 0.01) or 0.01)
        min_volume = float(getattr(info, "volume_min", volume_step) or volume_step)
        digits = self._volume_digits(volume_step)

        if desired_volume >= position_volume - (volume_step / 2.0):
            return round(position_volume, digits)
        if desired_volume < min_volume:
            return 0.0

        steps = math.floor((desired_volume / volume_step) + 1e-9)
        close_volume = round(steps * volume_step, digits)
        if close_volume < min_volume:
            return 0.0
        return min(close_volume, round(position_volume, digits))

    def _position_id_matches(self, position, trade_id: int) -> bool:
        trade_id_text = str(int(trade_id))
        for field_name in ("ticket", "identifier"):
            try:
                if int(getattr(position, field_name, 0) or 0) == trade_id:
                    return True
            except (TypeError, ValueError):
                pass

        for field_name in ("external_id", "comment"):
            field_value = str(getattr(position, field_name, "") or "")
            if trade_id_text and trade_id_text in field_value:
                return True
        return False

    def _find_position_by_trade_id(self, positions, trade_id: int):
        return next((position for position in positions or [] if self._position_id_matches(position, trade_id)), None)

    def _describe_open_position_ids(self, positions) -> str:
        if not positions:
            return "none"

        summaries = []
        for position in positions[:8]:
            direction = "BUY" if position.type == mt5.ORDER_TYPE_BUY else "SELL"
            ticket = int(getattr(position, "ticket", 0) or 0)
            identifier = int(getattr(position, "identifier", 0) or 0)
            symbol = str(getattr(position, "symbol", "") or "?")
            volume = float(getattr(position, "volume", 0.0) or 0.0)
            summaries.append(f"{symbol} {direction} ticket={ticket} identifier={identifier} volume={volume:g}")

        if len(positions) > len(summaries):
            summaries.append(f"...+{len(positions) - len(summaries)} more")
        return "; ".join(summaries)

    def close_position_part(self, trade_id: int, part: float, slippage: int) -> bool:
        trade_id = int(trade_id or 0)
        part = float(part or 0.0)
        if trade_id <= 0 or part <= 0:
            self.log("ERROR", "Partial close requires a valid trade_id and part greater than 0.")
            return False

        positions = self.positions_get()
        position = self._find_position_by_trade_id(positions, trade_id)
        if position is None:
            visible_ids = self._describe_open_position_ids(list(positions or []))
            self.log(
                "ERROR",
                f"Partial close skipped. No open position found for trade_id {trade_id}. "
                f"Visible open positions: {visible_ids}.",
            )
            return False

        symbol = position.symbol
        position_ticket = int(getattr(position, "ticket", 0) or 0)
        info = self.symbol_info(symbol)
        if info is None:
            self.log("ERROR", f"Partial close skipped for trade_id {trade_id}. Symbol info unavailable for {symbol}.")
            return False

        close_volume = self._partial_close_volume(info, float(position.volume), part)
        if close_volume <= 0:
            min_volume = float(getattr(info, "volume_min", 0.0) or 0.0)
            self.log(
                "ERROR",
                f"Partial close skipped for trade_id {trade_id}. Requested part={part:g} is below broker minimum volume "
                f"({min_volume:g}) for current volume {float(position.volume):g}.",
            )
            return False

        tick = self.symbol_info_tick(symbol)
        if tick is None:
            self.log("ERROR", f"Partial close skipped for trade_id {trade_id}. No live tick available for {symbol}.")
            return False

        price = tick.ask if position.type == mt5.ORDER_TYPE_SELL else tick.bid
        close_type = mt5.ORDER_TYPE_BUY if position.type == mt5.ORDER_TYPE_SELL else mt5.ORDER_TYPE_SELL
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": close_volume,
            "type": close_type,
            "position": position_ticket,
            "price": price,
            "deviation": int(slippage),
            "magic": 234000,
            "comment": "TV Bridge Close Part",
            "type_time": mt5.ORDER_TIME_GTC,
        }

        result, _ = self._send_deal_request(request)
        if result and result.retcode == mt5.TRADE_RETCODE_DONE:
            self.log(
                "SUCCESS",
                f"Partially closed {close_volume:g} lots for {symbol} ticket {position_ticket} "
                f"(trade_id {trade_id}).",
            )
            return True

        retcode = result.retcode if result else -1
        comment = getattr(result, "comment", "Unknown Error") if result else "None"
        self.log("ERROR", f"Failed partial close for trade_id {trade_id}. Retcode: {retcode}, Msg: {comment}")
        return False

    def close_all_positions(self, slippage: int) -> int:
        positions = self.positions_get()
        if not positions:
            return 0

        closed_count = 0
        for position in positions:
            symbol = position.symbol
            tick = self.symbol_info_tick(symbol)
            if tick is None:
                self.log("ERROR", f"Failed to close position {position.ticket} for {symbol}. No live tick available.")
                continue
                
            price = tick.ask if position.type == mt5.ORDER_TYPE_SELL else tick.bid
            close_type = mt5.ORDER_TYPE_BUY if position.type == mt5.ORDER_TYPE_SELL else mt5.ORDER_TYPE_SELL
            
            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": position.volume,
                "type": close_type,
                "position": position.ticket,
                "price": price,
                "deviation": int(slippage),
                "magic": 234000,
                "comment": "TV Bridge Close All",
                "type_time": mt5.ORDER_TIME_GTC,
            }
            
            result, _ = self._send_deal_request(request)
            if result and result.retcode == mt5.TRADE_RETCODE_DONE:
                closed_count += 1
            else:
                retcode = result.retcode if result else -1
                comment = getattr(result, "comment", "Unknown Error") if result else "None"
                self.log("ERROR", f"Failed to close position {position.ticket}. Retcode: {retcode}, Msg: {comment}")
        return closed_count

    def get_account_snapshot(self, is_connected: bool) -> dict:
        if not is_connected:
            return {}
        try:
            info = self.account_info()
            if info is None:
                return {}
            return {
                "balance": round(info.balance, 2),
                "equity": round(info.equity, 2),
                "margin": round(info.margin, 2),
                "free_margin": round(info.margin_free, 2),
                "profit": round(info.profit, 2),
                "login": info.login,
                "server": info.server,
                "name": info.name,
                "currency": info.currency,
            }
        except Exception:
            return {}

    def get_positions_snapshot(self, is_connected: bool) -> list:
        if not is_connected:
            return []
        try:
            positions = self.positions_get()
            if not positions:
                return []
            result = []
            for position in positions:
                info = self.symbol_info(position.symbol)
                digits = int(getattr(info, "digits", 5) or 5) if info is not None else 5
                tick = self.symbol_info_tick(position.symbol)
                current = (tick.bid if position.type == mt5.ORDER_TYPE_BUY else tick.ask) if tick else position.price_open
                opened_at = int(getattr(position, "time", 0) or 0)
                duration_seconds = max(int(time.time()) - opened_at, 0) if opened_at else 0
                result.append(
                    {
                        "ticket": position.ticket,
                        "identifier": int(getattr(position, "identifier", 0) or 0),
                        "external_id": str(getattr(position, "external_id", "") or ""),
                        "comment": str(getattr(position, "comment", "") or ""),
                        "symbol": position.symbol,
                        "type": "BUY" if position.type == mt5.ORDER_TYPE_BUY else "SELL",
                        "volume": round(position.volume, 2),
                        "digits": digits,
                        "price_open": round(position.price_open, digits),
                        "price_current": round(current, digits),
                        "profit": round(position.profit, 2),
                        "sl": round(position.sl, digits) if position.sl else 0.0,
                        "tp": round(position.tp, digits) if position.tp else 0.0,
                        "duration_seconds": duration_seconds,
                    }
                )
            return result
        except Exception:
            return []
