from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter
from pydantic import BaseModel

from .services import PersonalOS
from .services.premortem import PremortemService


class PremortemRequest(BaseModel):
    question: str


def create_premortem_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/decisions", tags=["premortem"])

    @router.post("/premortem")
    def premortem(payload: PremortemRequest):
        return PremortemService(service_factory()).evaluate(payload.question)

    return router
