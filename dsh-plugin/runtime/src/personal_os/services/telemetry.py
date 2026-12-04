from __future__ import annotations

import hashlib
import json
import queue
import re
import threading
import time
import unicodedata
import uuid
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

from ..db import Database, utcnow
from ..observability import log_event
from .base import DomainError

SIGNAL_KINDS = {"edit_diff", "adopt_copy", "retry_abandon", "reason_tag"}
REASON_TAGS = ("事实/锚点不准", "偏离视角", "太啰嗦/深度不对", "漏掉约束")
_SECRET = re.compile(r"(?i)(bearer\s+\S+|sk-[a-z0-9_-]{12,}|cli_[a-z0-9_-]{12,}|xox[baprs]-\S+)")
_SIGNAL_QUEUE: queue.Queue[dict[str, Any]] = queue.Queue()
_WORKER_LOCK = threading.Lock()
_WORKER_STARTED = False


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _clean(value: Any, key: str = "") -> Any:
    if key.lower() in {"token", "secret", "authorization", "api_key", "password"}:
        return "[redacted]"
    if isinstance(value, str):
        return _SECRET.sub("[redacted]", value[:100_000])
    if isinstance(value, list):
        return [_clean(item) for item in value[:100]]
    if isinstance(value, dict):
        return {str(item_key)[:80]: _clean(item, str(item_key)) for item_key, item in list(value.items())[:80]}
    return value


def _substantive(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKC", value)
                   if not char.isspace() and unicodedata.category(char)[0] not in {"P", "Z", "C"})


def _edit_payload(payload: dict) -> dict | None:
    raw = str(payload.get("raw_draft", payload.get("rejected", "")))
    chosen = str(payload.get("user_committed", payload.get("chosen", "")))
    if not raw or not chosen or len(raw) > 100_000 or len(chosen) > 100_000:
        raise DomainError("Edit-Diff 需要非空且不超长的新旧文本")
    if _substantive(raw) == _substantive(chosen):
        return None
    matcher = SequenceMatcher(None, raw.splitlines(keepends=True), chosen.splitlines(keepends=True))
    changes = [{"op": op, "rejected": raw[a:b][:4000], "chosen": chosen[c:d][:4000]}
               for op, a, b, c, d in matcher.get_opcodes() if op != "equal"][:100]
    return {**payload, "rejected": raw, "chosen": chosen, "changes": changes}


def _persist_signal(item: dict) -> None:
    payload = item["payload"]
    if item["kind"] == "edit_diff":
        payload = _edit_payload(payload)
        if payload is None:
            return
    cleaned = _clean(payload)
    db = Database(Path(item["db_path"]))
    db.execute("""INSERT INTO implicit_signals(id,kind,object_type,object_id,trace_id,reason_tag,payload_json,is_private,created_at)
        VALUES (?,?,?,?,?,?,?,?,?)""", (item["id"], item["kind"], item["object_type"], item["object_id"],
               item["trace_id"], item["reason_tag"], json.dumps(cleaned, ensure_ascii=False),
               int(bool(payload.get("is_private", False))), item["created_at"]))


def _worker() -> None:
    while True:
        item = _SIGNAL_QUEUE.get()
        try:
            _persist_signal(item)
        except Exception as exc:
            log_event("implicit_signal_failed", signal_id=item["id"], error_type=type(exc).__name__)
        finally:
            _SIGNAL_QUEUE.task_done()


