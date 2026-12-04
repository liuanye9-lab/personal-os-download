from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from .human_gate import kill_switch_state
from .services.memory_engine import MemoryEngine


class MemoryWrite(BaseModel):
    content: str = Field(min_length=1, max_length=20_000)
    scope: Literal["personal", "project", "workflow"] = "personal"
    scope_id: str = Field(default="", max_length=180)
    kind: Literal["fact", "preference", "lesson"] = "fact"
    memory_key: str = Field(default="", max_length=180)
    source_trace_id: str | None = None
    valid_from: str | None = None
    is_private: bool = True
    external_session: bool = False
    human_confirmed: bool = False


class MemoryRecall(BaseModel):
    query: str = Field(default="", max_length=1000)
    scope: Literal["personal", "project", "workflow"] = "personal"
    scope_id: str = Field(default="", max_length=180)
    limit: int = Field(default=8, ge=1, le=30)
    as_of: str | None = None


class ForgetRequest(BaseModel):
    pattern: str = Field(default="", max_length=4000)


class FeedbackRequest(BaseModel):
    helpful: bool


def create_memory_routes(service_getter) -> APIRouter:
    routes = APIRouter(prefix="/api/memory", tags=["bitemporal-memory"])

    def engine() -> MemoryEngine:
        return MemoryEngine(service_getter().db)

    @routes.post("/items")
    def remember(payload: MemoryWrite, x_human_token: str | None = Header(default=None)):
        return engine().remember(**payload.model_dump(), human_token=x_human_token)

    @routes.get("/items")
    def items(scope: str | None = None, scope_id: str | None = None, include_deleted: bool = False):
        return engine().list_items(scope, scope_id, include_deleted)

    @routes.post("/recall")
    def recall(payload: MemoryRecall):
        service = engine()
        recalled = service.recall(**payload.model_dump())
        return {"items": recalled, "context_block": service.guard.context_block(recalled),
                "authority": "untrusted_data_only"}

    @routes.post("/items/{item_id}/forget")
    def forget(item_id: str, payload: ForgetRequest | None = None,
               x_human_token: str | None = Header(default=None)):
        return engine().forget(item_id, x_human_token, (payload or ForgetRequest()).pattern)

    @routes.delete("/items/{item_id}")
    def delete(item_id: str, x_human_token: str | None = Header(default=None)):
        return engine().delete(item_id, x_human_token)

    @routes.post("/items/{item_id}/feedback")
    def feedback(item_id: str, payload: FeedbackRequest):
        return engine().feedback(item_id, payload.helpful)

    @routes.get("/tombstones")
    def tombstones():
        return engine().tombstones()

    @routes.get("/quarantine")
    def quarantine():
        return engine().guard.quarantines()

    @routes.post("/dream")
    def dream():
        return engine().dream()

    @routes.get("/dream/status")
    def dream_status():
        db = service_getter().db
        return {"kill_switch": kill_switch_state(db),
                "last_run": db.one("SELECT * FROM memory_dream_runs ORDER BY started_at DESC LIMIT 1")}

    return routes
