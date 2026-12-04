from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timezone
from threading import Event
from typing import TYPE_CHECKING

from ..db import utcnow
from ..human_gate import audit, require_human
from .base import DomainError, _id
from .workflow_blackboard import add_entry, view as blackboard_view
from .workflow_engine import WorkflowEngine, publish_nourishment, update_run_status
from .workflow_templates import WorkflowTemplates, active_skill, bounded_text, snapshot_skill_valid

if TYPE_CHECKING:
    from . import PersonalOS


def _find_run(conn, run_id):
    row = conn.execute("SELECT * FROM workflow_runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        raise DomainError("工作流运行不存在")
    return row


def _expired(row) -> bool:
    lease = row["lease_expires_at"]
    return row["status"] == "running" and (not lease or datetime.fromisoformat(lease) <= datetime.now(timezone.utc))


def _view(run, steps, entries=()):
    info = dict(run)
    info.pop("request_id", None)
    info["steps"] = []
    info["blackboard"] = [blackboard_view(entry) for entry in entries]
    for step in steps:
        visible = {key: step[key] for key in (
            "id", "template_step_id", "position", "title", "instruction", "employee_id", "skill_id",
            "skill_name", "skill_version", "status", "attempt", "output", "review_reason", "error", "water_level",
            "on_rework_target", "max_auto_loops", "auto_loop_count",
        )}
        visible["human_gate"] = bool(step["human_gate"])
        for public in ("model_route", "handoff", "receipt", "context", "depends_on", "tools", "tool_inputs", "tool_receipts", "review"):
            raw = step[f"{public}_json"]
            visible[public] = json.loads(raw) if raw else None
        if _expired(step):
            visible.update({"status": "failed", "error": "步骤运行已中断或租约过期，可以重试"})
            info.update({"status": "failed", "error": visible["error"]})
        info["steps"].append(visible)
    return info


class WorkflowService:
    def __init__(self, service: PersonalOS):
        self.service = service
        self.db = service.db

    def create(self, template_id: str, user_input: str, request_id: str | None = None,
               human_token: str | None = None, goal_confirmation: dict | None = None) -> dict:
        actor = require_human(human_token, "确认工作流目标与边界") if human_token is not None else None
        WorkflowTemplates(self.db).ensure_baselines()
        user_input = bounded_text(user_input, "运行输入", 0, 20000)
        if request_id is not None:
            request_id = bounded_text(request_id, "运行请求 ID", 1, 160)
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT * FROM workflow_runs WHERE request_id=?", (request_id,)).fetchone() if request_id else None
            if existing:
                if (existing["template_id"], existing["input"]) != (template_id, user_input):
                    raise DomainError("此运行请求 ID 已用于其他模板或输入")
                run_id = existing["id"]
            else:
                template = conn.execute("SELECT * FROM workflow_templates WHERE id=?", (template_id,)).fetchone()
                if not template:
                    raise DomainError("工作流模板不存在")
                steps = WorkflowTemplates.runtime_steps(json.loads(template["steps_json"]))
                run_id, now = _id(), utcnow()
                conn.execute("""INSERT INTO workflow_runs(id,template_id,template_name,template_revision,input,request_id,status,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,'queued',?,?)""", (run_id, template_id, template["name"], template["revision"], user_input, request_id, now, now))
                add_entry(conn, run_id, "goal", {"template_id": template_id, "template_revision": template["revision"], "input": user_input})
                for position, step in enumerate(steps):
                    skill = active_skill(conn, step["skill_id"])
                    route = json.dumps(step["model_route"], ensure_ascii=False) if step.get("model_route") else None
                    conn.execute("""INSERT INTO workflow_run_steps(id,run_id,template_step_id,position,title,instruction,
                        employee_id,skill_id,skill_name,skill_version,skill_prompt,model_route_json,human_gate,status,
                        depends_on_json,on_rework_target,max_auto_loops,tools_json,tool_inputs_json)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'queued',?,?,?,?,?)""",
                        (_id(), run_id, step["id"], position, step["title"], step["instruction"], step["employee_id"],
                         skill["id"] if skill else None, skill["name"] if skill else None, skill["version"] if skill else None,
                         skill["prompt_body"] if skill else None, route, int(step["human_gate"]), json.dumps(step["depends_on"]),
                         step["on_rework_target"], step["max_auto_loops"], json.dumps(step["tools"]), json.dumps(step["tool_inputs"], ensure_ascii=False)))
            if actor and not existing:
                action = "workflow_goal_confirmed" if goal_confirmation is not None else "capsule_dispatch_workflow"
                audit(conn, action, "workflow_run", run_id, actor,
                      {"template_id": template_id, "template_revision": template["revision"],
                       "issue_codes": [item["code"] for item in (goal_confirmation or {}).get("issues", [])]})
        return self.get(run_id)

    def get(self, run_id: str) -> dict:
        with closing(self.db.connect()) as conn:
            conn.execute("BEGIN")
            run = _find_run(conn, run_id)
            rows = conn.execute("SELECT * FROM workflow_run_steps WHERE run_id=? ORDER BY position", (run_id,)).fetchall()
            entries = conn.execute("SELECT * FROM workflow_blackboard WHERE run_id=? ORDER BY created_at,id", (run_id,)).fetchall()
            return _view(run, rows, entries)

    def list(self, limit: int = 25, *, include_active: bool = False) -> list[dict]:
        with closing(self.db.connect()) as conn:
            conn.execute("BEGIN")
            if include_active:
                runs = conn.execute("""SELECT * FROM workflow_runs WHERE status IN ('queued','running','awaiting_human')
                    OR id IN (SELECT id FROM workflow_runs ORDER BY created_at DESC,id LIMIT ?) ORDER BY created_at DESC,id""", (limit,)).fetchall()
            else:
                runs = conn.execute("SELECT * FROM workflow_runs ORDER BY created_at DESC,id LIMIT ?", (limit,)).fetchall()
            if not runs:
                return []
            steps = {row["id"]: [] for row in runs}
            entries = {row["id"]: [] for row in runs}
            ids = tuple(steps)
            for start in range(0, len(ids), 500):
                group = ids[start:start + 500]
                placeholders = ",".join("?" for _ in group)
                for row in conn.execute(f"SELECT * FROM workflow_run_steps WHERE run_id IN ({placeholders}) ORDER BY position", group):
                    steps[row["run_id"]].append(row)
                for row in conn.execute(f"SELECT * FROM workflow_blackboard WHERE run_id IN ({placeholders}) ORDER BY created_at,id", group):
                    entries[row["run_id"]].append(row)
            return [_view(run, steps[run["id"]], entries[run["id"]]) for run in runs]

    def retry(self, run_id: str) -> dict:
        with self.db.transaction() as conn:
            run = _find_run(conn, run_id)
            if run["status"] != "queued":
                step = conn.execute("SELECT * FROM workflow_run_steps WHERE run_id=? AND status<>'completed' ORDER BY position LIMIT 1", (run_id,)).fetchone()
                if not step or (step["status"] != "failed" and not _expired(step)):
                    raise DomainError("只有失败或失去运行租约的步骤可以重试")
                self._requeue_step(conn, step["id"], step["review_reason"])
                update_run_status(conn, run_id, "queued")
        return self.get(run_id)

    def review(self, run_id: str, step_id: str, action: str, attempt: int, reason: str, token: str) -> dict:
        actor = require_human(token, "工作流步骤放行或打回")
        if action not in {"approve", "rework"}:
            raise DomainError("工作流人工操作仅接受 approve 或 rework")
        reason = bounded_text(reason, "打回原因" if action == "rework" else "人工说明", 1 if action == "rework" else 0, 2400)
        with self.db.transaction() as conn:
            _find_run(conn, run_id)
            step = conn.execute("SELECT * FROM workflow_run_steps WHERE id=? AND run_id=?", (step_id, run_id)).fetchone()
            if not step:
                raise DomainError("工作流步骤不存在")
            decision = conn.execute("SELECT action,reason FROM workflow_step_reviews WHERE step_id=? AND attempt=?", (step_id, attempt)).fetchone()
            if decision:
                if (decision["action"], decision["reason"]) != (action, reason):
                    raise DomainError("该次步骤已审核，请查看最新运行状态")
            else:
                self._review_step(conn, step, action, attempt, reason, actor)
        return self.get(run_id)

    def _review_step(self, conn, step, action, attempt, reason, actor):
        if step["status"] != "awaiting_human" or not step["human_gate"] or step["attempt"] != attempt or not step["skill_run_id"]:
            raise DomainError("此步骤当前未等待本次人工审核")
        if not snapshot_skill_valid(conn, step["skill_id"]):
            raise DomainError("此步骤的 Skill 已停用或回收。恢复 Skill 后再处理，已有产物保留")
        review_id, run_id, step_id = _id(), step["run_id"], step["id"]
        conn.execute("""INSERT INTO workflow_step_reviews(id,run_id,step_id,attempt,employee_id,skill_id,skill_version,skill_run_id,
            action,reason,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (review_id, run_id, step_id, attempt, step["employee_id"], step["skill_id"], step["skill_version"], step["skill_run_id"], action, reason, utcnow()))
        audit(conn, f"workflow_step_{action}", "workflow_step_review", review_id, actor, {
            "run_id": run_id, "step_id": step_id, "attempt": attempt, "employee_id": step["employee_id"],
            "skill_id": step["skill_id"], "skill_version": step["skill_version"], "skill_run_id": step["skill_run_id"], "reason": reason,
        })
        add_entry(conn, run_id, "review", {"action": action, "attempt": attempt, "reason": reason, "actor": actor}, step_id)
        if action == "rework":
            self._requeue_step(conn, step_id, reason)
        else:
            conn.execute("UPDATE workflow_run_steps SET status='completed' WHERE id=?", (step_id,))
            publish_nourishment(conn, step, json.loads(step["handoff_json"]))
        update_run_status(conn, run_id, "queued")

    @staticmethod
    def _requeue_step(conn, step_id, reason):
        conn.execute("""UPDATE workflow_run_steps SET status='queued',attempt=attempt+1,output=NULL,handoff_json=NULL,
            receipt_json=NULL,context_json=NULL,skill_run_id=NULL,water_level=NULL,review_reason=?,error=NULL,
            review_json=NULL,tool_receipts_json='[]',lease_token=NULL,lease_expires_at=NULL WHERE id=?""", (reason, step_id))

    def reflow_step(self, run_id: str, step_id: str, reflow_type: str, token: str) -> dict:
        actor = require_human(token, "工作流成果回流 HumanOS")
        if reflow_type not in {"play", "pit"}:
            raise DomainError("回流类型必须是 play 或 pit")
        with closing(self.db.connect()) as conn:
            step = conn.execute("SELECT * FROM workflow_run_steps WHERE id=? AND run_id=?", (step_id, run_id)).fetchone()
        if not step or step["status"] != "completed" or not step["output"]:
            raise DomainError("只有已完成步骤的成果可以回流 HumanOS")
        label = f"{step['title']}·{'验证打法' if reflow_type == 'play' else '踩坑边界'}"[:120]
        node = self.service.create_cognitive_node({
            "label": label, "kind": "verified" if reflow_type == "play" else "hypothesis", "quadrant": "left",
            "axiom": step["output"], "failure_boundary": step["output"] if reflow_type == "pit" else "需在新的真实决策中继续校准",
            "confidence": 60, "human_edit_ratio": 1.0,
        }, token)
        with self.db.transaction() as conn:
            add_entry(conn, run_id, "reflow", {"reflow_type": reflow_type, "node_id": node["id"], "label": label}, step_id)
            audit(conn, "workflow_reflow", "cognitive_node", node["id"], actor, {"run_id": run_id, "step_id": step_id, "type": reflow_type})
        return {"node": node, "run": self.get(run_id)}

    def advance(self, run_id: str, stop: Event | None = None) -> None:
        WorkflowEngine(self.service).advance(run_id, stop)

    def resume_pending(self, stop: Event | None = None) -> None:
        """Resume queued attempts, leaving expired or failed attempts for explicit retry."""
        for row in self.db.fetch("SELECT id FROM workflow_runs WHERE status='queued' ORDER BY created_at,id"):
            if stop and stop.is_set():
                break
            self.advance(row["id"], stop)
