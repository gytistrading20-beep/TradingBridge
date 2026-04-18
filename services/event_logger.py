from collections import deque
from datetime import datetime
from threading import RLock
from typing import Any, Callable, Optional


class EventLogger:
    def __init__(self, callback: Optional[Callable[[str, str], None]] = None, max_events: int = 500):
        self._callback = callback
        self._events = deque(maxlen=max(max_events, 100))
        self._lock = RLock()

    def set_callback(self, callback: Optional[Callable[[str, str], None]]):
        with self._lock:
            self._callback = callback

    def set_max_events(self, max_events: int):
        max_events = max(max_events, 100)
        with self._lock:
            existing = list(self._events)[-max_events:]
            self._events = deque(existing, maxlen=max_events)

    def log(self, level: str, message: str, source: str = "system", context: Optional[dict[str, Any]] = None):
        entry = {
            "timestamp": datetime.now().strftime("%H:%M:%S"),
            "level": str(level).upper(),
            "message": str(message),
            "source": source,
            "context": context or {},
        }
        callback = None
        with self._lock:
            self._events.append(entry)
            callback = self._callback

        if callback:
            try:
                callback(entry["level"], entry["message"])
            except Exception:
                pass

    def snapshot(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)[-max(limit, 1):]
