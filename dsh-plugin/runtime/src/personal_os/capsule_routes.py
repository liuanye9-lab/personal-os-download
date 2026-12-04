from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Body, Header, Query

from .capsule_hub import build_capsule_projection
from .config import load_config
from .feishu import FeishuBridge
from .feed_digest import high_relevance_count
from .human_gate import audit, kill_switch_state, require_human
from .services import DomainError, PersonalOS
from .services.brain_search import BrainSearch
from .services.ingest import UrlIngestionManager
from .services.practices import due_practice_summary
from .services.workflows import WorkflowService


def _link(payload: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
    base = current or {"kind": "web", "title": "", "url": "", "icon": "link", "sort_order": 0, "enabled": 1}
    data = {key: payload.get(key, base[key]) for key in ("kind", "title", "url", "icon", "sort_order", "enabled")}
    data["kind"] = str(data["kind"])
    data["title"] = str(data["title"]).strip()
    data["url"] = str(data["url"]).strip()
    data["icon"] = str(data["icon"]).strip() or "link"
    if data["kind"] not in {"web", "feishu", "workspace"}:
        raise DomainError("快捷入口 kind 仅支持 web / feishu / workspace")
    if not data["title"] or len(data["title"]) > 120 or len(data["url"]) > 2048 or len(data["icon"]) > 40:
        raise DomainError("快捷入口标题必填且不超过 120 字，URL 不超过 2048 字")
    try:
        data["sort_order"] = max(0, min(9999, int(data["sort_order"])))
        data["enabled"] = int(bool(data["enabled"]))
    except (TypeError, ValueError) as exc:
        raise DomainError("sort_order 必须是整数") from exc
    if not data["url"]:
        if data["kind"] != "feishu" or data["enabled"]:
            raise DomainError("已启用的快捷入口必须填写 URL")
        return data
    parsed = urlparse(data["url"])
    allowed = {"http", "https"} if data["kind"] != "workspace" else {"http", "https", "personal-os", "lay-island"}
    if parsed.scheme not in allowed or (parsed.scheme in {"http", "https"} and not parsed.hostname):
        raise DomainError("快捷入口仅允许有效的 HTTP(S) URL；工作区深链可使用 personal-os 或 lay-island")
    if data["kind"] == "feishu" and (parsed.scheme != "https" or not (parsed.hostname or "").endswith(("feishu.cn", "larksuite.com"))):
        raise DomainError("飞书入口仅允许 feishu.cn / larksuite.com 的 HTTPS URL")
    return data


def _rows(service: PersonalOS, enabled_only: bool = False) -> list[dict[str, Any]]:
    where = "WHERE enabled=1" if enabled_only else ""
    rows = service.db.fetch(f"SELECT * FROM capsule_links {where} ORDER BY sort_order,created_at,id")
    for row in rows:
        row["enabled"] = bool(row["enabled"])
    return rows


def _capture_defaults(service: PersonalOS) -> dict[str, Any]:
    row = service.db.one("SELECT skill_id,prefix_instruction,default_panel,updated_at FROM capsule_capture_defaults WHERE singleton=1")
    return row or {"skill_id": None, "prefix_instruction": "", "default_panel": "capture", "updated_at": None}


def _capture_skills(service: PersonalOS) -> list[dict[str, Any]]:
    return [{"id": row["id"], "name": row["name"], "display_name": row["display_name"] or row["name"],
             "version": row["version"], "enabled": bool(row["enabled"]), "bound_ui_action": row["bound_ui_action"]}
            for row in service.list_skills()]


def build_capsule_summary(service: PersonalOS, bridge: FeishuBridge) -> dict[str, Any]:
    employees = service.list_employees()
    now = datetime.now(timezone.utc).isoformat()
    counts = service.db.one("""SELECT
        SUM(CASE WHEN state IN ('pending','failed') THEN 1 ELSE 0 END) pending,
        SUM(CASE WHEN state='dead_letter' THEN 1 ELSE 0 END) dead_letter FROM sync_outbox""")
    feishu = load_config().get("feishu", {})
    from .feishu_ws import feishu_ws_status
    websocket = feishu_ws_status(service.db.path.parent)
    recent = service.db.fetch("""SELECT s.id,s.title,s.state,s.channel,s.created_at,p.processing_state
        FROM sources s LEFT JOIN source_payloads p ON p.source_id=s.id
        WHERE s.channel='capsule' AND s.deleted_at IS NULL ORDER BY s.created_at DESC,s.id DESC LIMIT 3""")
    pending_workflows = service.db.fetch("""SELECT r.id,r.template_name AS title,s.id AS step_id,s.title AS step_title,s.attempt
        FROM workflow_runs r JOIN workflow_run_steps s ON s.run_id=r.id AND s.status='awaiting_human'
        WHERE r.status='awaiting_human' ORDER BY r.updated_at DESC,r.id,s.position LIMIT 5""")
    today = datetime.now().astimezone().date().isoformat()
    daily = service.db.one("SELECT day,quote_id,classic,quote,bridge,reason FROM guoxue_daily WHERE day=?", (today,))
    ingest_jobs = service.db.fetch("""SELECT j.id,j.platform,j.source_id,j.status,j.stage,j.progress,j.updated_at,s.title
        FROM ingest_jobs j LEFT JOIN sources s ON s.id=j.source_id AND s.deleted_at IS NULL
        WHERE (j.source_id IS NULL OR s.id IS NOT NULL)
          AND j.status IN ('queued','extracting','distilling','interrupted') ORDER BY j.updated_at DESC,j.id LIMIT 3""")
    recent_ingest = service.db.one("""SELECT j.id,j.platform,j.source_id,j.status,j.stage,j.progress,j.updated_at,j.completed_at,s.title
        FROM ingest_jobs j LEFT JOIN sources s ON s.id=j.source_id AND s.deleted_at IS NULL
        WHERE j.source_id IS NULL OR s.id IS NOT NULL ORDER BY j.updated_at DESC,j.id LIMIT 1""")
    return {
        "source_count": service.db.one("SELECT COUNT(*) AS n FROM sources WHERE deleted_at IS NULL")["n"],
        "high_relevance_feeds_count": high_relevance_count(service.db),
        **due_practice_summary(service.db),
        "high_water_employees": sum(employee["water_level"] >= 75 for employee in employees),
        "circuit_breaks": service.db.one("SELECT COUNT(*) AS n FROM agent_tasks WHERE status='blocked_circuit'")["n"],
        "due_decisions": service.db.one("SELECT COUNT(*) AS n FROM decisions WHERE status='tracking' AND deleted_at IS NULL AND review_due_at<=?", (now,))["n"],
        "kill_switch_engaged": bool(kill_switch_state(service.db).get("engaged")),
        "pending_workflows": pending_workflows,
        "daily_guoxue": {**daily, "available": True} if daily else {"day": today, "available": False},
        "ingest_jobs": ingest_jobs,
        "recent_ingest": recent_ingest,
        "capture_defaults": _capture_defaults(service),
        "available_skills": _capture_skills(service),
        "links": _rows(service, enabled_only=True),
        "feishu_status": {
            "state": "connected" if websocket["state"] == "connected" else ("configured" if bridge.executable else "not_configured"),
            "websocket_state": websocket["state"],
            "app_credentials_configured": websocket["credentials_configured"],
            "last_event_at": websocket["last_event_at"],
            "cli_configured": bool(bridge.executable),
            "outbox_pending": counts["pending"] or 0,
            "outbox_dead_letter": counts["dead_letter"] or 0,
            "bitable_url": feishu.get("bitable_url", ""),
            "wiki_url": feishu.get("wiki_url", ""),
            "bot_url": feishu.get("bot_url", ""),
        },
        "recent_captures": recent,
    }


def build_capsule_hub(service: PersonalOS, bridge: FeishuBridge) -> dict[str, Any]:
    summary = build_capsule_summary(service, bridge)
    return {**summary, **build_capsule_projection(service, summary)}


def create_capsule_routes(service_getter: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/capsule", tags=["capsule"])

    @router.get("/hub")
    def hub():
        service = service_getter()
        return build_capsule_hub(service, FeishuBridge(service.db))

    @router.post("/workflows", status_code=202)
    def dispatch_workflow(background: BackgroundTasks, payload: dict = Body(...),
                          x_human_token: str = Header(default="", alias="X-Human-Token")):
        template_id = str(payload.get("template_id", "")).strip()
        user_input = str(payload.get("input", "")).strip()
        if not template_id or not user_input:
            raise DomainError("派发工作流必须选择模板并填写任务")
        manager = WorkflowService(service_getter())
        request_id = str(payload.get("request_id") or uuid.uuid4())
        run = manager.create(template_id, user_input, request_id, x_human_token)
        if run["status"] == "queued":
            background.add_task(manager.advance, run["id"])
        return {"run_id": run["id"], "template_name": run["template_name"], "status": run["status"]}

    @router.post("/workflows/{run_id}/steps/{step_id}/review")
    def review_workflow(run_id: str, step_id: str, background: BackgroundTasks, payload: dict = Body(...),
                        x_human_token: str = Header(default="", alias="X-Human-Token")):
        manager = WorkflowService(service_getter())
        run = manager.review(run_id, step_id, str(payload.get("action", "")), int(payload.get("attempt", 0)),
                             str(payload.get("reason", "")), x_human_token)
        if run["status"] == "queued":
            background.add_task(manager.advance, run_id)
        return {"run_id": run_id, "status": run["status"], "steps": [
            {"id": step["id"], "status": step["status"], "attempt": step["attempt"]} for step in run["steps"]]}

    @router.post("/decisions", status_code=201)
    def record_light_decision(payload: dict = Body(...),
                              x_human_token: str = Header(default="", alias="X-Human-Token")):
        service = service_getter()
        data = dict(payload)
        if not str(data.get("question", "")).strip() or not str(data.get("conclusion", "")).strip():
            raise DomainError("轻决策必须填写问题与结论")
        if len(str(data["question"])) > 4000 or len(str(data["conclusion"])) > 12000:
            raise DomainError("轻决策问题最多 4000 字，结论最多 12000 字")
        data["tier"] = "light"
        if not data.get("evidences"):
            anchor = service.today_anchor()
            classic = str(anchor["classic"]).strip().strip("《》")
            data["evidences"] = [{"evidence_type": "guoxue", "node_id": None,
                                  "summary": f"《{classic}》：{anchor['quote']}"}]
        saved = service.record_decision(data, x_human_token)
        return {"id": saved["id"], "status": saved["status"], "review_due_at": saved["review_due_at"]}

    @router.post("/guoxue/reflections", status_code=201)
    def record_guoxue_reflection(payload: dict = Body(...),
                                 x_human_token: str = Header(default="", alias="X-Human-Token")):
        return service_getter().record_daily_reflection(str(payload.get("reflection", "")), x_human_token)

    @router.post("/background-jobs/{job_id}/retry", status_code=202)
    def retry_background_job(job_id: str, payload: dict = Body(default={}),
                             x_human_token: str = Header(default="", alias="X-Human-Token")):
        service = service_getter()
        actor = require_human(x_human_token, "胶囊重试后台解析任务")
        manager = UrlIngestionManager(service)
        current = manager.job(job_id)
        if current["url"].startswith("document:"):
            from .services.documents import DocumentIngestionManager
            if not current.get("source_id"):
                raise DomainError("本地文档尚未落盘，不能重试")
            result = DocumentIngestionManager(service).retry(current["source_id"], payload.get("skill_id"),
                                                             str(payload.get("prefix_instruction", "")))
        else:
            result = manager.retry(job_id, payload.get("skill_id"), str(payload.get("prefix_instruction", "")))
        with service.db.transaction() as conn:
            audit(conn, "retry_capsule_background_job", "ingest_job", job_id, actor, {"status": result["status"]})
        return {key: result.get(key) for key in ("id", "source_id", "status", "stage", "progress")}

    @router.get("/capture-defaults")
    def capture_defaults():
        return _capture_defaults(service_getter())

    @router.patch("/capture-defaults")
    def update_capture_defaults(payload: dict = Body(...),
                                x_human_token: str = Header(default="", alias="X-Human-Token")):
        service = service_getter()
        actor = require_human(x_human_token, "修改胶囊默认面板与捕获约束")
        current = _capture_defaults(service)
        skill_id = (str(payload.get("skill_id") or "").strip() or None) if "skill_id" in payload else current["skill_id"]
        prefix = str(payload["prefix_instruction"]).strip() if "prefix_instruction" in payload else current["prefix_instruction"]
        panel = str(payload.get("default_panel") or current["default_panel"])
        if panel not in {"capture", "agents", "pulse", "hub"}:
            raise DomainError("默认胶囊面板仅支持 capture / agents / pulse / hub")
        if len(prefix) > 4000:
            raise DomainError("默认前缀约束最多 4000 字符")
        if skill_id:
            service._resolve_skill("qingcheng", skill_id, "")
        with service.db.transaction() as conn:
            conn.execute("""INSERT INTO capsule_capture_defaults(singleton,skill_id,prefix_instruction,default_panel,updated_at)
                VALUES(1,?,?,?,?) ON CONFLICT(singleton) DO UPDATE SET
                skill_id=excluded.skill_id,prefix_instruction=excluded.prefix_instruction,
                default_panel=excluded.default_panel,updated_at=excluded.updated_at""",
                               (skill_id, prefix, panel, datetime.now(timezone.utc).isoformat()))
            audit(conn, "update_capsule_capture_defaults", "capsule_capture_defaults", "singleton", actor,
                  {"default_panel": panel, "skill_id": skill_id})
        return _capture_defaults(service)

    @router.get("/recall")
    def recall(context: str = Query(default="", max_length=180)):
        return BrainSearch(service_getter().db).recall(context)

    @router.get("/links")
    def list_links():
        return _rows(service_getter())

    @router.post("/links", status_code=201)
    def create_link(payload: dict = Body(...), x_human_token: str = Header(default="", alias="X-Human-Token")):
        service = service_getter()
        actor = require_human(x_human_token, "创建胶囊快捷入口")
        data = _link(payload)
        link_id = str(uuid.uuid4())
        with service.db.transaction() as conn:
            conn.execute("""INSERT INTO capsule_links(id,kind,title,url,icon,sort_order,enabled)
                VALUES (?,?,?,?,?,?,?)""", (link_id, data["kind"], data["title"], data["url"], data["icon"], data["sort_order"], data["enabled"]))
            audit(conn, "create_capsule_link", "capsule_link", link_id, actor, {"kind": data["kind"]})
        return service.db.one("SELECT * FROM capsule_links WHERE id=?", (link_id,))

    @router.patch("/links/{link_id}")
    def update_link(link_id: str, payload: dict = Body(...),
                    x_human_token: str = Header(default="", alias="X-Human-Token")):
        service = service_getter()
        actor = require_human(x_human_token, "修改胶囊快捷入口")
        current = service.db.one("SELECT * FROM capsule_links WHERE id=?", (link_id,))
        if not current:
            raise DomainError("快捷入口不存在")
        data = _link(payload, current)
        with service.db.transaction() as conn:
            conn.execute("""UPDATE capsule_links SET kind=?,title=?,url=?,icon=?,sort_order=?,enabled=? WHERE id=?""",
                           (data["kind"], data["title"], data["url"], data["icon"], data["sort_order"], data["enabled"], link_id))
            audit(conn, "update_capsule_link", "capsule_link", link_id, actor, {"enabled": data["enabled"]})
        return service.db.one("SELECT * FROM capsule_links WHERE id=?", (link_id,))

    @router.delete("/links/{link_id}")
    def delete_link(link_id: str, x_human_token: str = Header(default="", alias="X-Human-Token")):
        service = service_getter()
        actor = require_human(x_human_token, "删除胶囊快捷入口")
        with service.db.transaction() as conn:
            deleted = conn.execute("DELETE FROM capsule_links WHERE id=?", (link_id,)).rowcount
            if deleted:
                audit(conn, "delete_capsule_link", "capsule_link", link_id, actor)
        if not deleted:
            raise DomainError("快捷入口不存在")
        return {"deleted": link_id}

    return router
