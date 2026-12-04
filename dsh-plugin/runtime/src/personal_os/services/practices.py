from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..db import utcnow
from ..human_gate import audit, require_human
from .base import DomainError, _id


def insert_practice(conn, node_id: str, experiment: str) -> dict:
    """Insert inside the caller's transaction; the caller owns the human gate."""
    experiment = experiment.strip()
    if not 4 <= len(experiment) <= 500:
        raise DomainError("72 小时最小实践应为 4–500 个字符")
    practice_id = _id()
    now = datetime.now(timezone.utc)
    due_at = (now + timedelta(hours=72)).isoformat()
    conn.execute("""INSERT INTO practice_commitments(id,node_id,experiment,due_at,created_at)
        VALUES (?,?,?,?,?)""", (practice_id, node_id, experiment, due_at, now.isoformat()))
    return {"id": practice_id, "node_id": node_id, "experiment": experiment,
            "due_at": due_at, "status": "pending", "created_at": now.isoformat()}


class PracticeService:
    def __init__(self, db):
        self.db = db

    def create(self, node_id: str, experiment: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "绑定 72 小时最小实践")
        with self.db.transaction() as conn:
            if not conn.execute("SELECT id FROM cognitive_nodes WHERE id=? AND deleted_at IS NULL AND revoked=0", (node_id,)).fetchone():
                raise DomainError("只能为当前有效公理绑定实践")
            if conn.execute("SELECT 1 FROM practice_commitments WHERE node_id=? AND status='pending'", (node_id,)).fetchone():
                raise DomainError("该公理已有待回填的实践，请先完成现实反馈")
            result = insert_practice(conn, node_id, experiment)
            audit(conn, "create_practice", "practice", result["id"], actor, {"node_id": node_id})
        return self.get(result["id"])

    def get(self, practice_id: str) -> dict:
        row = self.db.one("""SELECT p.*,n.label AS node_label,n.axiom,n.source_id
            FROM practice_commitments p JOIN cognitive_nodes n ON n.id=p.node_id WHERE p.id=?""", (practice_id,))
        if not row:
            raise DomainError("实践承诺不存在")
        row["due"] = row["status"] == "pending" and row["due_at"] <= utcnow()
        return row

    def list(self, status: str = "") -> list[dict]:
        if status not in {"", "pending", "completed", "due"}:
            raise DomainError("实践筛选仅支持 pending / completed / due")
        where, params = "", ()
        if status == "pending":
            where = "WHERE p.status='pending'"
        elif status == "completed":
            where = "WHERE p.status='completed'"
        elif status == "due":
            where, params = "WHERE p.status='pending' AND p.due_at<=?", (utcnow(),)
        rows = self.db.fetch(f"""SELECT p.*,n.label AS node_label,n.axiom,n.source_id
            FROM practice_commitments p JOIN cognitive_nodes n ON n.id=p.node_id
            {where} ORDER BY p.status,p.due_at,p.created_at""", params)
        now = utcnow()
        for row in rows:
            row["due"] = row["status"] == "pending" and row["due_at"] <= now
        return rows

    def feedback(self, practice_id: str, outcome: str, feedback: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "回填 72 小时实践现实反馈")
        if outcome not in {"effective", "ineffective", "inconclusive"}:
            raise DomainError("实践结果仅支持 effective / ineffective / inconclusive")
        feedback = feedback.strip()
        if not 2 <= len(feedback) <= 4000:
            raise DomainError("现实反馈应为 2–4000 个字符")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT status FROM practice_commitments WHERE id=?", (practice_id,)).fetchone()
            if not row or row["status"] != "pending":
                raise DomainError("该实践已回填，不能覆盖既有现实证据")
            completed_at = utcnow()
            conn.execute("""UPDATE practice_commitments SET status='completed',outcome=?,feedback=?,completed_at=?
                WHERE id=? AND status='pending'""", (outcome, feedback, completed_at, practice_id))
            audit(conn, "practice_feedback", "practice", practice_id, actor, {"outcome": outcome})
        return self.get(practice_id)


def due_practice_summary(db, limit: int = 3) -> dict:
    """A bounded, read-only reminder projection shared by capsule and Feishu."""
    rows = db.fetch("""SELECT p.id,p.node_id,p.experiment,p.due_at,n.label AS node_label,n.source_id,
        COUNT(*) OVER() AS total FROM practice_commitments p
        JOIN cognitive_nodes n ON n.id=p.node_id AND n.deleted_at IS NULL AND n.revoked=0
        WHERE p.status='pending' AND p.due_at<=?
        ORDER BY p.due_at,p.created_at,p.id LIMIT ?""", (utcnow(), max(1, min(limit, 10))))
    return {"due_practice_count": rows[0]["total"] if rows else 0, "due_practices": rows}


def practice_metrics(db) -> dict:
    row = db.one("""SELECT COUNT(*) total,
        SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END) pending,
        SUM(CASE WHEN status='pending' AND due_at<=? THEN 1 ELSE 0 END) due,
        SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) completed,
        SUM(CASE WHEN outcome='effective' THEN 1 ELSE 0 END) effective,
        SUM(CASE WHEN outcome='ineffective' THEN 1 ELSE 0 END) ineffective,
        SUM(CASE WHEN outcome='inconclusive' THEN 1 ELSE 0 END) inconclusive
        FROM practice_commitments""", (utcnow(),)) or {}
    total, completed = row.get("total") or 0, row.get("completed") or 0
    return {key: row.get(key) or 0 for key in ("total", "pending", "due", "completed", "effective", "ineffective", "inconclusive")} | {
        "feedback_rate": round(completed / total, 4) if total else None,
        "effective_rate": round((row.get("effective") or 0) / completed, 4) if completed else None,
    }
