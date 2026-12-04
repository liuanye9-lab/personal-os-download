from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, File, Form, Header, UploadFile
from pydantic import BaseModel, Field

from .services import PersonalOS
from .services.voice import VoiceService


class VoiceConfirmation(BaseModel):
    candidate_ids: list[str] = Field(min_length=1, max_length=12)


def create_voice_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/ingest/voice", tags=["voice-ingestion"])

    @router.post("", status_code=201)
    def ingest(file: UploadFile = File(...), channel: Literal["web", "capsule"] = Form("web"),
               skill_id: str | None = Form(default=None), prefix_instruction: str = Form(default="")):
        return VoiceService(service_factory()).ingest(file.file, file.filename or "", channel, skill_id, prefix_instruction)

    @router.get("")
    def list_pending():
        return VoiceService(service_factory()).list_pending()

    @router.get("/{draft_id}")
    def draft(draft_id: str):
        return VoiceService(service_factory()).get(draft_id)

    @router.post("/{draft_id}/confirm")
    def confirm(draft_id: str, payload: VoiceConfirmation, human_token: str = Header("", alias="X-Human-Token")):
        return VoiceService(service_factory()).confirm(draft_id, payload.candidate_ids, human_token)

    return router
