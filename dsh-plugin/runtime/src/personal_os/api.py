from __future__ import annotations

import hmac
import os
import time
from contextlib import asynccontextmanager
import uvicorn
from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import PROJECT_ROOT, load_config
from .asset_routes import create_asset_routes
from .crud_routes import create_crud_routes
from .digest_routes import create_digest_routes
from .dataset_routes import create_dataset_routes
from .document_routes import create_document_routes
from .ai_routes import create_ai_routes
from .ai_pulse import create_ai_pulse_routes
from .capsule_routes import build_capsule_summary, create_capsule_routes
from .bi_routes import create_bi_routes
from .conflict_routes import create_conflict_routes
from .event_routes import register_change_events
from .feishu import FeishuBridge
from .feishu_routes import create_feishu_routes
from .feishu_runtime import FeishuRuntime
from .feishu_worker import feishu_lifespan
from .feed_routes import create_feed_routes, feeds_lifespan
from .ingest_routes import create_ingest_routes
from .knowledge_routes import create_knowledge_routes
from .lay_bridge import LayBridgeError
from .lay_routes import create_lay_routes
from .local_handshake import LocalHandshakeMiddleware, create_local_handshake_routes
from .maintenance import maintenance_lifespan
from .memory_routes import create_memory_routes
from .eval_routes import create_eval_routes
from .gepa_routes import create_gepa_routes
from .premortem_routes import create_premortem_routes
from .reading_routes import create_reading_routes
from .skill_import_routes import create_skill_import_routes
from .human_gate import HumanGateError, KillSwitchEngaged, audit, kill_switch_state, require_human, set_kill_switch
from .providers import ProviderError, ProviderRouter
from .rsi import RsiRunner
from .rsi_routes import create_rsi_routes
from .services import DomainError, PersonalOS
from .services.ingest import UrlIngestionManager
from .services.lay_export import LayExportService
from .taxonomy_routes import create_taxonomy_routes
from .trash_routes import create_trash_routes
from .settings_routes import create_settings_routes
from .telemetry_routes import create_telemetry_routes
from .strategy_routes import create_strategy_routes
from .voice_routes import create_voice_routes
from .workflow_routes import create_workflow_routes, workflow_lifespan

@asynccontextmanager
async def lifespan(application: FastAPI):
    UrlIngestionManager(os_service).recover_interrupted()
    async with feishu_lifespan(application), workflow_lifespan(os_service), maintenance_lifespan(os_service.db), feeds_lifespan(os_service):
        yield


app = FastAPI(title="Personal OS", version="0.2.0", docs_url="/api/docs", redoc_url=None, lifespan=lifespan)
app.state.feishu_runtime = FeishuRuntime()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["dsh-app://app", "http://127.0.0.1:8765", "http://localhost:8765"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Human-Token", "X-Node-Token", "X-Local-Session"],
)
os_service = PersonalOS()
app.add_middleware(LocalHandshakeMiddleware, service_getter=lambda: os_service)
bridge = FeishuBridge(os_service.db)
register_change_events(app)
app.include_router(create_ai_routes(lambda: os_service))
app.include_router(create_ai_pulse_routes(lambda: os_service))
app.include_router(create_feed_routes(lambda: os_service))
app.include_router(create_reading_routes(lambda: os_service))
app.include_router(create_skill_import_routes())
app.include_router(create_asset_routes(lambda: os_service))
app.include_router(create_capsule_routes(lambda: os_service))
app.include_router(create_feishu_routes(lambda: os_service, lambda: bridge))
app.include_router(create_ingest_routes(lambda: os_service))
app.include_router(create_local_handshake_routes(lambda: os_service))
app.include_router(create_document_routes(lambda: os_service))
app.include_router(create_digest_routes(lambda: os_service))
app.include_router(create_voice_routes(lambda: os_service))
app.include_router(create_knowledge_routes(lambda: os_service))
app.include_router(create_bi_routes(lambda: os_service))
app.include_router(create_conflict_routes(lambda: os_service))
app.include_router(create_premortem_routes(lambda: os_service))
app.include_router(create_workflow_routes(lambda: os_service))
app.include_router(create_rsi_routes(lambda: os_service))
app.include_router(create_crud_routes(lambda: os_service))
app.include_router(create_taxonomy_routes(lambda: os_service))
app.include_router(create_trash_routes(lambda: os_service))
app.include_router(create_settings_routes())
app.include_router(create_strategy_routes(lambda: os_service))
app.include_router(create_telemetry_routes(lambda: os_service))
app.include_router(create_memory_routes(lambda: os_service))
app.include_router(create_eval_routes(lambda: os_service))
app.include_router(create_gepa_routes(lambda: os_service))
app.include_router(create_dataset_routes(lambda: os_service))
app.include_router(create_lay_routes(LayExportService(os_service.db)))
_ai_status_cache: dict | None = None
_ai_status_checked_at = 0.0

HumanToken = str  # X-Human-Token: the local human token from `pos human-token`; required for every Human-Only action.


