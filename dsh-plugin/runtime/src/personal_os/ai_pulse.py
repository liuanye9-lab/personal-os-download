"""Personal OS native surface for the independent AIHOT-derived AI Pulse engine.

The upstream service remains the only owner of collection, scoring and reports.
This module exposes a small same-origin read adapter and idempotent note capture.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sqlite3
from typing import Any, Callable, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, HttpUrl


DEFAULT_UPSTREAM = "http://127.0.0.1:3000"


class PulseCaptureRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    summary: str = Field(default="", max_length=8000)
    source_name: str = Field(default="未知来源", max_length=200)
    original_url: HttpUrl
    detail_url: HttpUrl | None = None
    category: str = Field(default="", max_length=80)


class PulseUpstreamError(RuntimeError):
    pass


class PulseNotFound(PulseUpstreamError):
    pass


def _upstream() -> str:
    value = (os.environ.get("AI_PULSE_UPSTREAM") or DEFAULT_UPSTREAM).strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc or parts.query or parts.fragment:
        raise HTTPException(status_code=500, detail="AI_PULSE_UPSTREAM 必须是无查询参数的 http(s) 服务地址")
    return value


def _safe_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    parts = urlsplit(value)
    return value if parts.scheme in {"http", "https"} and parts.netloc else ""


def _text(value: Any, default: str = "") -> str:
    return value.strip() if isinstance(value, str) and value.strip() else default


def _item(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    source = raw.get("source") if isinstance(raw.get("source"), dict) else {}
    links = raw.get("links") if isinstance(raw.get("links"), dict) else {}
    score = raw.get("score")
    return {
        "id": _text(raw.get("id") or raw.get("storyPublicId")),
        "title": _text(raw.get("title"), "未命名热点"),
        "summary": _text(raw.get("summary")),
        "source": _text(source.get("name"), "未知来源"),
        "url": _safe_url(links.get("original")),
        "detail_url": _safe_url(links.get("aihot") or links.get("story")),
        "published_at": raw.get("publishedAt") or raw.get("latestAt") or raw.get("discoveredAt"),
        "category": _text(raw.get("category"), "AI"),
        "score": score if isinstance(score, (int, float)) else None,
        "selected": bool(raw.get("selected", False)),
        "reason": _text(raw.get("reason")),
        "rank": raw.get("rank") if isinstance(raw.get("rank"), int) else None,
        "source_count": raw.get("sourceCount") if isinstance(raw.get("sourceCount"), int) else 0,
        "signal_count": raw.get("signalCount") if isinstance(raw.get("signalCount"), int) else 0,
        "participant_count": raw.get("participantCount") if isinstance(raw.get("participantCount"), int) else 0,
        "source_names": [name for name in raw.get("sourceNames", []) if isinstance(name, str)][:12]
        if isinstance(raw.get("sourceNames"), list) else [],
    }


def _daily(payload: Any) -> dict[str, Any] | None:
    report = payload.get("report") if isinstance(payload, dict) else None
    if not isinstance(report, dict):
        return None
    lead = report.get("lead") if isinstance(report.get("lead"), dict) else {}
    links = report.get("links") if isinstance(report.get("links"), dict) else {}
    sections = []
    for section in report.get("sections", []) if isinstance(report.get("sections"), list) else []:
        if not isinstance(section, dict):
            continue
        items = [_item(item) for item in section.get("items", []) if isinstance(item, dict)] \
            if isinstance(section.get("items"), list) else []
        sections.append({"label": _text(section.get("label"), "今日信号"), "items": [item for item in items if item]})
    flashes = [_item(item) for item in report.get("flashes", []) if isinstance(item, dict)] \
        if isinstance(report.get("flashes"), list) else []
    return {
        "date": _text(report.get("date")),
        "generated_at": report.get("generatedAt"),
        "window_start": report.get("windowStart"),
        "window_end": report.get("windowEnd"),
        "url": _safe_url(links.get("aihot")),
        "lead_title": _text(lead.get("title")),
        "lead": _text(lead.get("leadParagraph")),
        "sections": sections,
        "flashes": [item for item in flashes if item],
    }


async def _fetch_json(client: httpx.AsyncClient, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        response = await client.get(path, params=params)
    except (httpx.HTTPError, RuntimeError) as exc:
        raise PulseUpstreamError("AI Pulse upstream is unavailable") from exc
    if response.status_code == 404:
        raise PulseNotFound(path)
    if response.status_code != 200:
        raise PulseUpstreamError(f"AI Pulse upstream returned {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise PulseUpstreamError("AI Pulse upstream returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise PulseUpstreamError("AI Pulse upstream returned an invalid payload")
    return payload


def create_ai_pulse_routes(service_getter: Callable[[], Any]) -> APIRouter:
    router = APIRouter(prefix="/api/ai-pulse", tags=["ai-pulse"])

    @router.get("/overview")
    async def overview(
        mode: Literal["selected", "latest", "best"] = "selected",
        window: Literal["24h", "7d", "30d"] = "24h",
        q: str = Query(default="", max_length=80),
        limit: int = Query(default=60, ge=1, le=100),
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"mode": mode, "window": window, "limit": limit}
        if q.strip():
            params["q"] = q.strip()
        try:
            async with httpx.AsyncClient(
                base_url=_upstream(),
                timeout=httpx.Timeout(5.0, connect=2.0),
                follow_redirects=False,
                headers={"Accept": "application/json", "User-Agent": "Personal-OS-AI-Pulse/1.0"},
            ) as client:
                items_result, hot_result, daily_result = await asyncio.gather(
                    _fetch_json(client, "/api/v1/items", params),
                    _fetch_json(client, "/api/v1/hot"),
                    _fetch_json(client, "/api/v1/daily"),
                    return_exceptions=True,
                )
        except HTTPException:
            raise
        except (httpx.HTTPError, RuntimeError) as exc:
            raise HTTPException(status_code=503, detail="AI Pulse 引擎未连接，请检查本地服务和 AI_PULSE_UPSTREAM") from exc

        if isinstance(items_result, BaseException):
            raise HTTPException(status_code=503, detail="AI Pulse 引擎未连接。请先启动 apps/ai-pulse，再刷新此空间。")

        raw_items = items_result.get("items", []) if isinstance(items_result, dict) else []
        items = [_item(item) for item in raw_items if isinstance(item, dict)] if isinstance(raw_items, list) else []
        warnings: list[str] = []
        hot: list[dict[str, Any]] = []
        if isinstance(hot_result, BaseException):
            warnings.append("跨源热榜暂时不可用")
        else:
            raw_hot = hot_result.get("items", [])
            hot = [_item(item) for item in raw_hot if isinstance(item, dict)] if isinstance(raw_hot, list) else []

        daily = None
        if isinstance(daily_result, BaseException):
            if not isinstance(daily_result, PulseNotFound):
                warnings.append("今日日报尚未生成或暂时不可用")
        else:
            daily = _daily(daily_result)

        return {
            "engine": {"name": "Personal OS · AI Pulse", "available": True, "url": _upstream()},
            "generated_at": items_result.get("generatedAt"),
            "items": [item for item in items if item],
            "hot": [item for item in hot if item],
            "daily": daily,
            "partial": bool(warnings),
            "warnings": warnings,
        }

    @router.post("/capture")
    def capture_note(request: PulseCaptureRequest) -> dict[str, Any]:
        service = service_getter()
        original_url = str(request.original_url)
        source_id = "aipulse_" + hashlib.sha256(original_url.encode("utf-8")).hexdigest()[:32]
        existing = service.db.one("SELECT id,deleted_at FROM sources WHERE id=?", (source_id,))
        if existing:
            if existing["deleted_at"]:
                raise HTTPException(status_code=409, detail="这条热点已在回收箱，请先恢复后再打开")
            return {"id": source_id, "duplicate": True, "receipt": "这条热点已经沉淀到笔记"}
        title = request.title.strip()
        summary = request.summary.strip() or "这是一条由 AI Pulse 聚合的热点信号，请通过原文链接继续阅读与核验。"
        detail_url = str(request.detail_url) if request.detail_url else ""
        content = (
            f"# {title}\n\n{summary}\n\n"
            f"来源：{request.source_name.strip() or '未知来源'}\n"
            f"分类：{request.category.strip() or 'AI'}\n"
            f"原文：{original_url}\n"
            + (f"AI Pulse 详情：{detail_url}\n" if detail_url else "")
            + "\n---\n由 Personal OS · AI Pulse 收藏；摘要来自热点引擎，事实与结论请以原始来源为准。"
        )
        try:
            result = service.capture_source(
                title=title,
                domain="AI 热点",
                content=content,
                source_url=original_url,
                channel="web",
                source_id=source_id,
                defer_segmentation=True,
            )
        except sqlite3.IntegrityError as exc:
            if service.db.one("SELECT id FROM sources WHERE id=? AND deleted_at IS NULL", (source_id,)):
                return {"id": source_id, "duplicate": True, "receipt": "这条热点已经沉淀到笔记"}
            raise HTTPException(status_code=409, detail="热点收藏状态冲突，请刷新后重试") from exc
        return {**result, "duplicate": False}

    return router
