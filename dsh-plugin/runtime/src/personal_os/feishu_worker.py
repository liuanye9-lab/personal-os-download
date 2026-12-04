from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress

from .feishu_runtime import FeishuRuntime
from .feishu_wiki import FeishuWikiSync
from .observability import log_event


def _sync_interval() -> int:
    try:
        return max(5, int(os.environ.get("POS_FEISHU_SYNC_INTERVAL", "30")))
    except ValueError:
        log_event("feishu_sync_interval_invalid", fallback_seconds=30)
        return 30


async def _consume_outbox() -> None:
    interval = _sync_interval()
    while True:
        try:
            await asyncio.to_thread(FeishuWikiSync().sync, background=True)
        except Exception as exc:
            log_event("feishu_wiki_worker_deferred", error_type=type(exc).__name__)
        await asyncio.sleep(interval)


@asynccontextmanager
async def feishu_lifespan(app):
    runtime = getattr(app.state, "feishu_runtime", None) or FeishuRuntime()
    app.state.feishu_runtime = runtime
    runtime.start()
    worker = asyncio.create_task(_consume_outbox())
    try:
        yield
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
        runtime.stop()
