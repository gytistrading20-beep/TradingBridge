import copy
import json
import os
import sys
import tempfile
import threading
from typing import Any, Iterable


def app_base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


CONFIG_FILE = os.path.join(app_base_dir(), "config.json")

DEFAULT_CONFIG = {
    "execution": {
        "lot_mode": "fixed",
        "fixed_lot": 0.01,
        "risk_percent": 1.0,
        "hybrid_lot_cap": 0.03,
        "slippage": 10,
        "auto_reverse": True,
    },
    "safeguards": {
        "max_open_trades": 10,
        "max_trades_per_symbol": 1,
        "duplicate_signal_window_seconds": 5,
        "cooldown_seconds": 15,
        "max_daily_loss": 0.0,
        "equity_protection_percent": 0.0,
        "max_spread_pips": 0.0,
        "session_filter_enabled": False,
        "session_start": "00:00",
        "session_end": "23:59",
        "session_timezone": "UTC",
    },
    "stop_loss": {
        "enabled": True,
        "mode": "fixed_pips",
        "fixed_pips": 10.0,
        "atr_period": 14,
        "atr_multiplier": 1.5,
        "atr_timeframe": "M15",
    },
    "take_profit": {
        "enabled": True,
        "mode": "risk_reward",
        "fixed_pips": 20.0,
        "risk_reward_ratio": 2.0,
    },
    "trailing": {
        "enabled": True,
        "mode": "fixed",
        "fixed_pips": 10.0,
        "break_even_trigger_pips": 10.0,
        "break_even_offset_pips": 1.0,
        "trail_after_break_even_pips": 8.0,
        "step_trigger_pips": 10.0,
        "step_size_pips": 5.0,
    },
    "integrations": {
        "ngrok_authtoken": "",
        "symbol_mapping_text": "",
        "symbol_map": {},
    },
    "automation": {
        "paused": False,
    },
    "logging": {
        "verbose": True,
        "max_events": 500,
    },
}

LEGACY_PATHS = {
    "lot_size": ("execution", "fixed_lot"),
    "risk_percent": ("execution", "risk_percent"),
    "slippage": ("execution", "slippage"),
    "ngrok_authtoken": ("integrations", "ngrok_authtoken"),
    "auto_reverse": ("execution", "auto_reverse"),
    "auto_tp": ("take_profit", "enabled"),
    "auto_sl": ("stop_loss", "enabled"),
    "trailing_stop": ("trailing", "enabled"),
    "auto_tp_pips": ("take_profit", "fixed_pips"),
    "auto_sl_pips": ("stop_loss", "fixed_pips"),
    "trailing_stop_pips": ("trailing", "fixed_pips"),
}

_config_lock = threading.RLock()


def _deep_copy_default_config() -> dict:
    return copy.deepcopy(DEFAULT_CONFIG)


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off"}:
            return False
    return default


