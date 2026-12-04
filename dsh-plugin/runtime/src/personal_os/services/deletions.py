from __future__ import annotations

from ..db import utcnow
from ..human_gate import audit, require_human
from .base import DomainError


class DeletionService:
    """Entity trash entry points plus non-trash thought, branch and archive actions."""

    def delete_source(self, source_id: str, human_token: str = "") -> dict:
        return self.soft_delete("source", source_id, human_token)

    def delete_cognitive_node(self, node_id: str, human_token: str = "") -> dict:
        return self.soft_delete("cognitive_node", node_id, human_token)

    def delete_decision(self, decision_id: str, human_token: str = "") -> dict:
        return self.soft_delete("decision", decision_id, human_token)

    def delete_guoxue_reflection(self, reflection_id: str, human_token: str = "") -> dict:
        return self.soft_delete("guoxue_reflection", reflection_id, human_token)

    def delete_skill(self, skill_id: str, human_token: str = "") -> dict:
        return self.soft_delete("skill", skill_id, human_token)

    def delete_thought(self, thought_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "删除暂存念头")
        if not self.db.one("SELECT id FROM thought_parking WHERE id=?", (thought_id,)):
            raise DomainError("暂存念头不存在")
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM thought_parking WHERE id=?", (thought_id,))
            audit(conn, "delete_thought", "thought", thought_id, actor)
        return {"id": thought_id, "deleted": True}

    def delete_drill_node(self, session_id: str, node_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "删除思维导图分支")
        branch = self.db.one(
            """SELECT b.id,s.segment_id,g.keyword FROM drill_branches b
               JOIN drill_sessions s ON s.id=b.session_id JOIN segments g ON g.id=s.segment_id
               WHERE b.id=? AND b.session_id=?""", (node_id, session_id),
        )
        if not branch:
            raise DomainError("思维树分支不存在或不属于当前会话")
        with self.db.transaction() as conn:
            rows = conn.execute(
                """WITH RECURSIVE descendants(id) AS (
                       SELECT id FROM drill_branches WHERE id=? AND session_id=?
                       UNION ALL SELECT b.id FROM drill_branches b JOIN descendants d ON b.parent_id=d.id
                   ) SELECT id FROM descendants""", (node_id, session_id),
            ).fetchall()
            ids = [row[0] for row in rows]
            placeholders = ",".join("?" for _ in ids)
            conn.execute(f"DELETE FROM drill_branches WHERE id IN ({placeholders})", ids)
            self.db.outbox(conn, "drill_session", session_id, "upsert", {
                "target": "feishu_wiki", "entity_type": "drill_session", "entity_id": session_id,
                "operation": "upsert", "deleted_node_ids": ids,
            })
            audit(conn, "delete_drill_node", "drill_session", session_id, actor, {"node_id": node_id, "deleted_nodes": len(ids)})
        result = self._drill_payload(branch["segment_id"], branch["keyword"] or "核心判断")
        result["deleted_node_ids"] = ids
        return result

    def archive_decision(self, decision_id: str, reason: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "取消或归档决策")
        decision = self.get_decision(decision_id)
        if decision["status"] != "tracking":
            raise DomainError(f"决策已处于 {decision['status']}，不能重复归档或改写")
        archived_at = utcnow()
        with self.db.transaction() as conn:
            conn.execute("UPDATE decisions SET status='archived',archived_at=?,archive_reason=? WHERE id=? AND status='tracking'",
                         (archived_at, reason.strip()[:500], decision_id))
            self.db.outbox(conn, "decision", decision_id, "archive", {
                "target": "feishu_wiki", "entity_type": "decision", "entity_id": decision_id,
                "operation": "archive", "archived_at": archived_at, "archive_reason": reason.strip()[:500],
                "review_due_at": decision["review_due_at"],
            })
            audit(conn, "archive_decision", "decision", decision_id, actor, {"reason": reason.strip()[:500], "review_due_at": decision["review_due_at"]})
        self.sentinel.cancel(decision_id, "human archive without calibration")
        self._mirror_decision(decision_id, "human archive decision without changing calibration")
        return self.get_decision(decision_id)
