from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from .human_gate import KillSwitchEngaged
from .services import PersonalOS
from .services.rsi_proposals import RsiProposalService, RsiProposalStale
from .services.rsi_stats import RsiPerformanceService


class RsiProposalRequest(BaseModel):
    skill_id: str = Field(min_length=1, max_length=128)


def create_rsi_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/rsi", tags=["rsi"])

    @router.get("/performance")
    def performance():
        return RsiPerformanceService(service_factory().db).performance()

    @router.get("/proposals")
    def proposals(skill_id: str | None = Query(default=None, max_length=128)):
        return {"proposals": RsiProposalService(service_factory().db).list_proposals(skill_id)}

    @router.post("/propose")
    def propose(payload: RsiProposalRequest):
        try:
            return RsiProposalService(service_factory().db).propose(payload.skill_id)
        except (RsiProposalStale, KillSwitchEngaged) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/proposals/{proposal_id}/approve")
    def approve(proposal_id: str, x_human_token: str = Header(default="", alias="X-Human-Token")):
        try:
            return RsiProposalService(service_factory().db).approve(proposal_id, x_human_token)
        except (RsiProposalStale, KillSwitchEngaged) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    return router
