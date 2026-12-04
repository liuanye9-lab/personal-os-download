"""Bounded, redirect-validated HTTP for public RSS and Markdown resources."""
from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from ..db import LOCAL_DOCUMENT_PATH_PREFIX
from .models import IngestError

Resolver = Callable[[str], Iterable[ipaddress.IPv4Address | ipaddress.IPv6Address | str]]


def assert_public_url(url: str, resolver: Resolver | None = None) -> None:
    """Reject local/private input before any URL can leave this machine."""
    if url.startswith(LOCAL_DOCUMENT_PATH_PREFIX):
        raise IngestError("本地私有文档禁止发往外部代理")
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise IngestError("仅支持 http/https 公开链接；禁止将本地内容发往外部代理")
    if parsed.username or parsed.password:
        raise IngestError("禁止携带访问凭证")
    host = (parsed.hostname or "").lower()
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise IngestError("禁止请求私有或内网地址")
    try:
        addresses: Iterable[ipaddress.IPv4Address | ipaddress.IPv6Address | str] = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            if resolver:
                addresses = resolver(host)
            else:
                addresses = [item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
        except (OSError, ValueError) as exc:
            raise IngestError("无法验证目标是否为公网地址，已停止外部抓取") from exc
    addresses = list(addresses)
    if not addresses:
        raise IngestError("无法验证目标公网地址")
    try:
        if any(not ipaddress.ip_address(str(address)).is_global for address in addresses):
            raise IngestError("禁止请求私有或内网地址")
    except ValueError as exc:
        raise IngestError("目标地址格式无效") from exc


@dataclass(frozen=True)
class PublicResponse:
    url: str
    text: str
    content_type: str
    size: int


def fetch_public_url(url: str, *, transport: httpx.BaseTransport | None = None,
                     resolver: Resolver | None = None, timeout: float = 35,
                     max_bytes: int = 4_000_000, accept: str = "*/*") -> PublicResponse:
    current = url
    headers = {"User-Agent": "PersonalOS/1.0 (local intelligence reader)", "Accept": accept}
    try:
        with httpx.Client(transport=transport, follow_redirects=False, timeout=timeout, headers=headers) as client:
            for _ in range(6):
                assert_public_url(current, resolver)
                response = client.get(current)
                if response.is_redirect:
                    location = response.headers.get("location", "")
                    if not location:
                        raise IngestError("远程响应缺少重定向目标")
                    current = urljoin(current, location)
                    continue
                response.raise_for_status()
                if len(response.content) > max_bytes:
                    raise IngestError(f"远程内容超过 {max_bytes} 字节安全上限")
                return PublicResponse(current, response.text, response.headers.get("content-type", ""), len(response.content))
    except httpx.HTTPError as exc:
        raise IngestError(f"公开资源请求失败：{exc}") from exc
    raise IngestError("远程资源重定向次数过多")
