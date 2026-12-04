from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, BackgroundTasks, Header, Query
from pydantic import BaseModel, Field

from .human_gate import KillSwitchEngaged
from .services import DomainError, PersonalOS
from .services.gepa_evolver import GepaEvolver


class GepaRunRequest(BaseModel):
    skill_id: str = Field(min_length=1, max_length=128)
    candidate_count: int = Field(default=2, ge=2, le=4)


def create_gepa_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/rsi/gepa", tags=["gepa-evolution"])

    @router.get("/runs/{run_id}")
    def run(run_id: str):
        return GepaEvolver(service_factory().db).get_run(run_id)

    @router.get("/candidates")
    def candidates(skill_id: str | None = Query(default=None, max_length=128)):
        return {"candidates": GepaEvolver(service_factory().db).list_candidates(skill_id=skill_id)}

    @router.post("/run", status_code=202)
    def start(payload: GepaRunRequest, background: BackgroundTasks):
        service = GepaEvolver(service_factory().db)
        try:
            run = service.prepare(payload.skill_id, payload.candidate_count)
        except KillSwitchEngaged:
            raise
        if run["status"] == "queued":
            background.add_task(service.execute, run["id"])
        return run

    @router.post("/candidates/{candidate_id}/approve")
    def approve(candidate_id: str, x_human_token: str = Header(default="", alias="X-Human-Token")):
        return GepaEvolver(service_factory().db).approve(candidate_id, x_human_token)

    @router.post("/candidates/{candidate_id}/rollback")
    def rollback(candidate_id: str, x_human_token: str = Header(default="", alias="X-Human-Token")):
        return GepaEvolver(service_factory().db).rollback(candidate_id, x_human_token)

    return router
