from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import stat
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse, urlunparse

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .config import home
from .db import Database, utcnow
from .human_gate import human_token
from .services import DomainError, PersonalOS
from typing import Callable

TICKET_SECONDS = 90
SESSION_SECONDS = 30 * 24 * 60 * 60
COOKIE_NAME = "pos_local_session"
ALLOWED_QUERY = {"tab", "item", "view", "action", "voice"}
BRIDGE_TOKEN_NAME = ".lay-bridge-token"


def _expected_bridge_token() -> str:
    """Read only the narrowly scoped Lay pairing credential, never config/human tokens."""
    path = home() / BRIDGE_TOKEN_NAME
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > 256:
                return ""
            raw = os.read(descriptor, 257)
        finally:
            os.close(descriptor)
        token = raw.decode("ascii").strip()
        return token if 32 <= len(token) <= 128 else ""
    except (OSError, UnicodeError):
        return ""


def _valid_bridge_token(supplied: str) -> bool:
    expected = _expected_bridge_token()
    return bool(expected and supplied and len(supplied) <= 128 and hmac.compare_digest(expected, supplied))


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _iso_after(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def _fresh(value: str) -> bool:
    try:
        return datetime.fromisoformat(value) > datetime.now(timezone.utc)
    except (TypeError, ValueError):
        return False


def is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def _validated_target(raw: str) -> str:
    parsed = urlparse(raw)
    if parsed.scheme != "http" or not is_loopback(parsed.hostname) or parsed.username or parsed.password:
        raise DomainError("本机握手只打开无凭据的 loopback HTTP 工作台")
    if parsed.path not in {"", "/"} or parsed.fragment or any(item.split("=", 1)[0] not in ALLOWED_QUERY for item in parsed.query.split("&") if item):
        raise DomainError("本机握手目标仅支持工作台根路径与白名单导航参数")
    return urlunparse(("http", parsed.netloc, "/", "", parsed.query, ""))


def issue_handshake(db: Database, target: str) -> str:
    target = _validated_target(target)
    ticket = secrets.token_urlsafe(32)
    now = utcnow()
    with db.transaction() as conn:
        conn.execute("DELETE FROM local_handshake_tickets WHERE expires_at<=? OR used_at IS NOT NULL", (now,))
        conn.execute("INSERT INTO local_handshake_tickets(token_hash,created_at,expires_at) VALUES (?,?,?)",
                     (_hash(ticket), now, _iso_after(TICKET_SECONDS)))
    fragment = urlencode({"handshake": ticket})
    return f"{target}#{fragment}"


def _trusted_origin(origin: str | None) -> bool:
    if origin == "dsh-app://app":
        return True
    parsed = urlparse(origin or "")
    return (parsed.scheme == "http" and is_loopback(parsed.hostname) and not parsed.username and not parsed.password
            and parsed.path in {"", "/"} and not parsed.params and not parsed.query and not parsed.fragment)


def exchange_handshake(db: Database, ticket: str, host: str | None, origin: str | None) -> tuple[str, str]:
    if not is_loopback(host) or not _trusted_origin(origin):
        raise DomainError("本机握手仅接受受信任工作台来源与 loopback 客户端")
    if not ticket or len(ticket) > 128:
        raise DomainError("本机握手票据无效")
    try:
        ticket_hash = _hash(ticket)
    except UnicodeEncodeError as exc:
        raise DomainError("本机握手票据格式无效") from exc
    session, now = secrets.token_urlsafe(32), utcnow()
    expires = _iso_after(SESSION_SECONDS)
    with db.transaction() as conn:
        row = conn.execute("SELECT * FROM local_handshake_tickets WHERE token_hash=?", (ticket_hash,)).fetchone()
        if not row or row["used_at"] or not _fresh(row["expires_at"]):
            raise DomainError("本机握手票据已使用或过期，请从 bootstrap / 灵动胶囊重新打开")
        consumed = conn.execute("UPDATE local_handshake_tickets SET used_at=? WHERE token_hash=? AND used_at IS NULL", (now, ticket_hash)).rowcount
        if consumed != 1:
            raise DomainError("本机握手票据已使用")
        conn.execute("DELETE FROM local_browser_sessions WHERE expires_at<=?", (now,))
        conn.execute("INSERT INTO local_browser_sessions(token_hash,created_at,expires_at) VALUES (?,?,?)",
                     (_hash(session), now, expires))
    return session, expires


def valid_session(db: Database, token: str, host: str | None, touch: bool = False) -> dict | None:
    if not token or len(token) > 128 or not is_loopback(host):
        return None
    try:
        token_hash = _hash(token)
    except UnicodeEncodeError:
        return None
    row = db.one("SELECT * FROM local_browser_sessions WHERE token_hash=?", (token_hash,))
    if not row or not _fresh(row["expires_at"]):
        return None
    if touch:
        db.execute("UPDATE local_browser_sessions SET last_used_at=? WHERE token_hash=?", (utcnow(), token_hash))
    return row


def inject_local_human_header(request: Request, db: Database) -> None:
    """Map a guarded browser session to the existing Human-Only header inside this request only.

    The long-term token is neither returned nor persisted by the browser. Cross-site pages cannot
    add X-Local-Session through CORS, and the SameSite=Strict cookie is never enough on its own.
    """
    headers = request.scope.get("headers", [])
    if any(key.lower() == b"x-human-token" for key, _ in headers):
        return
    if request.headers.get("X-Local-Session") != "1" or not valid_session(db, request.cookies.get(COOKIE_NAME, ""), request.client.host if request.client else None, True):
        return
    request.scope["headers"] = [*headers, (b"x-human-token", human_token().encode("ascii"))]


class LocalHandshakeMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, service_getter: Callable[[], PersonalOS]):
        super().__init__(app)
        self.service_getter = service_getter

    async def dispatch(self, request: Request, call_next):
        inject_local_human_header(request, self.service_getter().db)
        return await call_next(request)


