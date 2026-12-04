from __future__ import annotations

import json

from ..db import utcnow
from ..human_gate import audit, require_human
from .base import DomainError


class TrashService:
    """Human-gated soft deletion, exact restore, and relation-aware purge."""

    _tables = {
        "source": "sources", "cognitive_node": "cognitive_nodes", "decision": "decisions",
        "guoxue_reflection": "guoxue_reflections", "skill": "skills_registry",
        "project_asset": "project_assets", "trust_ledger": "trust_ledger",
    }

    def _entity(self, entity_type: str, entity_id: str, include_deleted: bool = False) -> dict | None:
        table = self._tables.get(entity_type)
        if not table:
            raise DomainError("回收箱不支持该实体类型")
        where = "" if include_deleted else "AND deleted_at IS NULL"
        return self.db.one(f"SELECT * FROM {table} WHERE id=? {where}", (entity_id,))

    @staticmethod
    def _title(entity_type: str, row: dict) -> tuple[str, str]:
        if entity_type == "source":
            return row["title"], row.get("domain") or ""
        if entity_type == "cognitive_node":
            return row["label"], row.get("axiom") or ""
        if entity_type == "decision":
            return row["question"], row.get("conclusion") or ""
        if entity_type == "guoxue_reflection":
            return row.get("classic") or "国学感悟", row.get("reflection") or row.get("quote") or ""
        if entity_type == "project_asset":
            return row["title"], f"{row['client_alias']} · {row.get('industry') or '未标行业'}"
        if entity_type == "trust_ledger":
            return row["counterparty_alias"], row.get("promise_kept") or row.get("problem_solved") or ""
        return row.get("display_name") or row["name"], row.get("prompt_body") or ""

    def soft_delete(self, entity_type: str, entity_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, f"将{entity_type}移入回收箱")
        row = self._entity(entity_type, entity_id)
        if not row:
            raise DomainError("实体不存在或已在回收箱")
        title, summary = self._title(entity_type, row)
        deleted_at = utcnow()
        with self.db.transaction() as conn:
            conn.execute(f"UPDATE {self._tables[entity_type]} SET deleted_at=? WHERE id=?", (deleted_at, entity_id))
            if entity_type == "source":
                conn.execute("""UPDATE source_payloads SET processing_state='failed',error=?,updated_at=?
                    WHERE source_id=? AND processing_state='processing' AND COALESCE(processor,'')!='three-layer-distillation'""",
                    ("素材已移入回收箱，恢复后可重新提炼", deleted_at, entity_id))
            conn.execute("INSERT INTO trash(entity_type,entity_id,title,summary,snapshot_json,deleted_at) VALUES (?,?,?,?,?,?)",
                         (entity_type, entity_id, title, summary[:500], json.dumps(row, ensure_ascii=False), deleted_at))
            self.db.outbox(conn, entity_type, entity_id, "delete", {"target": "feishu_wiki", "id": entity_id, "title": title, "deleted_at": deleted_at, "trash": True})
            audit(conn, "trash_soft_delete", entity_type, entity_id, actor, {"title": title})
        if entity_type == "decision":
            self.sentinel.cancel(entity_id, "human move decision to trash")
        return {"id": entity_id, "entity_type": entity_type, "deleted": True, "trashed": True, "deleted_at": deleted_at}

    def list_trash(self, entity_type: str = "") -> list[dict]:
        if entity_type:
            if entity_type not in self._tables:
                raise DomainError("回收箱类型无效")
            return self.db.fetch("SELECT * FROM trash WHERE entity_type=? ORDER BY deleted_at DESC", (entity_type,))
        return self.db.fetch("SELECT * FROM trash ORDER BY deleted_at DESC")

    def restore_trash(self, entity_type: str, entity_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "从回收箱恢复")
        entry = self.db.one("SELECT * FROM trash WHERE entity_type=? AND entity_id=?", (entity_type, entity_id))
        row = self._entity(entity_type, entity_id, include_deleted=True)
        if not entry or not row or not row.get("deleted_at"):
            raise DomainError("回收箱条目不存在")
        with self.db.transaction() as conn:
            conn.execute(f"UPDATE {self._tables[entity_type]} SET deleted_at=NULL WHERE id=?", (entity_id,))
            conn.execute("DELETE FROM trash WHERE entity_type=? AND entity_id=?", (entity_type, entity_id))
            self.db.outbox(conn, entity_type, entity_id, "upsert", {"target": "feishu_wiki", "id": entity_id, "restored": True})
            audit(conn, "trash_restore", entity_type, entity_id, actor, {"title": entry["title"]})
        if entity_type == "decision" and row["status"] == "tracking":
            self.sentinel.register_review(entity_id, row["question"], row["review_due_at"])
        return {"id": entity_id, "entity_type": entity_type, "restored": True}

    def _purge_source(self, conn, entity_id: str) -> None:
        conn.execute("UPDATE cognitive_nodes SET source_id=NULL,segment_id=NULL WHERE source_id=? OR segment_id IN(SELECT id FROM segments WHERE source_id=?)", (entity_id, entity_id))
        conn.execute("UPDATE decision_evidences SET source_id=NULL,segment_id=NULL WHERE source_id=? OR segment_id IN(SELECT id FROM segments WHERE source_id=?)", (entity_id, entity_id))
        conn.execute("UPDATE ingest_jobs SET source_id=NULL WHERE source_id=?", (entity_id,))
        conn.execute("DELETE FROM sources WHERE id=?", (entity_id,))

    def _purge_node(self, conn, entity_id: str) -> None:
        conn.execute("UPDATE decision_evidences SET node_id=NULL WHERE node_id=?", (entity_id,))
        conn.execute("UPDATE guoxue_reflections SET node_id=NULL WHERE node_id=?", (entity_id,))
        conn.execute("UPDATE guoxue_reflections SET other_node_id=NULL WHERE other_node_id=?", (entity_id,))
        conn.execute("UPDATE guoxue_daily SET context_node_id=NULL WHERE context_node_id=?", (entity_id,))
        conn.execute("DELETE FROM context_segments WHERE node_id=?", (entity_id,))
        conn.execute("DELETE FROM cognitive_nodes WHERE id=?", (entity_id,))

    def _purge_skill(self, conn, entity_id: str) -> None:
        for table, column in (("skill_runs", "skill_id"), ("source_payloads", "selected_skill_id"),
                              ("drill_sessions", "selected_skill_id"), ("ingest_jobs", "selected_skill_id"),
                              ("rsi_experiments", "skill_id")):
            conn.execute(f"UPDATE {table} SET {column}=NULL WHERE {column}=?", (entity_id,))
        conn.execute("UPDATE skills_registry SET prev_version_id=NULL WHERE prev_version_id=?", (entity_id,))
        conn.execute("DELETE FROM skills_registry WHERE id=?", (entity_id,))

    def purge_trash(self, entity_type: str, entity_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "彻底删除回收箱条目")
        entry = self.db.one("SELECT * FROM trash WHERE entity_type=? AND entity_id=?", (entity_type, entity_id))
        if not entry or not self._entity(entity_type, entity_id, include_deleted=True):
            raise DomainError("回收箱条目不存在")
        original_keys: list[str] = []
        with self.db.transaction() as conn:
            if entity_type == "source":
                original_keys = [
                    row[0] for row in conn.execute(
                        "SELECT DISTINCT url FROM ingest_jobs WHERE source_id=? AND url LIKE 'document:%'", (entity_id,)
                    )
                ]
                self._purge_source(conn, entity_id)
            elif entity_type == "cognitive_node":
                self._purge_node(conn, entity_id)
            elif entity_type == "skill":
                self._purge_skill(conn, entity_id)
            elif entity_type == "project_asset":
                conn.execute("UPDATE cognitive_nodes SET project_asset_id=NULL WHERE project_asset_id=?", (entity_id,))
                conn.execute("DELETE FROM project_assets WHERE id=?", (entity_id,))
                conn.execute("DELETE FROM trash WHERE entity_type='trust_ledger' AND entity_id NOT IN (SELECT id FROM trust_ledger)")
            else:
                conn.execute(f"DELETE FROM {self._tables[entity_type]} WHERE id=?", (entity_id,))
            conn.execute("DELETE FROM trash WHERE entity_type=? AND entity_id=?", (entity_type, entity_id))
            if not original_keys:
                self.db.outbox(conn, entity_type, entity_id, "delete", {"target": "feishu_wiki", "id": entity_id, "title": entry["title"], "purged": True})
            audit(conn, "trash_purge", entity_type, entity_id, actor, {"title": entry["title"]})
        result = {"id": entity_id, "entity_type": entity_type, "purged": True}
        if original_keys:
            from .documents import DocumentIngestionManager

            result["original_cleanup"] = (
                "complete" if DocumentIngestionManager(self).remove_unreferenced_originals(original_keys) else "failed"
            )
        return result

    def empty_trash(self, human_token: str = "") -> dict:
        require_human(human_token, "清空回收箱")
        entries = self.list_trash()
        purged = 0
        for entry in entries:
            try:
                self.purge_trash(entry["entity_type"], entry["entity_id"], human_token)
            except DomainError as exc:
                if str(exc) != "回收箱条目不存在":
                    raise
            else:
                purged += 1
        return {"purged": purged}
