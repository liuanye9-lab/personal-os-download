from __future__ import annotations

import os
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Header, Request
from fastapi.responses import JSONResponse

from .config import load_config, save_config
from .feishu import FeishuBridge
from .feishu_credentials import feishu_credentials, safe_error
from .feed_digest import FeedDigestBridge
from .feishu_sdk import send_test_message
from .feishu_runtime import FeishuRuntime
from .feishu_inbox import FeishuInbox
from .feishu_wiki import FeishuWikiSync
from .feishu_ws import feishu_ws_status
from .human_gate import audit, require_human
from .services import PersonalOS

FIELDS = ("bitable_url", "wiki_space_id", "wiki_url", "receive_id", "bot_url")
SECRET_FIELDS = ("app_id", "app_secret", "verification_token")


def _url(value: object, feishu_only: bool = True) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = urlparse(text)
    valid_host = parsed.hostname and (not feishu_only or parsed.hostname == "feishu.cn" or parsed.hostname.endswith(".feishu.cn") or parsed.hostname == "larksuite.com" or parsed.hostname.endswith(".larksuite.com"))
    if parsed.scheme != "https" or not valid_host:
        raise ValueError("飞书入口必须是 feishu.cn / larksuite.com 的 HTTPS URL")
    return text


def public_feishu_config() -> dict:
    saved = load_config().get("feishu", {})
    result = {key: str(saved.get(key, "")) for key in FIELDS}
    credentials = feishu_credentials()
    result.update({
        "app_id_configured": bool(credentials["app_id"]),
        "app_secret_configured": bool(credentials["app_secret"]),
        "verification_token_configured": bool(credentials["verification_token"]),
        "receive_id_configured": bool(os.environ.get("POS_FEISHU_RECEIVE_ID", "").strip() or saved.get("receive_id")),
    })
    return result


def _sync_link(service: PersonalOS, link_id: str, title: str, url: str, icon: str, sort_order: int) -> None:
    service.db.execute("INSERT INTO capsule_links(id,kind,title,url,icon,sort_order,enabled) VALUES (?,'feishu',?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET url=excluded.url,enabled=excluded.enabled", (link_id, title, url, icon, sort_order, int(bool(url))))


def save_feishu_config(service: PersonalOS, payload: dict) -> dict:
    unknown = set(payload) - set(FIELDS) - set(SECRET_FIELDS)
    if unknown:
        raise ValueError("包含不支持的飞书配置项")
    config = load_config()
    saved = dict(config.get("feishu", {}))
    for key in (*FIELDS, *SECRET_FIELDS):
        if key not in payload:
            continue
        if key in ("bitable_url", "wiki_url", "bot_url"):
            saved[key] = _url(payload[key])
        elif key in ("app_secret", "verification_token"):
            value = str(payload.get(key) or "").strip()
            if len(value) > 256 or any(ord(char) < 32 for char in value):
                raise ValueError(f"{key} 格式无效")
            saved[key] = value
        else:
            value = str(payload.get(key) or "").strip()
            if value and (len(value) > 160 or not all(char.isalnum() or char in "_-" for char in value)):
                raise ValueError(f"{key} 格式无效")
            saved[key] = value
    config["feishu"] = saved
    save_config(config)
    _sync_link(service, "00000000-0000-4000-8000-000000000011", "飞书多维表格", saved.get("bitable_url", ""), "tablecells", 10)
    _sync_link(service, "00000000-0000-4000-8000-000000000012", "飞书 Wiki", saved.get("wiki_url", ""), "book.closed", 20)
    _sync_link(service, "00000000-0000-4000-8000-000000000013", "飞书 Bot 直达", saved.get("bot_url", ""), "message", 30)
    return public_feishu_config()


def _runtime(request: Request):
    runtime = getattr(request.app.state, "feishu_runtime", None)
    if runtime is None:
        runtime = FeishuRuntime()
        request.app.state.feishu_runtime = runtime
    return runtime


