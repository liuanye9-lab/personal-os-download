from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from .change_events import changes


def register_change_events(app: FastAPI) -> None:
    @app.middleware("http")
    async def publish_committed_api_writes(request: Request, call_next):
        response = await call_next(request)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path.startswith("/api/") and response.status_code < 400:
            changes.publish()
        return response

    @app.get("/api/events", include_in_schema=False)
    async def event_stream():
        return StreamingResponse(changes.stream(), media_type="text/event-stream", headers={
            "Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive",
        })
