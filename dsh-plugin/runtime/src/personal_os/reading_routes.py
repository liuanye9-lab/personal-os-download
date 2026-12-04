from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Body, File, Header, UploadFile

from .services.annotations import AnnotationService
from .services.feynman import FeynmanService
from .services.practices import PracticeService, practice_metrics
from .services.reading import ReadingService


def create_reading_routes(service_factory: Callable) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["deep-reading"])
    token = Header(default="", alias="X-Human-Token")

    @router.get("/reading/{owner_type}/{owner_id}/translations")
    def translations(owner_type: str, owner_id: str, target_language: str = "zh-CN"):
        return ReadingService(service_factory()).translations(owner_type, owner_id, target_language)

    @router.post("/reading/{owner_type}/{owner_id}/translations")
    def translate(owner_type: str, owner_id: str, payload: dict = Body(default={})):
        return ReadingService(service_factory()).translate(
            owner_type, owner_id, str(payload.get("target_language", "zh-CN")),
        )

    @router.post("/reading/sources/{source_id}/ask")
    def ask(source_id: str, payload: dict = Body(...)):
        return ReadingService(service_factory()).ask(source_id, str(payload.get("question", "")))

    @router.get("/reading/sources/{source_id}/feynman/latest")
    def latest_feynman(source_id: str):
        return FeynmanService(service_factory()).latest(source_id)

    @router.post("/reading/sources/{source_id}/feynman")
    def feynman(source_id: str, payload: dict = Body(...), x_human_token: str = token):
        return FeynmanService(service_factory()).submit(
            source_id, str(payload.get("transcript", "")), "text", x_human_token,
        )

    @router.post("/reading/sources/{source_id}/feynman/voice")
    def feynman_voice(source_id: str, file: UploadFile = File(...), x_human_token: str = token):
        service = FeynmanService(service_factory())
        transcript = service.transcribe(file.file, file.filename or "")
        return service.submit(source_id, transcript, "voice", x_human_token)

    @router.get("/reading/sources/{source_id}/annotations")
    def annotations(source_id: str):
        return AnnotationService(service_factory().db).list(source_id)

    @router.post("/reading/sources/{source_id}/annotations", status_code=201)
    def annotate(source_id: str, payload: dict = Body(...), x_human_token: str = token):
        return AnnotationService(service_factory().db).create(
            source_id, str(payload.get("selected_text", "")), str(payload.get("note", "")),
            payload.get("segment_id"), x_human_token,
        )

    @router.delete("/reading/annotations/{annotation_id}")
    def delete_annotation(annotation_id: str, x_human_token: str = token):
        return AnnotationService(service_factory().db).delete(annotation_id, x_human_token)

    @router.get("/practices")
    def practices(status: str = ""):
        return {"items": PracticeService(service_factory().db).list(status), "metrics": practice_metrics(service_factory().db)}

    @router.post("/practices", status_code=201)
    def create_practice(payload: dict = Body(...), x_human_token: str = token):
        return PracticeService(service_factory().db).create(
            str(payload.get("node_id", "")), str(payload.get("experiment", "")), x_human_token,
        )

    @router.post("/practices/{practice_id}/feedback")
    def practice_feedback(practice_id: str, payload: dict = Body(...), x_human_token: str = token):
        return PracticeService(service_factory().db).feedback(
            practice_id, str(payload.get("outcome", "")), str(payload.get("feedback", "")), x_human_token,
        )

    return router
