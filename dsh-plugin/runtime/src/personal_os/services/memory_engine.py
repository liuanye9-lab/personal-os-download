from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import datetime, timezone

from ..db import Database, utcnow
from ..human_gate import assert_not_engaged, audit, require_human
from .base import DomainError
from .memory_guard import MemoryGuard, normalize_match

_SCOPES = {"personal", "project", "workflow"}
_KINDS = {"fact", "preference", "lesson"}
_DREAM_LOCK = threading.Lock()


class MemoryEngine:
    def __init__(self, db: Database):
        self.db = db
        self.guard = MemoryGuard(db)

    @staticmethod
    def _hash(content: str) -> str:
        return hashlib.sha256(normalize_match(content).encode("utf-8")).hexdigest()

    def get(self, item_id: str) -> dict:
        row = self.db.one("SELECT * FROM memory_items WHERE id=?", (item_id,))
        if not row:
            raise DomainError("记忆条目不存在", 404)
        return row

    def remember(self, content: str, *, scope: str = "personal", scope_id: str = "",
                 kind: str = "fact", memory_key: str = "", source_trace_id: str | None = None,
                 valid_from: str | None = None, is_private: bool = True,
                 external_session: bool = False, human_confirmed: bool = False,
                 human_token: str | None = None) -> dict:
        if scope not in _SCOPES or kind not in _KINDS:
            raise DomainError("记忆 scope 或 kind 不合法")
        if len(scope_id) > 180 or len(memory_key) > 180:
            raise DomainError("记忆命名空间或键过长")
        if kind == "preference" and not memory_key.strip():
            raise DomainError("偏好记忆必须提供 memory_key，避免误伤无关偏好")
        if source_trace_id and not self.db.one("SELECT 1 FROM interaction_traces WHERE trace_id=?", (source_trace_id,)):
            raise DomainError("source_trace_id 必须指向真实模型轨迹")
        actor = None
        if external_session:
            if not human_confirmed:
                raise DomainError("外部内容写入长期记忆需要人工确认")
            actor = require_human(human_token, "外部内容写入长期记忆")
        scanned = self.guard.scan_write(content, scope=scope, scope_id=scope_id, kind=kind,
                                        external_session=external_session, human_confirmed=human_confirmed)
        if scanned["state"] == "quarantined":
            return scanned
        cleaned = scanned["content"]
        content_hash = self._hash(cleaned)
        duplicate = self.db.one("""SELECT * FROM memory_items WHERE scope=? AND scope_id=? AND kind=?
            AND memory_key=? AND normalized_hash=? AND deleted_at IS NULL AND valid_until IS NULL""",
            (scope, scope_id, kind, memory_key.strip(), content_hash))
        if duplicate:
            return {**duplicate, "state": "already_present"}
        now = utcnow()
        item_id = str(uuid.uuid4())
        start = valid_from or now
        with self.db.transaction() as conn:
            if kind == "preference":
                conn.execute("""UPDATE memory_items SET valid_until=? WHERE scope=? AND scope_id=? AND kind='preference'
                    AND memory_key=? AND valid_until IS NULL AND deleted_at IS NULL""",
                    (start, scope, scope_id, memory_key.strip()))
            conn.execute("""INSERT INTO memory_items(id,scope,scope_id,kind,memory_key,content,normalized_hash,
                valid_from,valid_until,learned_at,source_trace_id,is_private) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, scope, scope_id, kind, memory_key.strip(), cleaned, content_hash,
                 start, None, now, source_trace_id, int(is_private)))
            if actor:
                audit(conn, "external_memory_write", "memory_item", item_id, actor)
        return {**self.get(item_id), "state": "stored", "redacted": scanned["redacted"]}

    def list_items(self, scope: str | None = None, scope_id: str | None = None,
                   include_deleted: bool = False) -> list[dict]:
        clauses, params = [], []
        if scope:
            if scope not in _SCOPES:
                raise DomainError("记忆 scope 不合法")
            clauses.append("scope=?"); params.append(scope)
        if scope_id is not None:
            clauses.append("scope_id=?"); params.append(scope_id)
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        return self.db.fetch("SELECT * FROM memory_items" + where + " ORDER BY learned_at DESC LIMIT 500", tuple(params))

    def forget(self, item_id: str, token: str | None, pattern: str = "") -> dict:
        actor = require_human(token, "遗忘记忆并写入墓碑")
        item = self.get(item_id)
        rule = pattern.strip() or item["content"]
        if len(rule) < 2 or len(rule) > 4000:
            raise DomainError("墓碑规则长度须为 2–4000 字")
        normalized = normalize_match(rule)
        if not normalized:
            raise DomainError("墓碑规则不能只含标点")
        now = utcnow()
        tombstone_id = str(uuid.uuid4())
        with self.db.transaction() as conn:
            conn.execute("UPDATE memory_items SET valid_until=?,deleted_at=? WHERE id=?", (now, now, item_id))
            conn.execute("""INSERT INTO memory_tombstones(id,scope,scope_id,pattern,normalized_pattern,source_memory_id,created_at)
                VALUES (?,?,?,?,?,?,?)""", (tombstone_id, item["scope"], item["scope_id"], rule, normalized, item_id, now))
            audit(conn, "memory_forget", "memory_item", item_id, actor, {"tombstone_id": tombstone_id})
        return {"state": "forgotten", "memory_id": item_id, "tombstone_id": tombstone_id}

    def delete(self, item_id: str, token: str | None) -> dict:
        actor = require_human(token, "删除记忆条目")
        item = self.get(item_id)
        now = utcnow()
        with self.db.transaction() as conn:
            conn.execute("UPDATE memory_items SET valid_until=?,deleted_at=? WHERE id=?", (now, now, item_id))
            audit(conn, "memory_delete", "memory_item", item_id, actor)
        return {"state": "deleted", "memory_id": item_id, "tombstone": False}

    def feedback(self, item_id: str, helpful: bool) -> dict:
        self.get(item_id)
        column = "helpful_count" if helpful else "harmful_count"
        self.db.execute(f"UPDATE memory_items SET {column}={column}+1 WHERE id=?", (item_id,))
        return self.get(item_id)

    def recall(self, query: str = "", *, scope: str = "personal", scope_id: str = "",
               limit: int = 8, as_of: str | None = None) -> list[dict]:
        if scope not in _SCOPES:
            raise DomainError("记忆 scope 不合法")
        moment = as_of or utcnow()
        bounded = max(1, min(limit, 30))
        params: list = [scope, scope_id, moment, moment]
        if query.strip():
            phrase = '"' + query.strip()[:160].replace('"', '""') + '"'
            sql = """SELECT m.*,bm25(memory_fts) AS rank FROM memory_fts
                JOIN memory_items m ON m.rowid=memory_fts.rowid
                WHERE memory_fts MATCH ? AND m.scope=? AND m.scope_id=? AND m.deleted_at IS NULL
                AND m.valid_from<=? AND (m.valid_until IS NULL OR m.valid_until>?)"""
            rows = self.db.fetch(sql + " ORDER BY rank,m.helpful_count-m.harmful_count DESC LIMIT ?",
                                 (phrase, *params, bounded * 3))
            if not rows:
                escaped = query.strip()[:160].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                rows = self.db.fetch("""SELECT * FROM memory_items m WHERE scope=? AND scope_id=? AND deleted_at IS NULL
                    AND valid_from<=? AND (valid_until IS NULL OR valid_until>?) AND content LIKE ? ESCAPE '\\'
                    ORDER BY helpful_count-harmful_count DESC,learned_at DESC LIMIT ?""", (*params, f"%{escaped}%", bounded * 3))
        else:
            rows = self.db.fetch("""SELECT * FROM memory_items m WHERE scope=? AND scope_id=? AND deleted_at IS NULL
                AND valid_from<=? AND (valid_until IS NULL OR valid_until>?)
                ORDER BY helpful_count-harmful_count DESC,learned_at DESC LIMIT ?""", (*params, bounded * 3))
        recalled = []
        for row in rows:
            cleaned = self.guard.scan_read(row)
            if cleaned and not self.guard.tombstoned(cleaned):
                recalled.append(cleaned)
            if len(recalled) >= bounded:
                break
        return recalled

    def dream(self, automatic: bool = False) -> dict:
        assert_not_engaged(self.db, "记忆 Dream 归并")
        if not _DREAM_LOCK.acquire(blocking=False):
            return {"state": "deferred", "reason": "already_running"}
        started = utcnow()
        deduped = decayed = tombstoned = 0
        try:
            rows = self.db.fetch("SELECT * FROM memory_items WHERE deleted_at IS NULL AND valid_until IS NULL")
            groups: dict[tuple, list[dict]] = {}
            for row in rows:
                groups.setdefault((row["scope"], row["scope_id"], row["kind"], row["memory_key"], row["normalized_hash"]), []).append(row)
            now = utcnow()
            for group in groups.values():
                if len(group) < 2:
                    continue
                group.sort(key=lambda item: item["learned_at"])
                keeper = group[0]
                self.db.execute("UPDATE memory_items SET helpful_count=?,harmful_count=? WHERE id=?",
                                (sum(item["helpful_count"] for item in group), sum(item["harmful_count"] for item in group), keeper["id"]))
                for duplicate in group[1:]:
                    self.db.execute("UPDATE memory_items SET valid_until=?,deleted_at=? WHERE id=?", (now, now, duplicate["id"]))
                    deduped += 1
            active = self.db.fetch("SELECT * FROM memory_items WHERE deleted_at IS NULL AND valid_until IS NULL")
            current = datetime.now(timezone.utc)
            for row in active:
                learned = datetime.fromisoformat(row["learned_at"].replace("Z", "+00:00"))
                age_days = (current - learned).total_seconds() / 86400
                if self.guard.tombstoned(row):
                    self.db.execute("UPDATE memory_items SET valid_until=?,deleted_at=? WHERE id=?", (now, now, row["id"]))
                    tombstoned += 1
                elif ((age_days >= 90 and row["helpful_count"] == 0 and row["harmful_count"] > 0)
                      or (age_days >= 365 and row["helpful_count"] == 0)):
                    self.db.execute("UPDATE memory_items SET valid_until=? WHERE id=?", (now, row["id"]))
                    decayed += 1
            receipt = {"state": "completed", "deduped": deduped, "decayed": decayed, "tombstoned": tombstoned}
            self.db.execute("""INSERT INTO memory_dream_runs(id,automatic,started_at,finished_at,status,deduped,decayed,tombstoned,details_json)
                VALUES (?,?,?,?,?,?,?,?,?)""", (str(uuid.uuid4()), int(automatic), started, utcnow(), "completed",
                deduped, decayed, tombstoned, json.dumps(receipt, ensure_ascii=False)))
            return receipt
        finally:
            _DREAM_LOCK.release()

    def tombstones(self) -> list[dict]:
        return self.db.fetch("SELECT * FROM memory_tombstones ORDER BY created_at DESC LIMIT 100")