class Telemetry:
    """Trace real model calls; queue lightweight behavior signals for async redaction."""

    def __init__(self, db: Database):
        self.db = db

    def llm_call(self, *, operation: str, prompt: str, prompt_version: str,
                 invoke: Callable[[], dict], skill_id: str | None = None,
                 skill_version: str | None = None, object_type: str = "", object_id: str = "") -> dict:
        trace_id, started = str(uuid.uuid4()), time.perf_counter()
        result: dict = {}
        try:
            result = invoke()
            if not isinstance(result, dict):
                raise TypeError("模型回执必须是对象")
            status, error_type = "completed", None
        except Exception as exc:
            status, error_type = "failed", type(exc).__name__
            self._record_trace(trace_id, operation, object_type, object_id, prompt_version, skill_id,
                               skill_version, result, prompt, started, status, error_type)
            raise
        latency = round((time.perf_counter() - started) * 1000)
        usage = dict(result.get("token_usage") or {})
        if not usage:
            prompt_tokens, completion_tokens = (len(prompt) + 3) // 4, (len(str(result.get("text", ""))) + 3) // 4
            usage = {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                     "total_tokens": prompt_tokens + completion_tokens, "estimated": True}
        result.update({"trace_id": trace_id, "token_usage": usage, "latency_ms": result.get("latency_ms", latency)})
        self._record_trace(trace_id, operation, object_type, object_id, prompt_version, skill_id,
                           skill_version, result, prompt, started, status, error_type)
        return result

    def _record_trace(self, trace_id: str, operation: str, object_type: str, object_id: str,
                      prompt_version: str, skill_id: str | None, skill_version: str | None,
                      result: dict, prompt: str, started: float, status: str, error_type: str | None) -> None:
        text = str(result.get("text", ""))
        usage = result.get("token_usage") or {"estimated": True, "total_tokens": (len(prompt) + len(text) + 3) // 4}
        self.db.execute("""INSERT INTO interaction_traces(trace_id,operation,object_type,object_id,prompt_version,
            skill_id,skill_version,model_provider,model_name,latency_ms,token_usage_json,prompt_sha256,output_sha256,
            status,error_type,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (trace_id, operation, object_type[:80], object_id[:200], prompt_version[:120], skill_id, skill_version,
             str(result.get("provider") or "unknown"), str(result.get("model") or "unknown"),
             round((time.perf_counter() - started) * 1000), json.dumps(usage), _sha(prompt),
             _sha(text) if text else None, status, error_type, utcnow()))

    def capture_signal(self, kind: str, object_type: str, object_id: str, *, trace_id: str | None = None,
                       reason_tag: str | None = None, payload: dict | None = None) -> dict:
        global _WORKER_STARTED
        if kind not in SIGNAL_KINDS:
            raise DomainError("未知隐式信号类型")
        if not object_type.strip() or not object_id.strip() or len(object_id) > 200:
            raise DomainError("隐式信号必须绑定有效对象")
        if kind == "reason_tag" and reason_tag not in REASON_TAGS:
            raise DomainError("原因标签不在四类白名单内")
        signal_id = str(uuid.uuid4())
        item = {"id": signal_id, "kind": kind, "object_type": object_type[:80], "object_id": object_id,
                "trace_id": trace_id if trace_id and self.db.one(
                    "SELECT 1 FROM interaction_traces WHERE trace_id=?", (trace_id,)) else None,
                "reason_tag": reason_tag, "payload": payload or {}, "created_at": utcnow(), "db_path": str(self.db.path)}
        with _WORKER_LOCK:
            if not _WORKER_STARTED:
                threading.Thread(target=_worker, daemon=True, name="personal-os-telemetry").start()
                _WORKER_STARTED = True
        _SIGNAL_QUEUE.put(item)
        return {"signal_id": signal_id, "state": "queued"}

    @staticmethod
    def flush() -> None:
        _SIGNAL_QUEUE.join()

    def traces(self, object_id: str | None = None) -> list[dict]:
        if object_id:
            return self.db.fetch("SELECT * FROM interaction_traces WHERE object_id=? ORDER BY created_at DESC", (object_id,))
        return self.db.fetch("SELECT * FROM interaction_traces ORDER BY created_at DESC LIMIT 200")

    def signals(self, object_id: str | None = None) -> list[dict]:
        if object_id:
            return self.db.fetch("SELECT * FROM implicit_signals WHERE object_id=? ORDER BY created_at", (object_id,))
        return self.db.fetch("SELECT * FROM implicit_signals ORDER BY created_at DESC LIMIT 200")