def create_feishu_routes(service_factory: Callable[[], PersonalOS], bridge_factory: Callable[[], FeishuBridge]) -> APIRouter:
    router = APIRouter(prefix="/api/feishu", tags=["feishu-config"])

    @router.get("/config")
    def get_config():
        return public_feishu_config()

    @router.patch("/config")
    def patch_config(request: Request, payload: dict = Body(...), x_human_token: str = Header(default="", alias="X-Human-Token")):
        service = service_factory()
        actor = require_human(x_human_token, "修改飞书配置")
        try:
            result = save_feishu_config(service, payload)
            try:
                reload_status = _runtime(request).reload()
                result["websocket_reload"] = reload_status.get("reload_state", "reloaded") if isinstance(reload_status, dict) else "reloaded"
            except Exception as error:
                result["websocket_reload"] = "failed"
                result["reload_error"] = safe_error(error)
            with service.db.transaction() as conn:
                audit(conn, "update_feishu_config", "feishu_config", "singleton", actor,
                      {"websocket_reload": result.get("websocket_reload", "unknown")})
            return result
        except ValueError as error:
            return JSONResponse(status_code=400, content={"detail": str(error)})

    @router.post("/sync-wiki")
    def sync_wiki(x_human_token: str = Header(default="", alias="X-Human-Token")):
        service = service_factory()
        actor = require_human(x_human_token, "全量同步飞书知识库")
        result = FeishuWikiSync(service.db, bridge_factory()).sync(all=True)
        states = {"completed": "synced", "disabled": "not_configured", "deferred": "not_configured"}
        result["state"] = states.get(str(result.get("status", "")), str(result.get("status", "unknown")))
        with service.db.transaction() as conn:
            audit(conn, "sync_feishu_wiki", "feishu_wiki", "all", actor, {"state": result["state"]})
        return result

    @router.post("/push-card")
    def push_card(payload: dict = Body(...), x_human_token: str = Header(default="", alias="X-Human-Token")):
        service = service_factory()
        actor = require_human(x_human_token, "推送飞书卡片")
        bridge = bridge_factory()
        if payload.get("type") == "guoxue":
            result = bridge.push_daily(str(payload.get("id", "")), str(payload.get("receive_id", "")))
        else:
            result = bridge.push_card(payload.get("type", ""), payload.get("id", ""), payload.get("receive_id", ""))
        with service.db.transaction() as conn:
            audit(conn, "push_feishu_card", "feishu_card", str(payload.get("type", "")), actor,
                  {"state": result.get("state", "unknown")})
        return result

    @router.post("/card-action")
    def card_action(
        payload: dict = Body(...),
        x_human_token: str = Header(default="", alias="X-Human-Token"),
        x_feishu_signature: str = Header(default="", alias="X-Feishu-Signature"),
    ):
        """Require the local human token or an HMAC bound to the authorized Feishu operator."""
        return bridge_factory().process_action(
            payload.get("action_id", ""), payload.get("entity_id", ""), payload.get("card_type", ""), payload.get("action", ""),
            payload.get("message_id", ""), x_human_token, x_feishu_signature, str(payload.get("operator_open_id") or ""),
        )

    @router.post("/feed-digest/push")
    def push_feed_digest(payload: dict = Body(default={})):
        return FeedDigestBridge(bridge_factory()).push(str(payload.get("receive_id", "")))

    @router.post("/test-message")
    def test_message(payload: dict = Body(...), x_human_token: str = Header(default="", alias="X-Human-Token")):
        service = service_factory()
        actor = require_human(x_human_token, "发送飞书测试消息")
        try:
            result = send_test_message(str(payload.get("receive_id", "")))
            with service.db.transaction() as conn:
                audit(conn, "send_feishu_test_message", "feishu_message", "test", actor,
                      {"state": result.get("state", "sent") if isinstance(result, dict) else "sent"})
            return result
        except (ValueError, RuntimeError) as error:
            message = safe_error(error)
            with service.db.transaction() as conn:
                audit(conn, "send_feishu_test_message", "feishu_message", "test", actor, {"state": "failed"})
            return JSONResponse(status_code=400, content={"detail": message})

    @router.get("/status")
    def get_status(request: Request):
        service = service_factory()
        bridge = bridge_factory()
        runtime = _runtime(request)
        status = runtime.snapshot() if hasattr(runtime, "snapshot") else feishu_ws_status(service.db.path.parent)
        outbox = service.db.one("SELECT SUM(CASE WHEN state IN ('pending','failed') THEN 1 ELSE 0 END) pending,SUM(CASE WHEN state='dead_letter' THEN 1 ELSE 0 END) dead_letter FROM sync_outbox")
        status.update({"cli_configured": bool(bridge.executable), "outbox": {"pending": outbox["pending"] or 0, "dead_letter": outbox["dead_letter"] or 0}, "config": public_feishu_config()})
        status["inbox"] = FeishuInbox(service.db).summary()
        return status

    return router
