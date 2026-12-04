from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Body, Header

from .services import PersonalOS


def create_taxonomy_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["taxonomy"])
    token = Header(default="", alias="X-Human-Token")

    @router.get("/categories")
    def categories():
        return service_factory().list_categories()

    @router.post("/categories", status_code=201)
    def create_category(payload: dict = Body(...), x_human_token: str = token):
        return service_factory().save_category(payload, x_human_token)

    @router.patch("/categories/{category_id}")
    def update_category(category_id: str, payload: dict = Body(...), x_human_token: str = token):
        return service_factory().save_category({**payload, "id": category_id}, x_human_token)

    @router.post("/taxonomy/assign")
    def assign(payload: dict = Body(...), x_human_token: str = token):
        return service_factory().assign_category(
            str(payload.get("entity_type", "")), str(payload.get("entity_id", "")),
            payload.get("category_id") or None, x_human_token,
        )

    @router.post("/sources/{source_id}/category")
    def assign_source(source_id: str, payload: dict = Body(...), x_human_token: str = token):
        return service_factory().assign_category("source", source_id, payload.get("category_id") or None, x_human_token)

    return router
