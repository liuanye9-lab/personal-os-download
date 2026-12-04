from __future__ import annotations

from typing import Callable, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .services import PersonalOS
from .services.conflicts import MAX_STATEMENT, CognitiveConflictService, ConflictReviewStale


class ConflictCheckRequest(BaseModel):
    statement: str = Field(max_length=MAX_STATEMENT)
    exclude_id: str | None = Field(default=None, max_length=128)


class ConflictReviewRequest(BaseModel):
    action: Literal["keep", "revise", "reject"]
    axiom_id: str = Field(min_length=1, max_length=128)
    previous_statement: str = Field(min_length=1, max_length=MAX_STATEMENT)
    statement: str = Field(min_length=1, max_length=MAX_STATEMENT)
    review_token: str = Field(min_length=1, max_length=160)
    revision_statement: str | None = Field(default=None, max_length=MAX_STATEMENT)
    reason: str = Field(default="", max_length=600)


def create_conflict_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/nodes", tags=["cognitive-conflicts"])

    @router.post("/check-conflicts")
    def check(payload: ConflictCheckRequest):
        return CognitiveConflictService(service_factory().db).evaluate(
            payload.statement, exclude_id=payload.exclude_id, include_review_tokens=True,
        )

    @router.post("/resolve-conflict")
    def resolve(payload: ConflictReviewRequest, x_human_token: str = Header(default="", alias="X-Human-Token")):
        try:
            return CognitiveConflictService(service_factory().db).resolve(**payload.model_dump(), human_token=x_human_token)
        except ConflictReviewStale as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    return router
