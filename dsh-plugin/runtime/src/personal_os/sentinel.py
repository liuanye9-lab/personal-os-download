from __future__ import annotations

import fcntl
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .db import Database, utcnow
from .human_gate import assert_not_engaged, kill_switch_state


class SentinelBridge:
    """Durable dsh-sentinel sidecar registration.

    Sentinel 0.15 explicitly adopts rows appended by another process on its next
    heartbeat. The watch uses a read-only HTTP due endpoint; no shell probe is used.
    """

    def __init__(self, db: Database | None = None):
        self.db = db or Database()
        self.home = Path(os.environ.get("POS_SENTINEL_HOME") or os.environ.get("DSH_HOME") or "~/.dsh").expanduser()
        self.session_id = os.environ.get("POS_DSH_SESSION_ID", "personal-os")
        self.api_base = os.environ.get("POS_API_BASE_URL", "http://127.0.0.1:8765").rstrip("/")

    @property
    def sidecar(self) -> Path:
        return self.home / "sentinel.jsonl"

    def _append(self, change: dict) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        lock_path = self.home / ".personal-os-sentinel.lock"
        with lock_path.open("a+", encoding="utf-8") as lock:
            os.chmod(lock_path, 0o600)
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            with self.sidecar.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"v": 1, "sessionId": self.session_id, "change": change}, ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(self.sidecar, 0o600)
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def register_review(self, decision_id: str, question: str, due_at: str) -> dict:
        state = kill_switch_state(self.db)
        if state.get("engaged"):
            # The 24h reminder plane is suspended together with every other scheduler under kill_switch.
            return {"state": "suppressed", "engine": "dsh-sentinel", "decision_id": decision_id, "due_at": due_at, "reason": "kill_switch"}
        watch_id = f"pos-{decision_id}"
        target = f"{self.api_base}/api/decisions/{decision_id}/due"
        existing = self.db.one("SELECT * FROM sentinel_watches WHERE decision_id=?", (decision_id,))
        if existing and existing["state"] == "active" and existing["due_at"] == due_at:
            return self._receipt(existing)
        try:
            if existing and existing["state"] == "active":
                self._append({"version": 1, "change": "cancelled", "id": watch_id, "at": utcnow(), "reason": "review rescheduled"})
            subscription = {
                "id": watch_id,
                "spec": {"kind": "http", "target": target, "pattern": '"due":true', "intervalSeconds": 86400},
                "note": f"Personal OS 决策回访：{question}\ndecision_id={decision_id}\n到期后向用户展示 30 天决策校准卡；验证、证伪或延期只能由用户执行。",
                "maxFires": 1,
                "cooldownSeconds": 60,
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
            self._append({"version": 1, "change": "created", "subscription": subscription})
            now = utcnow()
            self.db.execute(
                """INSERT INTO sentinel_watches(id,decision_id,session_id,due_at,target,state,sidecar_path,last_error,updated_at)
                   VALUES (?,?,?,?,?,'active',?,NULL,?)
                   ON CONFLICT(decision_id) DO UPDATE SET session_id=excluded.session_id,due_at=excluded.due_at,target=excluded.target,state='active',sidecar_path=excluded.sidecar_path,last_error=NULL,updated_at=excluded.updated_at""",
                (watch_id, decision_id, self.session_id, due_at, target, str(self.sidecar), now),
            )
            return self._receipt(self.db.one("SELECT * FROM sentinel_watches WHERE decision_id=?", (decision_id,)))
        except Exception as exc:
            self.db.execute(
                """INSERT INTO sentinel_watches(id,decision_id,session_id,due_at,target,state,sidecar_path,last_error,updated_at)
                   VALUES (?,?,?,?,?,'error',?,?,?)
                   ON CONFLICT(decision_id) DO UPDATE SET due_at=excluded.due_at,target=excluded.target,state='error',sidecar_path=excluded.sidecar_path,last_error=excluded.last_error,updated_at=excluded.updated_at""",
                (watch_id, decision_id, self.session_id, due_at, target, str(self.sidecar), str(exc), utcnow()),
            )
            return {"state": "degraded", "engine": "dsh-sentinel", "watch_id": watch_id, "due_at": due_at, "error": str(exc)}

    @staticmethod
    def _receipt(row: dict) -> dict:
        return {"state": "registered" if row["state"] == "active" else row["state"], "engine": "dsh-sentinel", "watch_id": row["id"], "session_id": row["session_id"], "due_at": row["due_at"], "target": row["target"]}

    def cancel(self, decision_id: str, reason: str) -> dict:
        row = self.db.one("SELECT * FROM sentinel_watches WHERE decision_id=?", (decision_id,))
        if not row or row["state"] != "active":
            return {"state": "not_active", "decision_id": decision_id}
        self._append({"version": 1, "change": "cancelled", "id": row["id"], "at": utcnow(), "reason": reason})
        self.db.execute("UPDATE sentinel_watches SET state='cancelled',updated_at=? WHERE id=?", (utcnow(), row["id"]))
        return {"state": "cancelled", "watch_id": row["id"]}

    def due(self, decision_id: str) -> dict:
        decision = self.db.one("SELECT id,status,review_due_at FROM decisions WHERE id=?", (decision_id,))
        if not decision:
            return {"decision_id": decision_id, "due": False}
        due = decision["status"] == "tracking" and datetime.fromisoformat(decision["review_due_at"]) <= datetime.now(timezone.utc)
        return {"decision_id": decision_id, "due": due, "review_due_at": decision["review_due_at"]}

    def handle_fire(self, payload: dict) -> dict:
        state = kill_switch_state(self.db)
        if state.get("engaged"):
            return {"state": "suppressed", "reason": "kill_switch"}
        watch_id = str(payload.get("id", ""))
        watch = self.db.one("SELECT * FROM sentinel_watches WHERE id=?", (watch_id,))
        decision_id = watch["decision_id"] if watch else ""
        if not decision_id:
            match = re.search(r"decision_id=([0-9a-f-]{36})", str(payload.get("note", "")))
            decision_id = match.group(1) if match else ""
        if not decision_id or not self.db.one("SELECT id FROM decisions WHERE id=?", (decision_id,)):
            return {"state": "ignored", "reason": "unknown_decision"}
        if not self.due(decision_id)["due"]:
            return {"state": "ignored", "reason": "not_due", "decision_id": decision_id}
        fire_id = f"{watch_id}:{payload.get('fireNumber', 1)}"
        existing = self.db.one("SELECT * FROM sentinel_fires WHERE id=?", (fire_id,))
        if existing:
            return {"state": "idempotent", "fire_id": fire_id, "decision_id": decision_id}
        self.db.execute("UPDATE sentinel_watches SET state='fired',updated_at=? WHERE id=?", (utcnow(), watch_id))
        from .feishu import FeishuBridge
        pushed = FeishuBridge(self.db).push_card("decision", decision_id)
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO sentinel_fires(id,watch_id,decision_id,payload_json,card_state) VALUES (?,?,?,?,?)", (fire_id, watch_id, decision_id, json.dumps(payload, ensure_ascii=False), pushed["state"]))
            if pushed["state"] != "synced":
                self.db.outbox(conn, "decision_card", decision_id, "review_due", {"type": "decision", "entity_id": decision_id, "reason": "dsh-sentinel fired"})
        return {"state": "fired", "fire_id": fire_id, "decision_id": decision_id, "feishu": pushed}
