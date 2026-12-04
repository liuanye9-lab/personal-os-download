from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from threading import Event
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Header, Query
from pydantic import BaseModel, ConfigDict, Field

from .observability import log_event
from .services import PersonalOS
from .services.goal_linter import lint_goal
from .services.workflow_templates import WorkflowTemplates
from .services.workflows import WorkflowService


class DshModelRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dsh_provider: str
    dsh_model: str


class DirectModelRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str
    model: str


ModelRoute = DshModelRoute | DirectModelRoute


class StepTemplate(BaseModel):
    id: str | None = None
    title: str
    instruction: str
    employee_id: str
    skill_id: str | None = None
    model_route: ModelRoute | None = None
    human_gate: bool = False
    depends_on: list[str] | None = None
    on_rework_target: str | None = None
    max_auto_loops: int = Field(0, ge=0, le=5)
    tools: list[str] = Field(default_factory=list)
    tool_inputs: dict[str, str] = Field(default_factory=dict)


class TemplatePayload(BaseModel):
    name: str
    description: str = ""
    revision: int | None = Field(None, ge=1)
    steps: list[StepTemplate] = Field(min_length=1, max_length=20)


class StartPayload(BaseModel):
    template_id: str
    input: str = ""
    request_id: str | None = None
    goal_confirmed: bool = False


class ReviewPayload(BaseModel):
    action: Literal["approve", "rework"]
    attempt: int = Field(ge=1)
    reason: str = ""


class ReflowPayload(BaseModel):
    type: Literal["play", "pit"]


@asynccontextmanager
async def workflow_lifespan(service: PersonalOS):
    stop = Event()

    async def recover():
        try:
            await asyncio.to_thread(WorkflowService(service).resume_pending, stop)
        except Exception as exc:
            log_event("workflow_recovery_failed", error_type=type(exc).__name__)

    task = asyncio.create_task(recover(), name="personal-os-workflow-recovery")
    try:
        yield
    finally:
        stop.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def create_workflow_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/workflows", tags=["workflows"])
    token = Header("", alias="X-Human-Token")

    @router.get("/templates")
    def list_templates():
        return WorkflowTemplates(service_factory().db).list()

    @router.post("/templates", status_code=201)
    def save_template(payload: TemplatePayload, human_token: str = token):
        return WorkflowTemplates(service_factory().db).save(payload.model_dump(), human_token)

    @router.patch("/templates/{template_id}")
    def update_template(template_id: str, payload: TemplatePayload, human_token: str = token):
        return WorkflowTemplates(service_factory().db).save(payload.model_dump(), human_token, template_id)

    @router.get("/runs")
    def list_runs(limit: int = Query(25, ge=1, le=50), include_active: bool = False):
        return WorkflowService(service_factory()).list(limit, include_active=include_active)

    @router.get("/runs/{run_id}")
    def get_run(run_id: str):
        return WorkflowService(service_factory()).get(run_id)

    @router.post("/runs", status_code=202)
    def start(payload: StartPayload, background: BackgroundTasks, human_token: str = token):
        service = WorkflowService(service_factory())
        templates = WorkflowTemplates(service.db)
        selected = next((item for item in templates.list() if item["id"] == payload.template_id), None)
        context = "" if not selected else "\n".join([
            selected["name"], selected["description"],
            *(f"{step['title']}：{step['instruction']}" for step in selected["steps"]),
        ])
        report = lint_goal(payload.input, context)
        if report["requires_confirmation"] and not payload.goal_confirmed:
            return {"status": "goal_review_required", "goal_lint": report}
        needs_confirmation = report["requires_confirmation"]
        run = service.create(payload.template_id, payload.input, payload.request_id,
                             human_token if needs_confirmation else None,
                             report if needs_confirmation else None)
        run["goal_lint"] = report
        if run["status"] == "queued":
            background.add_task(service.advance, run["id"])
        return run

    @router.post("/runs/{run_id}/retry", status_code=202)
    def retry(run_id: str, background: BackgroundTasks):
        service = WorkflowService(service_factory())
        run = service.retry(run_id)
        if run["status"] == "queued":
            background.add_task(service.advance, run_id)
        return run

    @router.post("/runs/{run_id}/steps/{step_id}/reflow", status_code=201)
    def reflow(run_id: str, step_id: str, payload: ReflowPayload, human_token: str = token):
        return WorkflowService(service_factory()).reflow_step(run_id, step_id, payload.type, human_token)

    @router.post("/runs/{run_id}/steps/{step_id}/review")
    def review(run_id: str, step_id: str, payload: ReviewPayload, background: BackgroundTasks, human_token: str = token):
        service = WorkflowService(service_factory())
        run = service.review(run_id, step_id, payload.action, payload.attempt, payload.reason, human_token)
        if run["status"] == "queued":
            background.add_task(service.advance, run_id)
        return run

    return router
