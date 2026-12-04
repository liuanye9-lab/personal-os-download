from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import utcnow
from ..human_gate import assert_not_engaged
from .base import DomainError, _id


class EmployeeService:
    """Context water levels, budgets, durable task leases, and exceptions."""

    def employee(self, employee_id: str) -> dict:
        employee = self.db.one("SELECT * FROM employees WHERE id=?", (employee_id,))
        if not employee:
            raise DomainError("数字员工不存在")
        segments = self.db.fetch("""SELECT c.id,c.kind,c.token_count,substr(c.content,1,160) content,c.created_at,c.node_id
            FROM context_segments c LEFT JOIN cognitive_nodes n ON n.id=c.node_id
            WHERE c.employee_id=? AND (c.node_id IS NULL OR (n.id IS NOT NULL AND n.deleted_at IS NULL AND n.revoked=0))
            ORDER BY c.created_at""", (employee_id,))
        total = sum(item["token_count"] for item in segments)
        waste = sum(item["token_count"] for item in segments if item["kind"] == "waste")
        employee.update(total=total, waste=waste, water_level=round(total / employee["context_limit"] * 100, 1), segments=segments)
        return employee

    def list_employees(self) -> list[dict]:
        return [self.employee(row["id"]) for row in self.db.fetch("SELECT id FROM employees ORDER BY rowid")]

    def add_context(self, employee_id: str, content: str, kind: str = "act", token_count: int | None = None, node_id: str | None = None) -> dict:
        self.employee(employee_id)
        if kind not in {"sys", "mem", "act", "useful", "waste"}:
            raise DomainError("上下文类型仅支持 sys / mem / act / waste")
        if not content.strip():
            raise DomainError("上下文内容不能为空")
        context_id = _id()
        tokens = token_count or max(1, len(content) // 4)
        if tokens <= 0:
            raise DomainError("token_count 必须为正数")
        with self.db.transaction() as conn:
            if node_id and not conn.execute("SELECT id FROM cognitive_nodes WHERE id=? AND revoked=0 AND deleted_at IS NULL", (node_id,)).fetchone():
                raise DomainError("关联的认知节点不存在或已停用")
            conn.execute("INSERT INTO context_segments(id,employee_id,kind,content,token_count,node_id) VALUES (?,?,?,?,?,?)", (context_id, employee_id, kind, content, tokens, node_id))
        return self.employee(employee_id)

    def compress_employee(self, employee_id: str) -> dict:
        before = self.employee(employee_id)
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM context_segments WHERE employee_id=? AND kind='waste'", (employee_id,))
        after = self.employee(employee_id)
        return {"employee_id": employee_id, "freed_tokens": before["waste"], "before_water_level": before["water_level"], "after_water_level": after["water_level"]}

    def update_budget(self, employee_id: str, monthly_budget_usd: float, auto_downgrade: bool) -> dict:
        if monthly_budget_usd < 0:
            raise DomainError("预算不能为负数")
        self.employee(employee_id)
        self.db.execute("UPDATE employees SET monthly_budget_usd=?,auto_downgrade=? WHERE id=?", (monthly_budget_usd, int(auto_downgrade), employee_id))
        return self.employee(employee_id)

    def enqueue_task(self, assigned_emp: str, idempotency_key: str, diff_snapshot: str = "", execution_plane: str = "local") -> dict:
        existing = self.db.one("SELECT * FROM agent_tasks WHERE idempotency_key=?", (idempotency_key,))
        if existing:
            return existing
        task_id = _id()
        try:
            self.db.execute("INSERT INTO agent_tasks(id,assigned_emp,execution_plane,status,idempotency_key,diff_snapshot) VALUES (?,?,?,'queued_for_local',?,?)", (task_id, assigned_emp, execution_plane, idempotency_key, diff_snapshot))
        except sqlite3.IntegrityError:
            # A concurrent enqueue with the same idempotency key is a safe read-back.
            return self.db.one("SELECT * FROM agent_tasks WHERE idempotency_key=?", (idempotency_key,))
        return self.db.one("SELECT * FROM agent_tasks WHERE id=?", (task_id,))

    def claim_task(self, employee_id: str | None = None) -> dict | None:
        assert_not_engaged(self.db, "任务派发与租约续期")
        now = datetime.now(timezone.utc)
        with self.db.transaction() as conn:
            conn.execute("UPDATE agent_tasks SET status='queued_for_local',lease_expires_at=NULL WHERE status='running' AND lease_expires_at<?", (now.isoformat(),))
            sql = "SELECT * FROM agent_tasks WHERE status='queued_for_local'"
            params: list[Any] = []
            if employee_id:
                sql += " AND assigned_emp=?"
                params.append(employee_id)
            sql += " ORDER BY created_at LIMIT 1"
            task = conn.execute(sql, tuple(params)).fetchone()
            if not task:
                return None
            lease = (now + timedelta(seconds=300)).isoformat()
            cursor = conn.execute("UPDATE agent_tasks SET status='running',lease_expires_at=? WHERE id=? AND status='queued_for_local'", (lease, task["id"]))
            if cursor.rowcount != 1:
                return None
            return dict(conn.execute("SELECT * FROM agent_tasks WHERE id=?", (task["id"],)).fetchone())

    def park_thought(self, content: str) -> dict:
        if not content.strip():
            raise DomainError("念头不能为空")
        thought_id = _id()
        self.db.execute("INSERT INTO thought_parking(id,content) VALUES (?,?)", (thought_id, content.strip()))
        return self.db.one("SELECT * FROM thought_parking WHERE id=?", (thought_id,))

    def handoff_thoughts(self) -> list[dict]:
        with self.db.transaction() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM thought_parking WHERE status='parked' ORDER BY created_at")]
            conn.execute("UPDATE thought_parking SET status='handed_off' WHERE status='parked'")
        return {"assigned_emp": "xiaoye", "thoughts": rows}

    def list_tasks(self) -> list[dict]:
        return self.db.fetch("SELECT * FROM agent_tasks ORDER BY created_at DESC")

    def list_outbox(self) -> list[dict]:
        rows = self.db.fetch("SELECT * FROM sync_outbox ORDER BY created_at DESC")
        for row in rows:
            try:
                row["payload"] = json.loads(row["payload_json"])
            except (TypeError, json.JSONDecodeError):
                row["payload"] = None
        return rows

    def exceptions(self) -> dict:
        """Aggregate only durable exceptions; no random scores or synthetic warnings."""
        items: list[dict[str, Any]] = []
        for employee in self.list_employees():
            if employee["water_level"] >= 75:
                items.append({
                    "kind": "employee_high_water", "severity": "warning", "entity_type": "employee",
                    "entity_id": employee["id"], "title": f"{employee['name']}上下文高水位",
                    "summary": f"{employee['water_level']}% · 冗余 {employee['waste']} tokens", "action": "open_employee",
                })
        for task in self.db.fetch("SELECT * FROM agent_tasks WHERE status='blocked_circuit' OR (review_strikes>0 AND status!='passed') ORDER BY created_at DESC"):
            items.append({
                "kind": "task_review", "severity": "critical" if task["status"] == "blocked_circuit" else "warning",
                "entity_type": "task", "entity_id": task["id"], "title": "铁面熔断任务" if task["status"] == "blocked_circuit" else "任务被打回",
                "summary": f"{task['assigned_emp']} · 打回 {task['review_strikes']}/2 · {task['status']}", "action": "open_employee", "employee_id": task["assigned_emp"],
            })
        now = datetime.now(timezone.utc).isoformat()
        for decision in self.db.fetch("SELECT * FROM decisions WHERE status='tracking' AND deleted_at IS NULL AND review_due_at<=? ORDER BY review_due_at", (now,)):
            items.append({
                "kind": "decision_due", "severity": "warning", "entity_type": "decision", "entity_id": decision["id"],
                "title": "决策已到复盘期", "summary": decision["question"], "action": "open_decision",
            })
        for row in self.db.fetch("SELECT * FROM sync_outbox WHERE state='dead_letter' ORDER BY created_at DESC"):
            items.append({
                "kind": "outbox_dead_letter", "severity": "critical", "entity_type": "outbox", "entity_id": row["id"],
                "title": "飞书同步进入死信", "summary": f"{row['entity_type']} · 重试 {row['retry_count']} 次 · {row['last_error'] or '无错误详情'}", "action": "open_outbox",
            })
        counts: dict[str, int] = {}
        for item in items:
            counts[item["kind"]] = counts.get(item["kind"], 0) + 1
        return {"items": items, "total": len(items), "counts": counts, "generated_at": now}