@app.exception_handler(DomainError)
def domain_error(_, exc: DomainError):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


@app.exception_handler(HumanGateError)
def human_gate_error(_, exc: HumanGateError):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=403, content={"detail": str(exc), "code": "human_gate"})


@app.exception_handler(LayBridgeError)
def lay_bridge_error(_, exc: LayBridgeError):
    from fastapi.responses import JSONResponse
    uncertain = exc.code in {"result_unknown", "stale_hash", "timeout"}
    return JSONResponse(status_code=409 if uncertain else 400, content={
        "detail": str(exc), "code": exc.code, "state": "needs_reconcile" if uncertain else None,
    })


@app.exception_handler(KillSwitchEngaged)
def kill_switch_error(_, exc: KillSwitchEngaged):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=409, content={"detail": str(exc), "code": "kill_switch"})


@app.exception_handler(ProviderError)
def provider_error(_, exc: ProviderError):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=503, content={"detail": str(exc), "code": "provider_unavailable"})


@app.get("/api/health")
def health():
    return os_service.status()


@app.get("/api/ai/status")
def ai_status(refresh: bool = False):
    """Run a real model probe; cache briefly so the 30-second workbench refresh does not spam the model."""
    global _ai_status_cache, _ai_status_checked_at
    now = time.time()
    if not refresh and _ai_status_cache is not None and now - _ai_status_checked_at < 120:
        return {**_ai_status_cache, "cached": True}
    try:
        result = ProviderRouter(os_service.db).generate("qingcheng", "这是 Personal OS 的真实模型状态探测。只回复 POS_AI_OK，不要调用任何工具。")
        status = {
            "state": "degraded" if result.get("fallback") else "ok",
            "provider": result["provider"],
            "route": result.get("route"),
            "model": result["model"],
            "latency_ms": result.get("latency_ms"),
            "fallback": result.get("fallback", False),
            "reply": result["text"][:120],
        }
    except Exception as exc:
        try:
            binding = ProviderRouter(os_service.db).binding("qingcheng")
        except Exception:
            binding = {"provider": "unknown", "model": "unknown"}
        status = {"state": "unavailable", "provider": binding["provider"], "model": binding["model"], "error": str(exc)[:1600], "fallback": False}
    _ai_status_cache = status
    _ai_status_checked_at = now
    return {**status, "cached": False}


@app.get("/api/exceptions")
def exceptions():
    return os_service.exceptions()


@app.get("/api/capsule/summary")
def capsule_summary():
    """Small read-only capsule projection with links and metadata-only captures."""
    return build_capsule_summary(os_service, bridge)


@app.get("/api/outbox")
def outbox():
    return os_service.list_outbox()


@app.get("/api/wiki/documents")
def wiki_documents():
    return os_service.db.fetch("SELECT id,entity_type,entity_id,node_token,title,remote_url,remote_revision,remote_updated_at,sync_state,last_synced_at FROM wiki_documents ORDER BY last_synced_at DESC")


@app.get("/api/kill-switch")
def get_kill_switch():
    return kill_switch_state(os_service.db)


@app.post("/api/kill-switch")
def post_kill_switch(payload: dict = Body(...), x_human_token: HumanToken = Header(default="", alias="X-Human-Token")):
    """Global emergency stop: suspends every provider call, task lease, RSI run and sentinel registration until released by the human."""
    return set_kill_switch(os_service.db, bool(payload.get("engaged", True)), x_human_token, str(payload.get("reason", "")))


@app.post("/api/sentinel/events")
def sentinel_event(
    payload: dict = Body(...),
    x_node_token: str = Header(default="", alias="X-Node-Token"),
    token: str = "",
):
    expected = os.environ.get("POS_NODE_TOKEN") or load_config().get("node_token", "")
    # Prefer the header so new clients never place credentials in access logs.
    # The query fallback is retained only for already-deployed sentinel watches.
    supplied = x_node_token or token
    if not expected or not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="invalid sentinel token")
    return os_service.sentinel.handle_fire(payload)


@app.get("/api/sentinel/watches")
def sentinel_watches():
    return os_service.db.fetch("SELECT id,decision_id,session_id,due_at,target,state,last_error,updated_at FROM sentinel_watches ORDER BY created_at DESC")


@app.post("/api/archive/cold")
def archive_cold():
    return {"archived": os_service.archive_cold(14)}


@app.get("/api/employees")
def employees():
    return os_service.list_employees()


@app.post("/api/employees/{employee_id}/context")
def add_context(employee_id: str, payload: dict = Body(...)):
    return os_service.add_context(employee_id, payload.get("content", ""), payload.get("kind", "useful"), payload.get("token_count"), payload.get("node_id") or None)


@app.post("/api/employees/{employee_id}/compress")
def compress(employee_id: str):
    return os_service.compress_employee(employee_id)


@app.patch("/api/employees/{employee_id}/budget")
def budget(employee_id: str, payload: dict = Body(...)):
    return os_service.update_budget(employee_id, float(payload.get("monthly_budget_usd", 0)), bool(payload.get("auto_downgrade", True)))


