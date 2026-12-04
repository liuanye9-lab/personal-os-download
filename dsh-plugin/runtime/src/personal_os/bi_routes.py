from __future__ import annotations

from typing import Callable

from fastapi import APIRouter

from .services import PersonalOS
from .services.practices import practice_metrics
from .services.governance import governance_snapshot


def create_bi_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/bi", tags=["decision-bi"])

    @router.get("/governance")
    def governance():
        return governance_snapshot(service_factory().db) | {"practice": practice_metrics(service_factory().db)}

    @router.get("/advisor")
    def advisor(question: str):
        return service_factory().decision_ammunition(question)

    return router
