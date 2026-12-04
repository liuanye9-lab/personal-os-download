from __future__ import annotations

from fastapi import APIRouter, Body

from .services.base import DomainError
from .services.telemetry import REASON_TAGS, Telemetry


def create_telemetry_routes(service_getter):
    router = APIRouter(prefix="/api/telemetry", tags=["telemetry"])

    @router.get("/reason-tags")
    def reason_tags():
        return list(REASON_TAGS)

    @router.post("/signals", status_code=202)
    def capture_signal(payload: dict = Body(...)):
        raw_payload = payload.get("payload") or {}
        if not isinstance(raw_payload, dict):
            raise DomainError("信号 payload 必须是对象")
        return Telemetry(service_getter().db).capture_signal(
            str(payload.get("kind", "")), str(payload.get("object_type", "")),
            str(payload.get("object_id", "")), trace_id=payload.get("trace_id") or None,
            reason_tag=payload.get("reason_tag") or None, payload=raw_payload,
        )

    @router.get("/traces")
    def traces(object_id: str | None = None):
        return Telemetry(service_getter().db).traces(object_id)

    @router.get("/traces/{trace_id}")
    def trace(trace_id: str):
        row = service_getter().db.one("SELECT * FROM interaction_traces WHERE trace_id=?", (trace_id,))
        if not row:
            raise DomainError("轨迹不存在")
        return row

    @router.get("/signals")
    def signals(object_id: str | None = None):
        return Telemetry(service_getter().db).signals(object_id)

    return router
