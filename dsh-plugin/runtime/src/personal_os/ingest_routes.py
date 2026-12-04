from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Body

from .services import PersonalOS
from .services.ingest import UrlIngestionManager


def create_ingest_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/ingest", tags=["url-ingestion"])

    @router.post("/url", status_code=202)
    def ingest(payload: dict = Body(...)):
        return UrlIngestionManager(service_factory()).submit(
            str(payload.get("url", "")), payload.get("skill_id"),
            str(payload.get("prefix_instruction", "")),
        )

    @router.get("/jobs/{job_id}")
    def job(job_id: str):
        return UrlIngestionManager(service_factory()).job(job_id)

    @router.post("/jobs/{job_id}/retry")
    def retry(job_id: str, payload: dict = Body(default={})):
        return UrlIngestionManager(service_factory()).retry(
            job_id, payload.get("skill_id"), str(payload.get("prefix_instruction", "")),
        )

    return router
