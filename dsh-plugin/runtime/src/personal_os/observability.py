"""Small JSON-lines observability for real security, provider, Feishu and RSI events.

Secrets are redacted by key and event payloads are deliberately metadata-only. Logging must
never break the business transaction it describes.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock
from typing import Any

from .config import home

_LOCK = Lock()
_LOGGER_NAME = "personal_os.events"
_SECRET_PARTS = ("token", "secret", "authorization", "api_key", "apikey", "password")


def _redact(value: Any, key: str = "") -> Any:
    if any(part in key.lower() for part in _SECRET_PARTS):
        return "[redacted]"
    if isinstance(value, dict):
        return {str(k): _redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(item, key) for item in value]
    if isinstance(value, Path):
        return str(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _logger() -> logging.Logger:
    logger = logging.getLogger(_LOGGER_NAME)
    path = home() / "logs" / "pos.log"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    existing = next((handler for handler in logger.handlers if isinstance(handler, RotatingFileHandler)), None)
    if existing and Path(existing.baseFilename) == path:
        return logger
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    path.touch(exist_ok=True)
    os.chmod(path, 0o600)
    return logger


def log_event(event: str, **fields: Any) -> None:
    """Write one real event; never raises into a request or migration."""
    try:
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": event,
            **_redact(fields),
        }
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"), default=str)
        with _LOCK:
            _logger().info(line)
    except Exception as exc:
        # Keep logging best-effort without hiding a broken audit sink.
        logging.getLogger("personal_os").warning("event log write failed: event=%s error_type=%s", event, type(exc).__name__)


def log_path() -> Path:
    return home() / "logs" / "pos.log"
