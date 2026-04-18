import math
from typing import Optional

import MetaTrader5 as mt5


TIMEFRAME_MAP = {
    "M1": mt5.TIMEFRAME_M1,
    "M2": getattr(mt5, "TIMEFRAME_M2", mt5.TIMEFRAME_M1),
    "M3": getattr(mt5, "TIMEFRAME_M3", mt5.TIMEFRAME_M1),
    "M4": getattr(mt5, "TIMEFRAME_M4", mt5.TIMEFRAME_M1),
    "M5": mt5.TIMEFRAME_M5,
    "M6": getattr(mt5, "TIMEFRAME_M6", mt5.TIMEFRAME_M5),
    "M10": getattr(mt5, "TIMEFRAME_M10", mt5.TIMEFRAME_M5),
    "M12": getattr(mt5, "TIMEFRAME_M12", mt5.TIMEFRAME_M5),
    "M15": mt5.TIMEFRAME_M15,
    "M20": getattr(mt5, "TIMEFRAME_M20", mt5.TIMEFRAME_M15),
    "M30": mt5.TIMEFRAME_M30,
    "H1": mt5.TIMEFRAME_H1,
    "H2": getattr(mt5, "TIMEFRAME_H2", mt5.TIMEFRAME_H1),
    "H4": mt5.TIMEFRAME_H4,
    "D1": mt5.TIMEFRAME_D1,
}


def point_size(info) -> float:
    point = float(getattr(info, "point", 0.0) or 0.0)
    if point > 0:
        return point
    tick_size = float(getattr(info, "trade_tick_size", 0.0) or 0.0)
    if tick_size > 0:
        return tick_size
    return 0.0001


def tick_size(info) -> float:
    size = float(getattr(info, "trade_tick_size", 0.0) or 0.0)
    return size if size > 0 else point_size(info)


def pip_size(info) -> float:
    point = point_size(info)
    digits = int(getattr(info, "digits", 0) or 0)
    return point * 10 if digits in (3, 5) else point


def minimum_stop_distance(info) -> float:
    point = point_size(info)
    stops_level = float(getattr(info, "trade_stops_level", 0.0) or 0.0)
    freeze_level = float(getattr(info, "trade_freeze_level", 0.0) or 0.0)
    return max(stops_level, freeze_level) * point


def price_distance_from_pips(info, pips: float) -> float:
    pips = float(pips or 0.0)
    if pips <= 0:
        return 0.0
    return max(pip_size(info) * pips, minimum_stop_distance(info))


def round_price(info, price: float) -> float:
    digits = int(getattr(info, "digits", 5) or 5)
    size = tick_size(info)
    price = float(price)
    if size > 0:
        price = round(price / size) * size
    return round(price, digits)


def round_price_down(info, price: float) -> float:
    digits = int(getattr(info, "digits", 5) or 5)
    size = tick_size(info)
    price = float(price)
    if size > 0:
        price = math.floor((price / size) + 1e-9) * size
    return round(price, digits)


def round_price_up(info, price: float) -> float:
    digits = int(getattr(info, "digits", 5) or 5)
    size = tick_size(info)
    price = float(price)
    if size > 0:
        price = math.ceil((price / size) - 1e-9) * size
    return round(price, digits)


def format_price(info, price: Optional[float]) -> str:
    if price is None:
        return "-"
    digits = int(getattr(info, "digits", 5) or 5)
    return f"{float(price):.{digits}f}"


def quote_prices(info, tick) -> tuple[float, float]:
    bid = float(getattr(tick, "bid", 0.0) or 0.0) if tick is not None else 0.0
    ask = float(getattr(tick, "ask", 0.0) or 0.0) if tick is not None else 0.0
    if bid <= 0:
        bid = float(getattr(info, "bid", 0.0) or 0.0)
    if ask <= 0:
        ask = float(getattr(info, "ask", 0.0) or 0.0)
    return bid, ask


def market_price_from_tick(info, tick, action: str) -> float:
    bid, ask = quote_prices(info, tick)
    return ask if action == "buy" else bid


def spread_distance(info, tick) -> float:
    bid, ask = quote_prices(info, tick)
    return max(ask - bid, 0.0)


def spread_pips(info, tick) -> float:
    size = pip_size(info)
    if size <= 0:
        return 0.0
    return spread_distance(info, tick) / size


def protection_step_distance(info, tick=None) -> float:
    point = point_size(info)
    min_stop = minimum_stop_distance(info)
    spread = spread_distance(info, tick)
    return max(point * 5, min_stop / 5.0 if min_stop > 0 else 0.0, spread / 2.0 if spread > 0 else 0.0, point)


def protection_safety_buffer(info, tick=None) -> float:
    point = point_size(info)
    min_stop = minimum_stop_distance(info)
    spread = spread_distance(info, tick)
    return max(point * 10, spread, min_stop * 0.10 if min_stop > 0 else 0.0, point)


def normalize_level(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    value = float(value)
    return value if value > 0 else None


def clamp_volume(info, lot: float) -> float:
    volume_step = float(getattr(info, "volume_step", 0.01) or 0.01)
    min_volume = float(getattr(info, "volume_min", volume_step) or volume_step)
    max_volume = float(getattr(info, "volume_max", max(min_volume, volume_step)) or max(min_volume, volume_step))
    clamped = max(min_volume, min(float(lot), max_volume))
    steps = round(clamped / volume_step)
    return round(steps * volume_step, 2)


def timeframe_from_name(name: str):
    return TIMEFRAME_MAP.get(str(name or "M15").strip().upper(), mt5.TIMEFRAME_M15)
