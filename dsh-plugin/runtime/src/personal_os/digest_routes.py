from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Body, Header
from pydantic import BaseModel

from .services import PersonalOS
from .services.digest import CognitiveDigestService


class DigestPush(BaseModel):
    report_id: str | None = None
    target_key: str | None = None


def create_digest_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/digest/weekly", tags=["weekly-digest"])

    @router.get("")
    def get():
        return CognitiveDigestService(service_factory()).get()

    @router.post("/generate")
    def generate():
        return CognitiveDigestService(service_factory()).generate()

    @router.post("/push")
    def push(payload: DigestPush = Body(default=DigestPush()), human_token: str = Header("", alias="X-Human-Token")):
        return CognitiveDigestService(service_factory()).push(human_token, payload.report_id, payload.target_key)

    return router
