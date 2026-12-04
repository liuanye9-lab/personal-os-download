from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Header
from pydantic import BaseModel

from .services.dataset_vault import DatasetVault
from .services.ratchet import RatchetOptimizer


class ExportRequest(BaseModel):
    format: Literal["sft", "dpo"] = "dpo"


def create_dataset_routes(service_getter) -> APIRouter:
    router = APIRouter(prefix="/api/dataset", tags=["human-dataset-vault"])

    def vault() -> DatasetVault:
        return DatasetVault(service_getter().db)

    @router.get("/summary")
    def summary():
        return vault().summary()

    @router.post("/archive")
    def archive():
        return vault().archive()

    @router.post("/export")
    def export(payload: ExportRequest, x_human_token: str | None = Header(default=None)):
        return vault().export_jsonl(payload.format, x_human_token)

    @router.post("/ratchet")
    def ratchet():
        return RatchetOptimizer().optimize()

    return router
