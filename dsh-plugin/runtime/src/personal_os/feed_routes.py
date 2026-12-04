"""HTTP routes and cooperative scheduled refresh for intelligence feeds."""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import APIRouter, BackgroundTasks, Body, Query
from fastapi.responses import Response

from .feed_digest import FeedDigestBridge
from .feishu import FeishuBridge
from .services.feeds import FeedService


def create_feed_routes(service_getter) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["feeds"])
    feeds = lambda: FeedService(service_getter())

    @router.get("/feeds")
    def list_feeds():
        return {"feeds": feeds().list_feeds()}

    @router.post("/feeds/subscribe", status_code=201)
    def subscribe(payload: dict = Body(...)):
        return feeds().subscribe(str(payload.get("url", "")), category=str(payload.get("category", "")),
                                 default_skill_id=payload.get("default_skill_id"))

    @router.patch("/feeds/{feed_id}")
    def update_feed(feed_id: str, payload: dict = Body(...)):
        return feeds().update_feed(feed_id, payload)

    @router.post("/feeds/{feed_id}/refresh", status_code=202)
    def refresh_feed(feed_id: str, background: BackgroundTasks):
        feeds().get_feed(feed_id)
        background.add_task(feeds().refresh, feed_id)
        return {"feed_id": feed_id, "status": "queued"}

    @router.post("/feeds/refresh", status_code=202)
    def refresh_all(background: BackgroundTasks):
        background.add_task(feeds().refresh_all, scheduled=False)
        return {"status": "queued", "trigger": "manual"}

    @router.post("/feeds/opml/import")
    def import_opml(payload: dict = Body(...)):
        return feeds().import_opml(str(payload.get("content", "")))

    @router.get("/feeds/opml/export")
    def export_opml():
        return Response(feeds().export_opml(), media_type="text/x-opml; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="personal-os-feeds.opml"'})

    @router.get("/feeds/items")
    def list_items(feed_id: str | None = None, filter: str = "relevance", limit: int = Query(100, ge=1, le=200)):
        return {"items": feeds().list_items(feed_id=feed_id, filter_name=filter, limit=limit)}

    @router.get("/feeds/items/{item_id}")
    def get_item(item_id: str):
        return feeds().get_item(item_id)

    @router.post("/feeds/items/{item_id}/open")
    def open_item(item_id: str, payload: dict = Body(default={})):
        return feeds().open_item(item_id, full_text=payload.get("full_text") is True)

    @router.patch("/feeds/items/{item_id}/read")
    def mark_read(item_id: str, payload: dict = Body(...)):
        if not isinstance(payload.get("read"), bool):
            return Response(status_code=422)
        return feeds().mark_read(item_id, payload["read"])

    @router.post("/feeds/items/{item_id}/distill", status_code=202)
    def distill_item(item_id: str, payload: dict = Body(default={})):
        return feeds().distill_item(item_id, skill_id=payload.get("skill_id"),
                                    prefix_instruction=str(payload.get("prefix_instruction", "")))

    return router


@asynccontextmanager
async def feeds_lifespan(service):
    """The scheduler performs no request while the global kill switch is engaged."""
    stop = asyncio.Event()
    interval = max(300, int(os.environ.get("POS_FEED_REFRESH_SECONDS", "1800")))

    async def worker():
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                def scheduled_tick():
                    from .feishu import FeishuBridge
                    refreshed = FeedService(service).refresh_all(scheduled=True)
                    delivery = ({"state": "suspended"} if refreshed.get("status") == "suspended"
                                else FeedDigestBridge(FeishuBridge(service.db)).scheduled())
                    return {"refresh": refreshed, "digest": delivery}
                await asyncio.to_thread(scheduled_tick)

    task = asyncio.create_task(worker())
    try:
        yield
    finally:
        stop.set()
        await task