def create_local_handshake_routes(service_getter: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/local-handshake", tags=["local-handshake"])

    @router.post("/issue")
    def issue(request: Request, payload: dict = Body(...)):
        if not is_loopback(request.client.host if request.client else None) or not _valid_bridge_token(request.headers.get("X-Lay-Bridge-Token", "")):
            raise HTTPException(status_code=403, detail="Lay 本机配对凭据无效")
        target = payload.get("target", "")
        if not isinstance(target, str) or len(target) > 2048:
            raise DomainError("本机握手目标无效")
        return {"url": issue_handshake(service_getter().db, target), "expires_in_seconds": TICKET_SECONDS}

    @router.post("")
    def exchange(request: Request, payload: dict = Body(...)):
        service = service_getter()
        session, expires = exchange_handshake(service.db, str(payload.get("ticket", "")), request.client.host if request.client else None, request.headers.get("origin"))
        response = JSONResponse({"connected": True, "method": "local_session", "expires_at": expires})
        response.set_cookie(COOKIE_NAME, session, max_age=SESSION_SECONDS, httponly=True, secure=False, samesite="strict", path="/")
        return response

    @router.get("/status")
    def status(request: Request):
        service = service_getter()
        row = valid_session(service.db, request.cookies.get(COOKIE_NAME, ""), request.client.host if request.client else None)
        return {"connected": bool(row), "method": "local_session" if row else "manual_or_none", "expires_at": row["expires_at"] if row else None}

    @router.delete("")
    def revoke(request: Request):
        service = service_getter()
        raw = request.cookies.get(COOKIE_NAME, "")
        try:
            token_hash = _hash(raw) if raw and len(raw) <= 128 else ""
        except UnicodeEncodeError:
            token_hash = ""
        if token_hash:
            service.db.execute("DELETE FROM local_browser_sessions WHERE token_hash=?", (token_hash,))
        response = JSONResponse({"connected": False})
        response.delete_cookie(COOKIE_NAME, path="/")
        return response

    return router