def _coerce_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _coerce_int(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return int(default)


def _get_path(config_data: dict, path: Iterable[str], default: Any = None) -> Any:
    current = config_data
    for key in path:
        if not isinstance(current, dict):
            return default
        if key not in current:
            return default
        current = current[key]
    return current


def _set_path(config_data: dict, path: Iterable[str], value: Any):
    current = config_data
    path = list(path)
    for key in path[:-1]:
        child = current.get(key)
        if not isinstance(child, dict):
            child = {}
            current[key] = child
        current = child
    current[path[-1]] = value


def _deep_merge(base: dict, overrides: dict):
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value


def _normalize_path(path: Any) -> tuple[str, ...]:
    if isinstance(path, str):
        if path in LEGACY_PATHS:
            return LEGACY_PATHS[path]
        return tuple(part for part in path.split(".") if part)
    return tuple(path)


def _normalize_symbol_map(symbol_map: Any) -> dict[str, str]:
    if not isinstance(symbol_map, dict):
        return {}
    normalized = {}
    for key, value in symbol_map.items():
        source = str(key or "").strip()
        target = str(value or "").strip()
        if source and target:
            normalized[source] = target
    return normalized


def _normalize_config(config_data: dict) -> dict:
    normalized = _deep_copy_default_config()
    if isinstance(config_data, dict):
        for legacy_key, path in LEGACY_PATHS.items():
            if legacy_key in config_data:
                _set_path(normalized, path, config_data[legacy_key])
                
        config_copy = copy.deepcopy(config_data)
        for legacy_key in LEGACY_PATHS.keys():
            config_copy.pop(legacy_key, None)
            
        _deep_merge(normalized, config_copy)

    execution = normalized["execution"]
    safeguards = normalized["safeguards"]
    stop_loss = normalized["stop_loss"]
    take_profit = normalized["take_profit"]
    trailing = normalized["trailing"]
    integrations = normalized["integrations"]
    automation = normalized["automation"]
    logging_cfg = normalized["logging"]

    execution["lot_mode"] = str(execution.get("lot_mode", "fixed") or "fixed").strip().lower()
    if execution["lot_mode"] not in {"fixed", "risk_percent", "hybrid"}:
        execution["lot_mode"] = "fixed"
    execution["fixed_lot"] = max(_coerce_float(execution.get("fixed_lot"), 0.01), 0.01)
    execution["risk_percent"] = max(_coerce_float(execution.get("risk_percent"), 1.0), 0.0)
    execution["hybrid_lot_cap"] = max(_coerce_float(execution.get("hybrid_lot_cap"), execution["fixed_lot"]), 0.01)
    execution["slippage"] = max(_coerce_int(execution.get("slippage"), 10), 0)
    execution["auto_reverse"] = _coerce_bool(execution.get("auto_reverse"), True)

    safeguards["max_open_trades"] = max(_coerce_int(safeguards.get("max_open_trades"), 10), 1)
    safeguards["max_trades_per_symbol"] = max(_coerce_int(safeguards.get("max_trades_per_symbol"), 1), 1)
    safeguards["duplicate_signal_window_seconds"] = max(
        _coerce_int(safeguards.get("duplicate_signal_window_seconds"), 5), 0
    )
    safeguards["cooldown_seconds"] = max(_coerce_int(safeguards.get("cooldown_seconds"), 15), 0)
    safeguards["max_daily_loss"] = max(_coerce_float(safeguards.get("max_daily_loss"), 0.0), 0.0)
    safeguards["equity_protection_percent"] = max(
        _coerce_float(safeguards.get("equity_protection_percent"), 0.0), 0.0
    )
    safeguards["max_spread_pips"] = max(_coerce_float(safeguards.get("max_spread_pips"), 0.0), 0.0)
    safeguards["session_filter_enabled"] = _coerce_bool(safeguards.get("session_filter_enabled"), False)
    safeguards["session_start"] = str(safeguards.get("session_start", "00:00") or "00:00").strip()
    safeguards["session_end"] = str(safeguards.get("session_end", "23:59") or "23:59").strip()
    safeguards["session_timezone"] = str(safeguards.get("session_timezone", "UTC") or "UTC").strip() or "UTC"

    stop_loss["enabled"] = _coerce_bool(stop_loss.get("enabled"), True)
    stop_loss["mode"] = str(stop_loss.get("mode", "fixed_pips") or "fixed_pips").strip().lower()
    if stop_loss["mode"] not in {"fixed_pips", "atr"}:
        stop_loss["mode"] = "fixed_pips"
    stop_loss["fixed_pips"] = max(_coerce_float(stop_loss.get("fixed_pips"), 10.0), 0.0)
    stop_loss["atr_period"] = max(_coerce_int(stop_loss.get("atr_period"), 14), 1)
    stop_loss["atr_multiplier"] = max(_coerce_float(stop_loss.get("atr_multiplier"), 1.5), 0.1)
    stop_loss["atr_timeframe"] = str(stop_loss.get("atr_timeframe", "M15") or "M15").strip().upper()

    take_profit["enabled"] = _coerce_bool(take_profit.get("enabled"), True)
    take_profit["mode"] = str(take_profit.get("mode", "risk_reward") or "risk_reward").strip().lower()
    if take_profit["mode"] not in {"fixed_pips", "risk_reward", "trailing_only"}:
        take_profit["mode"] = "fixed_pips"
    take_profit["fixed_pips"] = max(_coerce_float(take_profit.get("fixed_pips"), 20.0), 0.0)
    take_profit["risk_reward_ratio"] = max(_coerce_float(take_profit.get("risk_reward_ratio"), 2.0), 0.1)

    trailing["enabled"] = _coerce_bool(trailing.get("enabled"), True)
    trailing["mode"] = str(trailing.get("mode", "fixed") or "fixed").strip().lower()
    if trailing["mode"] not in {"fixed", "break_even_then_trail", "step"}:
        trailing["mode"] = "fixed"
    trailing["fixed_pips"] = max(_coerce_float(trailing.get("fixed_pips"), 10.0), 0.1)
    trailing["break_even_trigger_pips"] = max(
        _coerce_float(trailing.get("break_even_trigger_pips"), 10.0), 0.1
    )
    # offset of 0 is valid (SL moved exactly to entry price = exact break-even)
    trailing["break_even_offset_pips"] = max(_coerce_float(trailing.get("break_even_offset_pips"), 1.0), 0.0)
    trailing["trail_after_break_even_pips"] = max(
        _coerce_float(trailing.get("trail_after_break_even_pips"), 8.0), 0.1
    )
    trailing["step_trigger_pips"] = max(_coerce_float(trailing.get("step_trigger_pips"), 10.0), 0.1)
    trailing["step_size_pips"] = max(_coerce_float(trailing.get("step_size_pips"), 5.0), 0.1)

    integrations["ngrok_authtoken"] = str(integrations.get("ngrok_authtoken", "") or "").strip()
    integrations["symbol_mapping_text"] = str(integrations.get("symbol_mapping_text", "") or "")
    integrations["symbol_map"] = _normalize_symbol_map(integrations.get("symbol_map", {}))

    automation["paused"] = _coerce_bool(automation.get("paused"), False)

    logging_cfg["verbose"] = _coerce_bool(logging_cfg.get("verbose"), True)
    logging_cfg["max_events"] = max(_coerce_int(logging_cfg.get("max_events"), 500), 100)

    return normalized


def load_config() -> dict:
    with _config_lock:
        if not os.path.exists(CONFIG_FILE):
            config_data = _deep_copy_default_config()
            save_config_no_lock(config_data)
            return config_data

        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as file_handle:
                raw_data = json.load(file_handle)
        except Exception:
            config_data = _deep_copy_default_config()
            save_config_no_lock(config_data)
            return config_data

        normalized = _normalize_config(raw_data)
        if normalized != raw_data:
            save_config_no_lock(normalized)
        return normalized


def save_config_no_lock(config_data: dict):
    normalized = _normalize_config(config_data)
    config_dir = os.path.dirname(CONFIG_FILE) or "."
    os.makedirs(config_dir, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix="config-", suffix=".json", dir=config_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file_handle:
            json.dump(normalized, file_handle, indent=4)
            file_handle.flush()
            os.fsync(file_handle.fileno())
        os.replace(temp_path, CONFIG_FILE)
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def save_config(config_data: dict):
    with _config_lock:
        save_config_no_lock(config_data)


def update_config_path(path: Any, value: Any):
    with _config_lock:
        config_data = load_config()
        _set_path(config_data, _normalize_path(path), value)
        save_config_no_lock(config_data)


def update_config_key(key: str, value: Any):
    update_config_path(key, value)


def update_config_values(updates: dict[str, Any]):
    with _config_lock:
        config_data = load_config()
        for path, value in updates.items():
            _set_path(config_data, _normalize_path(path), value)
        save_config_no_lock(config_data)


def get_config_value(path: Any, default: Any = None) -> Any:
    config_data = load_config()
    return _get_path(config_data, _normalize_path(path), default)
