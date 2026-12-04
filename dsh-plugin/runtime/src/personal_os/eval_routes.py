from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from .services.eval_vault import EvalVault


class CaseRequest(BaseModel):
    dataset: Literal["train_evolve", "dev_select"]
    case: dict
    source_signal_id: str | None = None


class SealRequest(BaseModel):
    cases: list[dict] = Field(min_length=1, max_length=200)


class IngestRequest(BaseModel):
    dataset: Literal["train_evolve", "dev_select"] = "train_evolve"


def create_eval_routes(service_getter) -> APIRouter:
    router = APIRouter(prefix="/api/eval", tags=["golden-evaluation"])

    def vault() -> EvalVault:
        return EvalVault(service_getter().db)

    @router.get("/datasets/summary")
    def summary():
        return vault().dataset_summary()

    @router.post("/cases")
    def add_case(payload: CaseRequest):
        return vault().add_case(payload.dataset, payload.case, payload.source_signal_id)

    @router.post("/signals/{signal_id}")
    def ingest_signal(signal_id: str, payload: IngestRequest | None = None):
        return vault().ingest_edit_diff(signal_id, (payload or IngestRequest()).dataset)

    @router.post("/holdout/seal")
    def seal_holdout(payload: SealRequest, x_human_token: str | None = Header(default=None)):
        return vault().seal_private(payload.cases, x_human_token)

    @router.get("/contracts/{skill_id}")
    def contracts(skill_id: str):
        return vault().contracts(skill_id)

    @router.post("/contracts/{skill_id}/run")
    def run_contracts(skill_id: str):
        service = vault()
        return service.run_skill_contracts(skill_id, service.provider_runner(skill_id))

    @router.post("/noise/{skill_id}")
    def noise(skill_id: str):
        service = vault()
        return service.calibrate_noise(service.provider_runner(skill_id), "dev_select", skill_id)

    @router.get("/runs")
    def runs():
        return vault().runs()

    return router
