from __future__ import annotations

from fastapi import APIRouter, Body, Header, Query

from .human_gate import require_human
from .lay_bridge import connection_status
from .services.lay_export import LayExportService


def create_lay_routes(service: LayExportService) -> APIRouter:
    router = APIRouter(prefix="/api/lay", tags=["lay-integration"])
    token = Header(default="", alias="X-Human-Token")

    @router.get("/status")
    def status(check: bool = True):
        return connection_status(check=check)

    @router.post("/exports/preview")
    def preview(payload: dict = Body(...)):
        return service.preview(str(payload.get("source_id") or ""))

    @router.get("/exports")
    def exports(source_id: str = Query(...)):
        return {"items": service.list_for_source(source_id)}

    @router.post("/exports")
    def stage(payload: dict = Body(...), x_human_token: str = token):
        require_human(x_human_token, "暂存 Personal OS → Lay Proposal")
        return service.stage(str(payload.get("source_id") or ""), str(payload.get("expected_revision") or ""))

    @router.get("/exports/{export_id}")
    def receipt(export_id: str):
        return service.get(export_id)

    @router.post("/exports/{export_id}/reconcile")
    def reconcile(export_id: str, x_human_token: str = token):
        require_human(x_human_token, "Personal OS → Lay 导出对账")
        return service.reconcile(export_id)

    @router.post("/exports/{export_id}/approve")
    def approve(export_id: str, payload: dict = Body(...), x_human_token: str = token):
        return service.approve(export_id, str(payload.get("expected_hash") or ""), x_human_token)

    return router
