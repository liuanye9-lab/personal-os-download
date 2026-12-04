from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .services import PersonalOS


def _object(raw: str | None) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def _workflows(service: PersonalOS) -> dict[str, Any]:
    rows = service.db.fetch("""SELECT r.id AS run_id,r.template_name,r.status,r.updated_at,
        s.id AS step_id,s.title AS step_title,s.position,s.status AS step_status,s.attempt,
        s.employee_id,e.name AS employee_name,s.model_route_json,s.handoff_json,sr.model,
        (SELECT COUNT(*) FROM workflow_run_steps waiting
         WHERE waiting.run_id=r.id AND waiting.status='awaiting_human') AS pending_count
        FROM workflow_runs r
        LEFT JOIN workflow_run_steps s ON s.id=(
            SELECT candidate.id FROM workflow_run_steps candidate
            WHERE candidate.run_id=r.id AND candidate.status IN ('queued','running','awaiting_human','failed')
            ORDER BY CASE candidate.status WHEN 'awaiting_human' THEN 0 WHEN 'running' THEN 1
                WHEN 'failed' THEN 2 ELSE 3 END,candidate.position LIMIT 1)
        LEFT JOIN employees e ON e.id=s.employee_id
        LEFT JOIN skill_runs sr ON sr.id=s.skill_run_id
        WHERE r.status IN ('queued','running','awaiting_human')
        ORDER BY CASE r.status WHEN 'awaiting_human' THEN 0 ELSE 1 END,r.updated_at DESC,r.id LIMIT 12""")
    items = []
    for row in rows:
        route, handoff = _object(row.pop("model_route_json")), _object(row.pop("handoff_json"))
        summary = next((str(handoff.get(key, "")).strip() for key in ("summary", "next_action", "handoff")
                        if str(handoff.get(key, "")).strip()), "")
        if not summary:
            action = "待你拍板" if row["step_status"] == "awaiting_human" else "正在处理"
            summary = f"{action}：{row['step_title'] or row['template_name']}"
        row["handoff_summary"] = summary[:360]
        row["model"] = row["model"] or route.get("dsh_model") or route.get("model") or "未指定"
        row["employee_name"] = row["employee_name"] or row["employee_id"] or "待分配"
        row["pending_count"] = int(row["pending_count"] or 0)
        items.append(row)
    return {"items": items, "pending_total": sum(item["pending_count"] for item in items)}


def _background_jobs(service: PersonalOS) -> list[dict[str, Any]]:
    rows = service.db.fetch("""SELECT j.id,j.platform AS kind,j.status,j.stage,j.progress,j.updated_at,
        COALESCE(s.title,'新捕获任务') AS title,j.error,j.source_id
        FROM ingest_jobs j LEFT JOIN sources s ON s.id=j.source_id AND s.deleted_at IS NULL
        WHERE (j.source_id IS NULL OR s.id IS NOT NULL)
          AND (j.status IN ('queued','extracting','distilling')
               OR (j.status IN ('failed','interrupted') AND datetime(j.updated_at)>=datetime('now','-24 hours')))
        ORDER BY j.updated_at DESC,j.id LIMIT 8""")
    jobs = []
    for row in rows:
        row["error_summary"] = str(row.pop("error") or "")[:360]
        row["retryable"] = row["status"] in {"failed", "interrupted"}
        row["source_id"] = None if row["kind"] == "voice" else row["source_id"]
        jobs.append(row)
    voices = service.db.fetch("""SELECT id,status,error,created_at FROM voice_drafts
        WHERE status='processing' OR (status='failed' AND datetime(created_at)>=datetime('now','-24 hours'))
        ORDER BY created_at DESC,id LIMIT 4""")
    for voice in voices:
        jobs.append({"id": voice["id"], "kind": "voice", "title": "语音分流", "status": voice["status"],
                     "stage": "本地转写与候选分流", "progress": 35 if voice["status"] == "processing" else 100,
                     "updated_at": voice["created_at"], "source_id": None,
                     "error_summary": str(voice["error"] or "")[:360], "retryable": False})
    return sorted(jobs, key=lambda item: (item["updated_at"] or "", item["id"]), reverse=True)[:12]


def _mini_bi(service: PersonalOS) -> dict[str, Any]:
    roi = service._time_roi(30, {})
    marked = service.db.one("""SELECT COUNT(*) AS n FROM current_segments g
        JOIN sources s ON s.id=g.source_id AND s.deleted_at IS NULL
        WHERE g.marked_by_human=1
          AND NOT EXISTS(SELECT 1 FROM drill_sessions d WHERE d.segment_id=g.id)
          AND NOT EXISTS(SELECT 1 FROM cognitive_nodes n WHERE n.segment_id=g.id AND n.deleted_at IS NULL)""")["n"]
    axioms = service.db.one("""SELECT COUNT(*) AS n FROM cognitive_nodes
        WHERE kind='verified' AND revoked=0 AND deleted_at IS NULL""")["n"]
    due = service.db.one("""SELECT COUNT(*) AS n FROM decisions
        WHERE status='tracking' AND deleted_at IS NULL AND julianday(review_due_at)<=julianday(?)""",
                         (datetime.now(timezone.utc).isoformat(),))["n"]
    return {"time_roi": roi, "pending_highlights": int(marked), "active_axioms": int(axioms), "due_reviews": int(due)}


def build_capsule_projection(service: PersonalOS, summary: dict[str, Any]) -> dict[str, Any]:
    daily = service.today_anchor()
    skills = [item for item in summary["available_skills"] if item["enabled"]]
    defaults = summary["capture_defaults"]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "workflows": _workflows(service),
        "background_jobs": _background_jobs(service),
        "mini_bi": _mini_bi(service),
        "today_guoxue": {key: daily.get(key) for key in (
            "day", "quote_id", "classic", "quote", "bridge", "reason", "available", "cached", "anchor_algorithm")},
        "feishu": dict(summary["feishu_status"]),
        "skills": {"enabled": skills, "default_capture_skill_id": defaults["skill_id"],
                   "prefix_instruction": defaults["prefix_instruction"]},
    }
