import hashlib
import json
import re
import shlex
import threading
import time
import traceback
from typing import Any, Callable

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from config import load_config
from models import WebhookPayload
from services.signal_parser import SignalParser


app = FastAPI()

mt5_manager_ref = None
log_callback_ref = None
signal_parser = None

recent_alerts = {}
recent_alerts_lock = threading.Lock()
DEFAULT_SERVER_DEDUP_WINDOW_SEC = 2.0

PLAINTEXT_KEY_ALIASES = {
    "tradeid": "trade_id",
    "ticket": "trade_id",
    "position": "trade_id",
}
PLAINTEXT_FLOAT_FIELDS = {"sl", "tp", "risk", "lot", "part"}
PLAINTEXT_INT_FIELDS = {"trade_id"}


def _get_payload_hash(payload: dict) -> str:
    payload_text = json.dumps(payload, sort_keys=True)
    return hashlib.md5(payload_text.encode("utf-8")).hexdigest()


def _coerce_plaintext_value(key: str, value: str):
    value = str(value).strip()
    if key in PLAINTEXT_INT_FIELDS:
        return int(float(value))
    if key in PLAINTEXT_FLOAT_FIELDS:
        return float(value)
    return value


def _parse_plaintext_webhook(raw_text: str) -> dict[str, Any] | None:
    raw_text = str(raw_text or "").strip()
    if not raw_text:
        return None

    try:
        tokens = shlex.split(raw_text)
    except ValueError:
        return None
    if not tokens:
        return None

    body: dict[str, Any] = {"action": tokens[0].strip()}
    if not body["action"]:
        return None

    for token in tokens[1:]:
        if "=" not in token:
            return None
        key, value = token.split("=", 1)
        key = PLAINTEXT_KEY_ALIASES.get(key.strip().lower(), key.strip().lower())
        if not key:
            return None
        try:
            body[key] = _coerce_plaintext_value(key, value)
        except (TypeError, ValueError):
            return None

    return body


def _log(level: str, message: str):
    if not log_callback_ref:
        return
    try:
        log_callback_ref(level, message)
    except Exception:
        pass


def _server_dedup_window() -> float:
    safeguards = load_config().get("safeguards", {})
    configured = float(safeguards.get("duplicate_signal_window_seconds", DEFAULT_SERVER_DEDUP_WINDOW_SEC) or 0.0)
    return max(min(configured, 5.0), 0.0)


def _automation_paused() -> bool:
    return bool(load_config().get("automation", {}).get("paused", False))


@app.get("/")
async def root():
    return JSONResponse(
        {
            "status": "ok",
            "message": "TradingBridge webhook is running. Use POST /webhook in TradingView.",
        },
        status_code=200,
    )


