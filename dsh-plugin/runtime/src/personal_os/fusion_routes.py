from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException

from .services.lay_fusion import LayFusionService


def create_fusion_routes(service: LayFusionService) -> APIRouter:
    """Bind desktop Lay captures to recoverable Personal OS working copies."""
    router = APIRouter(prefix="/api/fusion", tags=["lay-fusion"])

    @router.post("/captures")
    def capture(payload: dict = Body(...)):
        return service.capture(payload)

    @router.get("/captures/{lay_capture_id}")
    def receipt(lay_capture_id: str):
        result = service.get(lay_capture_id)
        if result is None:
            raise HTTPException(status_code=404, detail="尚未找到这条 Lay 捕获的 Personal OS 回执")
        return result

    return router
