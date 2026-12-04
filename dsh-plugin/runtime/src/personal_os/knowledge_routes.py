from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, BackgroundTasks, Body, Header, HTTPException

from .services import PersonalOS


def create_knowledge_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    """Capture, evidence, drilling, cognitive graph and decision routes."""
    router = APIRouter(prefix="/api", tags=["knowledge"])
    token = Header(default="", alias="X-Human-Token")

    @router.post("/capture/feishu", status_code=202)
    def capture_feishu(background: BackgroundTasks, payload: dict = Body(...)):
        service = service_factory()
        dispatch = service.default_dispatch()
        result = service.capture_source(
            payload.get("title", "飞书快速捕获"), payload.get("domain", "未分类"), "feishu", payload.get("content", ""),
            defer_segmentation=True, skill_id=payload.get("skill_id") or dispatch["skill_id"],
            prefix_instruction=str(payload.get("prefix_instruction", dispatch["prefix_instruction"])),
        )
        background.add_task(service.process_capture, result["id"])
        background.add_task(service.archive_cold, 14)
        result["receipt"] = "原文已保存，等待后台清澄处理"
        return result

    @router.post("/capture")
    def capture(payload: dict = Body(...)):
        return service_factory().capture_source(
            payload.get("title", ""), payload.get("domain", "未分类"),
            payload.get("channel", "local"), payload.get("content", ""),
            defer_segmentation=bool(payload.get("defer_segmentation", False)),
            skill_id=payload.get("skill_id"), prefix_instruction=str(payload.get("prefix_instruction", "")),
        )

    @router.get("/sources")
    def sources(limit: int | None = None, offset: int = 0):
        service = service_factory()
        if limit is None:
            return service.list_sources()
        page_size = max(1, min(100, limit))
        items = service.list_sources(limit=page_size, offset=max(0, offset))
        total = service.db.one("SELECT COUNT(*) AS total FROM sources WHERE deleted_at IS NULL")["total"]
        return {"items": items, "total": total, "limit": page_size, "offset": max(0, offset)}

    @router.patch("/sources/{source_id}")
    def update_source(source_id: str, payload: dict = Body(...)):
        return service_factory().update_source(source_id, payload.get("title", ""), payload.get("domain", ""), payload.get("content", ""))

    @router.post("/sources/{source_id}/process")
    def process_source(source_id: str, payload: dict = Body(default={})):
        return service_factory().process_capture(
            source_id, payload.get("skill_id"), str(payload.get("prefix_instruction", "")),
            bool(payload.get("force", False)),
        )

    @router.get("/sources/{source_id}/segments/{segment_id}")
    def get_source_segment(source_id: str, segment_id: str):
        segment = service_factory().get_source_segment(source_id, segment_id)
        if segment is None:
            raise HTTPException(status_code=404, detail="素材切片不存在")
        return segment

    @router.get("/sources/{source_id}/drills/latest")
    def latest_drill(source_id: str):
        return service_factory().latest_drill_for_source(source_id)

    @router.post("/sources/{source_id}/segments/mark")
    def mark_source_text(source_id: str, payload: dict = Body(...), x_human_token: str = token):
        return service_factory().mark_text_selection(source_id, payload.get("selected_text", ""), payload.get("keyword", ""),
                                                     x_human_token, payload.get("anchor_segment_id"))

    @router.post("/segments/{segment_id}/mark")
    def mark(segment_id: str, payload: dict = Body(...), x_human_token: str = token):
        return service_factory().mark_segment(segment_id, payload.get("keyword", ""), x_human_token)

    @router.delete("/segments/{segment_id}/mark")
    def unmark(segment_id: str, x_human_token: str = token):
        return service_factory().unmark_segment(segment_id, x_human_token)

    @router.post("/drill/peel")
    def drill(payload: dict = Body(...)):
        return service_factory().drill_down(
            payload.get("segment_id", ""), payload.get("answer", ""), payload.get("branch_id"),
            payload.get("use_model", True), payload.get("skill_id"),
            str(payload.get("prefix_instruction", "")),
        )

    @router.post("/drill/challenge")
    def challenge_axiom(payload: dict = Body(...)):
        return service_factory().challenge_axiom(payload.get("segment_id", ""), payload.get("draft", ""))

    @router.get("/guoxue/daily")
    def daily_guoxue():
        return service_factory().list_daily_guoxue()

    @router.post("/guoxue/daily", status_code=201)
    def ensure_daily_guoxue(payload: dict = Body(default={})):
        return service_factory().ensure_daily_guoxue(
            str(payload.get("day", "")), payload.get("skill_id"), str(payload.get("prefix_instruction", "")),
        )

    @router.post("/ai/guoxue/recommend")
    def recommend_guoxue(payload: dict = Body(...)):
        return service_factory().recommend_guoxue(payload.get("node_id", ""), payload.get("other_node_id", ""))

    @router.post("/drill/branches/{branch_id}")
    def edit_drill_branch(branch_id: str, payload: dict = Body(...), x_human_token: str = token):
        return service_factory().update_drill_branch(branch_id, payload.get("action", ""), payload.get("text", ""), x_human_token)

    @router.get("/nodes")
    def nodes(include_revoked: bool = False):
        return service_factory().list_nodes(include_revoked)

    @router.post("/nodes", status_code=201)
    def create_node(payload: dict = Body(...), x_human_token: str = token):
        return service_factory().create_cognitive_node(payload, x_human_token)

    @router.delete("/nodes/{node_id}")
    def delete_node(node_id: str, x_human_token: str = token):
        return service_factory().delete_cognitive_node(node_id, x_human_token)

    @router.post("/nodes/{node_id}/revoke")
    def revoke_node(node_id: str, payload: dict = Body(...), x_human_token: str = token):
        return service_factory().revoke_cognitive_node(node_id, x_human_token)

    @router.get("/graph")
    def graph():
        service = service_factory()
        return {"nodes": service.list_nodes(), "edges": service.db.fetch("""SELECT e.* FROM cognitive_edges e
            JOIN cognitive_nodes a ON a.id=e.from_node_id JOIN cognitive_nodes b ON b.id=e.to_node_id
            WHERE a.deleted_at IS NULL AND b.deleted_at IS NULL""")}

    @router.get("/decisions")
    def decisions(limit: int | None = None, offset: int = 0):
        service = service_factory()
        if limit is None:
            return service.list_decisions()
        page_size = max(1, min(100, limit))
        items = service.list_decisions(limit=page_size, offset=max(0, offset))
        total = service.db.one("SELECT COUNT(*) AS total FROM decisions WHERE deleted_at IS NULL")["total"]
        return {"items": items, "total": total, "limit": page_size, "offset": max(0, offset)}

    @router.post("/decisions", status_code=201)
    def create_decision(payload: dict = Body(...), x_human_token: str = token):
        return service_factory().record_decision(payload, x_human_token)

    @router.get("/decisions/{decision_id}/due")
    def decision_due(decision_id: str):
        return service_factory().sentinel.due(decision_id)

    @router.delete("/decisions/{decision_id}")
    def delete_decision(decision_id: str, x_human_token: str = token):
        return service_factory().delete_decision(decision_id, x_human_token)

    @router.post("/decisions/{decision_id}/review")
    def review_decision(decision_id: str, payload: dict = Body(...), x_human_token: str = token):
        return service_factory().review_decision(decision_id, payload.get("action", ""), x_human_token)

    return router