@app.post("/")
@app.post("/webhook")
@app.post("/webhook/")
async def receive_webhook(request: Request):
    if not log_callback_ref:
        return JSONResponse({"status": "error", "message": "Server not initialised"}, status_code=500)

    raw_text = ""
    try:
        if _automation_paused():
            _log("WARNING", "Automation paused: webhook execution blocked.")
            return JSONResponse({"status": "ignored", "message": "Automation paused"}, status_code=200)

        raw_bytes = await request.body()
        raw_text = raw_bytes.decode("utf-8", errors="replace").strip()
        processed_text = re.sub(r"([:,\s\[])\.(\d+)", r"\g<1>0.\2", raw_text)

        try:
            body = json.loads(processed_text)
        except Exception:
            body = _parse_plaintext_webhook(raw_text)
            if body is None:
                preview = raw_text[:400] + ("..." if len(raw_text) > 400 else "")
                _log(
                    "WARNING",
                    "Non-JSON webhook received.\n"
                    "Use JSON, or a supported command format like: closepart tradeid=2847 part=0.5\n"
                    f"Body received: {preview}",
                )
                return JSONResponse(
                    {"status": "ignored", "message": "Body is not valid JSON - see Activity Log"},
                    status_code=200,
                )
            _log("INFO", f"Plain-text webhook normalized: {json.dumps(body)}")

        payload_hash = _get_payload_hash(body)
        now = time.time()
        dedup_window = _server_dedup_window()
        with recent_alerts_lock:
            for key in list(recent_alerts.keys()):
                if now - recent_alerts[key] > dedup_window:
                    del recent_alerts[key]

            if dedup_window > 0 and payload_hash in recent_alerts:
                _log("WARNING", "Duplicate alert suppressed before execution queueing.")
                return JSONResponse({"status": "ignored", "message": "Duplicate"}, status_code=200)
            recent_alerts[payload_hash] = now

        _log("INFO", f"Webhook received on {request.url.path}: {json.dumps(body)}")

        try:
            data = WebhookPayload(**body)
        except Exception as exc:
            _log("ERROR", f"Payload validation failed: {exc}\nPayload: {body}")
            return JSONResponse({"status": "error", "message": str(exc)}, status_code=200)

        if not mt5_manager_ref:
            _log("ERROR", "MT5 Manager not available.")
            return JSONResponse({"status": "error", "message": "MT5 not connected"}, status_code=200)

        if signal_parser is None:
            _log("ERROR", "Signal parser not initialised.")
            return JSONResponse({"status": "error", "message": "Server not initialised"}, status_code=500)

        payload_sequence = signal_parser.normalize_payload_sequence(
            data,
            payload_hash=payload_hash,
            source="webhook",
            raw_payload=body,
        )
        if not payload_sequence:
            return JSONResponse(
                {"status": "ignored", "message": "No executable action - see Activity Log"},
                status_code=200,
            )

        try:
            for signal in payload_sequence:
                mt5_manager_ref.execute_signal(signal)
        except Exception as exc:
            _log(
                "ERROR",
                "Webhook execution failed.\n"
                f"Payload: {body}\n"
                f"Error: {exc}\n"
                f"{traceback.format_exc()}",
            )
            return JSONResponse(
                {"status": "error", "message": "Webhook processing failed - see Activity Log"},
                status_code=200,
            )

        queued_count = len(payload_sequence)
        queued_message = "Command queued" if queued_count == 1 else f"{queued_count} commands queued"
        return JSONResponse({"status": "success", "message": queued_message}, status_code=200)
    except Exception as exc:
        preview = raw_text[:400] + ("..." if len(raw_text) > 400 else "")
        _log(
            "ERROR",
            "Unhandled webhook error.\n"
            f"Path: {request.url.path}\n"
            f"Body received: {preview}\n"
            f"Error: {exc}\n"
            f"{traceback.format_exc()}",
        )
        return JSONResponse(
            {"status": "error", "message": "Unexpected webhook error - see Activity Log"},
            status_code=200,
        )


@app.get("/account")
async def get_account():
    if not mt5_manager_ref:
        return JSONResponse({"error": "Server not initialized"}, status_code=500)
    data = mt5_manager_ref.get_account_snapshot()
    if not data:
        return JSONResponse({"error": "MT5 not connected"}, status_code=503)
    return JSONResponse(data)


@app.get("/positions")
async def get_positions():
    if not mt5_manager_ref:
        return JSONResponse({"error": "Server not initialized"}, status_code=500)
    data = mt5_manager_ref.get_positions_snapshot()
    return JSONResponse({"count": len(data), "positions": data})


@app.get("/automation")
async def get_automation():
    if not mt5_manager_ref:
        return JSONResponse({"error": "Server not initialized"}, status_code=500)
    return JSONResponse(mt5_manager_ref.get_automation_snapshot())


@app.get("/events")
async def get_events():
    if not mt5_manager_ref:
        return JSONResponse({"error": "Server not initialized"}, status_code=500)
    return JSONResponse({"events": mt5_manager_ref.get_recent_events(limit=200)})


def start_server(host: str, port: int, mt5_mgr: Any, log_cb: Callable[[str, str], None]):
    global mt5_manager_ref, log_callback_ref, signal_parser
    mt5_manager_ref = mt5_mgr
    log_callback_ref = log_cb
    signal_parser = SignalParser(log_cb)

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="critical",
        access_log=False,
        log_config=None,
    )
    server = uvicorn.Server(config)

    def run():
        server.run()

    server_thread = threading.Thread(target=run, daemon=True)
    server_thread.start()
    return server
