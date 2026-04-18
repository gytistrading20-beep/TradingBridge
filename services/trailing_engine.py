import math

import MetaTrader5 as mt5

from models import TrailingDecision
from services.market_utils import point_size, price_distance_from_pips, round_price


class TrailingEngine:
    def build(self, position, config_data: dict, info, tick) -> TrailingDecision:
        trailing = config_data.get("trailing", {})
        if not trailing.get("enabled", True):
            return TrailingDecision(False, reason="Trailing disabled.")

        if info is None or tick is None:
            return TrailingDecision(False, reason="Trailing skipped because symbol quotes were unavailable.")

        mode = trailing.get("mode", "fixed")
        if position.type == mt5.ORDER_TYPE_BUY:
            current_price = float(tick.bid)
            profit_distance = current_price - float(position.price_open)
            current_sl = float(position.sl or 0.0) if position.sl else None
            direction = 1
        else:
            current_price = float(tick.ask)
            profit_distance = float(position.price_open) - current_price
            current_sl = float(position.sl or 0.0) if position.sl else None
            direction = -1

        point = point_size(info)
        if profit_distance <= 0:
            return TrailingDecision(False, reason="Position has not moved into profit.")

        if mode == "break_even_then_trail":
            return self._break_even_then_trail(position, trailing, info, current_price, profit_distance, current_sl, direction, point)
        if mode == "step":
            return self._step_trail(position, trailing, info, profit_distance, current_sl, direction, point)
        return self._fixed_trail(position, trailing, info, current_price, profit_distance, current_sl, direction, point)

    def _fixed_trail(self, position, trailing: dict, info, current_price: float, profit_distance: float, current_sl, direction: int, point: float) -> TrailingDecision:
        trail_distance = price_distance_from_pips(info, trailing.get("fixed_pips", 10.0))
        if trail_distance <= 0 or profit_distance < trail_distance:
            return TrailingDecision(False, reason="Fixed trailing has not reached its trigger distance.")

        desired_sl = current_price - trail_distance if direction == 1 else current_price + trail_distance
        desired_sl = round_price(info, desired_sl)
        if current_sl is not None:
            if direction == 1 and desired_sl <= current_sl + point:
                return TrailingDecision(False, reason="Trailing stop already tighter than fixed trail target.")
            if direction == -1 and desired_sl >= current_sl - point:
                return TrailingDecision(False, reason="Trailing stop already tighter than fixed trail target.")

        return TrailingDecision(True, sl=desired_sl, reason="Fixed trailing stop advanced.")

    def _break_even_then_trail(
        self,
        position,
        trailing: dict,
        info,
        current_price: float,
        profit_distance: float,
        current_sl,
        direction: int,
        point: float,
    ) -> TrailingDecision:
        trigger_distance = price_distance_from_pips(info, trailing.get("break_even_trigger_pips", 10.0))
        offset_distance = price_distance_from_pips(info, trailing.get("break_even_offset_pips", 1.0))
        trail_distance = price_distance_from_pips(info, trailing.get("trail_after_break_even_pips", 8.0))
        if trigger_distance <= 0 or profit_distance < trigger_distance:
            return TrailingDecision(False, reason="Break-even trigger has not been reached.")

        breakeven_sl = float(position.price_open) + offset_distance if direction == 1 else float(position.price_open) - offset_distance
        breakeven_sl = round_price(info, breakeven_sl)

        desired_sl = breakeven_sl
        if trail_distance > 0 and profit_distance >= trigger_distance + trail_distance:
            trailed = current_price - trail_distance if direction == 1 else current_price + trail_distance
            desired_sl = max(breakeven_sl, trailed) if direction == 1 else min(breakeven_sl, trailed)
            desired_sl = round_price(info, desired_sl)

        if current_sl is not None:
            if direction == 1 and desired_sl <= current_sl + point:
                return TrailingDecision(False, reason="Break-even trailing is already in place.")
            if direction == -1 and desired_sl >= current_sl - point:
                return TrailingDecision(False, reason="Break-even trailing is already in place.")

        return TrailingDecision(True, sl=desired_sl, reason="Break-even then trail advanced.")

    def _step_trail(self, position, trailing: dict, info, profit_distance: float, current_sl, direction: int, point: float) -> TrailingDecision:
        trigger_distance = price_distance_from_pips(info, trailing.get("step_trigger_pips", 10.0))
        step_distance = price_distance_from_pips(info, trailing.get("step_size_pips", 5.0))
        if trigger_distance <= 0 or step_distance <= 0 or profit_distance < trigger_distance:
            return TrailingDecision(False, reason="Step trailing has not reached its trigger distance.")

        step_count = math.floor((profit_distance - trigger_distance) / step_distance)
        step_offset = max(step_count, 0) * step_distance
        desired_sl = float(position.price_open) + step_offset if direction == 1 else float(position.price_open) - step_offset
        desired_sl = round_price(info, desired_sl)

        if current_sl is not None:
            if direction == 1 and desired_sl <= current_sl + point:
                return TrailingDecision(False, reason="Step trailing is already at the latest step.")
            if direction == -1 and desired_sl >= current_sl - point:
                return TrailingDecision(False, reason="Step trailing is already at the latest step.")

        return TrailingDecision(True, sl=desired_sl, reason="Step trailing stop advanced.")
