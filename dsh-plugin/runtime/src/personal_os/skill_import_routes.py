"""Read-only Skill import endpoints; persistence stays on the human-gated /api/skills route."""
from __future__ import annotations

from fastapi import APIRouter, Body

from .services.skill_imports import import_folder, import_github, import_markdown


def create_skill_import_routes() -> APIRouter:
    router = APIRouter(prefix="/api/skills/import", tags=["skills"])

    @router.post("/markdown")
    def markdown(payload: dict = Body(...)):
        return {"candidates": import_markdown(payload.get("content", ""), payload.get("name", "导入的 Skill"))}

    @router.post("/folder")
    def folder(payload: dict = Body(...)):
        return {"candidates": import_folder(payload.get("path", ""))}

    @router.post("/github")
    def github(payload: dict = Body(...)):
        return {"candidates": import_github(payload.get("url", ""))}

    return router
