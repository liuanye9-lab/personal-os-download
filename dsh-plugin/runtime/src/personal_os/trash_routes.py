from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Header

from .services import PersonalOS


def create_trash_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/trash", tags=["trash"])
    token = Header(default="", alias="X-Human-Token")

    @router.get("")
    def trash(entity_type: str = ""):
        return service_factory().list_trash(entity_type)

    @router.post("/{entity_type}/{entity_id}/restore")
    def restore(entity_type: str, entity_id: str, x_human_token: str = token):
        return service_factory().restore_trash(entity_type, entity_id, x_human_token)

    @router.delete("/{entity_type}/{entity_id}")
    def purge(entity_type: str, entity_id: str, x_human_token: str = token):
        return service_factory().purge_trash(entity_type, entity_id, x_human_token)

    @router.delete("")
    def empty(x_human_token: str = token):
        return service_factory().empty_trash(x_human_token)

    return router