@app.post("/api/employees/{employee_id}/generate")
def generate(employee_id: str, payload: dict = Body(...)):
    try:
        return ProviderRouter(os_service.db).generate(employee_id, payload.get("prompt", ""))
    except Exception as exc:
        raise HTTPException(503, str(exc)) from exc


@app.get("/api/tasks")
def tasks():
    return os_service.list_tasks()


@app.post("/api/tasks", status_code=201)
def enqueue_task(payload: dict = Body(...)):
    return os_service.enqueue_task(payload["assigned_emp"], payload["idempotency_key"], payload.get("diff_snapshot", ""), payload.get("execution_plane", "local"))


@app.post("/api/bridge/claim")
def claim(x_node_token: str = Header(default=""), assigned_emp: str | None = None):
    expected = os.environ.get("POS_NODE_TOKEN") or load_config().get("node_token", "")
    if not expected or not hmac.compare_digest(x_node_token, expected):
        raise HTTPException(401, "X-Node-Token 验签失败")
    try:
        task = os_service.claim_task(assigned_emp)
    except RuntimeError as exc:  # kill_switch engaged: the scheduler plane reports suspension instead of crashing
        return {"task": None, "lease_sec": 0, "suspended": str(exc)}
    return {"task": task, "lease_sec": 300 if task else 0}


@app.post("/api/tasks/{task_id}/review")
def review_task(task_id: str, payload: dict = Body(...), x_human_token: HumanToken = Header(default="", alias="X-Human-Token")):
    task = os_service.db.one("SELECT * FROM agent_tasks WHERE id=?", (task_id,))
    if not task:
        raise DomainError("任务不存在")
    passed = bool(payload.get("passed", False))
    # A reviewer (AI 铁面) may only add a strike; releasing a task or lifting the circuit is Human-Only.
    if passed:
        require_human(x_human_token, "任务验收通过 / 解除熔断")
    strikes = 0 if passed else task["review_strikes"] + 1
    status = "passed" if passed else ("blocked_circuit" if strikes >= 2 else "in_review")
    with os_service.db.transaction() as conn:
        conn.execute("UPDATE agent_tasks SET status=?,review_strikes=? WHERE id=?", (status, strikes, task_id))
        if strikes >= 2:
            os_service.db.outbox(conn, "circuit_card", task_id, "push", {"type": "circuit", "entity_id": task_id})
    return os_service.db.one("SELECT * FROM agent_tasks WHERE id=?", (task_id,))


@app.get("/api/skills")
def skills():
    return os_service.list_skills()


@app.post("/api/skills", status_code=201)
def register_skill(payload: dict = Body(...), x_human_token: HumanToken = Header(default="", alias="X-Human-Token")):
    return os_service.register_skill(payload, x_human_token)


@app.delete("/api/skills/{skill_id}")
def delete_skill(skill_id: str, x_human_token: HumanToken = Header(default="", alias="X-Human-Token")):
    return os_service.delete_skill(skill_id, x_human_token)


@app.post("/api/skills/{skill_id}/enabled")
def set_skill_enabled(skill_id: str, payload: dict = Body(...), x_human_token: HumanToken = Header(default="", alias="X-Human-Token")):
    return os_service.set_skill_enabled(skill_id, bool(payload.get("enabled", True)), x_human_token)


@app.get("/api/rsi/experiments")
def rsi_experiments():
    return os_service.list_rsi_experiments()


@app.post("/api/rsi/{skill_id}/run")
def rsi_run(skill_id: str):
    return RsiRunner(os_service.db).run(skill_id)


@app.post("/api/rsi/{experiment_id}/promote")
def rsi_promote(experiment_id: str, payload: dict = Body(...), x_human_token: HumanToken = Header(default="", alias="X-Human-Token")):
    return RsiRunner(os_service.db).promote(experiment_id, x_human_token)


@app.post("/api/sync-feishu")
def sync_feishu(x_human_token: HumanToken = Header(default="", alias="X-Human-Token")):
    actor = require_human(x_human_token, "同步飞书 Outbox")
    result = bridge.sync()
    with os_service.db.transaction() as conn:
        audit(conn, "sync_feishu_outbox", "sync_outbox", "all", actor, {"state": result.get("state", "unknown")})
    return result


_dist = PROJECT_ROOT / "web" / "dist"
if _dist.exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path == "api" or path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")
    if not _dist.exists():
        return {"message": "Personal OS API 已运行；执行 cd web && npm install && npm run build 构建工作台", "docs": "/api/docs"}
    requested = (_dist / path).resolve()
    if path and requested.is_file() and _dist.resolve() in requested.parents:
        return FileResponse(requested)
    return FileResponse(_dist / "index.html")


def run():
    uvicorn.run("personal_os.api:app", host="127.0.0.1", port=int(os.environ.get("POS_PORT", "8765")), reload=False, access_log=False)
