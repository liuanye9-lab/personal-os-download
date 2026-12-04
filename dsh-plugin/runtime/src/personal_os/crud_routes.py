from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Body, Header

from .services import PersonalOS


def create_crud_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["safe-crud"])
    token = Header(default="", alias="X-Human-Token")

    @router.delete("/sources/{source_id}")
    def delete_source(source_id: str, x_human_token: str = token):
        return service_factory().delete_source(source_id, x_human_token)

    @router.get("/guoxue/reflections")
    def list_guoxue_reflections():
        return service_factory().db.fetch("""SELECT g.*,n.kind AS node_kind,n.label AS node_label
            FROM guoxue_reflections g LEFT JOIN cognitive_nodes n ON n.id=g.node_id
            WHERE g.deleted_at IS NULL ORDER BY g.created_at DESC""")

    @router.delete("/guoxue/reflections/{reflection_id}")
    def delete_guoxue_reflection(reflection_id: str, x_human_token: str = token):
        return service_factory().delete_guoxue_reflection(reflection_id, x_human_token)

    @router.post("/thoughts")
    def park_thought(payload: dict = Body(...)):
        return service_factory().park_thought(payload.get("content", ""))

    @router.post("/thoughts/handoff")
    def handoff_thoughts():
        return service_factory().handoff_thoughts()

    @router.delete("/thoughts/{thought_id}")
    def delete_thought(thought_id: str, x_human_token: str = token):
        return service_factory().delete_thought(thought_id, x_human_token)

    @router.delete("/drill/{session_id}/nodes/{node_id}")
    def delete_drill_node(session_id: str, node_id: str, x_human_token: str = token):
        return service_factory().delete_drill_node(session_id, node_id, x_human_token)

    @router.post("/decisions/{decision_id}/archive")
    def archive_decision(decision_id: str, payload: dict = Body(default={}), x_human_token: str = token):
        return service_factory().archive_decision(decision_id, str(payload.get("reason", "")), x_human_token)

    return router
