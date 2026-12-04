"""Privacy-aware Markdown extraction fallback adapted from qiaomu-markdown-proxy (MIT)."""
from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

from ..config import load_config
from .guards import is_suspect
from .models import IngestError, IngestedDocument
from .safe_http import Resolver, assert_public_url, fetch_public_url

DEFAULT_CHANNELS = ("https://r.jina.ai/", "https://defuddle.md/")


def normalize_channels(channels: object) -> list[str]:
    if not isinstance(channels, list) or not channels:
        raise ValueError("Markdown 代理通道必须是非空列表")
    normalized = []
    for value in channels:
        if not isinstance(value, str):
            raise ValueError("Markdown 代理通道必须是字符串")
        channel = value.strip().rstrip("/") + "/"
        parsed = urlsplit(channel)
        if parsed.scheme != "https" or parsed.hostname not in {"r.jina.ai", "defuddle.md"}:
            raise ValueError("仅支持受信任的 HTTPS Markdown 代理通道")
        if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path != "/":
            raise ValueError("Markdown 代理通道不能包含凭证、查询或额外路径")
        if channel not in normalized:
            normalized.append(channel)
    return normalized


class MarkdownProxy:
    """Try configurable Markdown channels without weakening extraction guards."""

    def __init__(self, *, enabled: bool = True, channels: list[str] | None = None,
                 fetcher: Callable[[str], str] | None = None,
                 transport: httpx.BaseTransport | None = None, resolver: Resolver | None = None):
        self.enabled = enabled
        self.channels = normalize_channels(channels or list(DEFAULT_CHANNELS))
        self.fetcher = fetcher
        self.transport = transport
        self.resolver = resolver

    @classmethod
    def from_config(cls) -> MarkdownProxy:
        config = load_config()
        settings = config.get("settings", {})
        try:
            channels = normalize_channels(settings.get("markdown_proxy_channels", list(DEFAULT_CHANNELS)))
        except ValueError:
            channels = list(DEFAULT_CHANNELS)
        return cls(enabled=settings.get("markdown_proxy_enabled", True) is True, channels=channels)

    def _fetch(self, url: str) -> str:
        return fetch_public_url(url, transport=self.transport, resolver=self.resolver).text

    def extract(self, url: str) -> IngestedDocument:
        assert_public_url(url, self.resolver)
        if not self.enabled:
            raise IngestError("Markdown 代理已在设置中关闭")
        errors = []
        for channel in self.channels:
            host = urlsplit(channel).hostname or "unknown"
            try:
                target = channel + url
                raw = self.fetcher(target) if self.fetcher else self._fetch(target)
                title, text = self._clean_markdown(raw)
                if len(text) < 160 or len([line for line in text.splitlines() if line.strip()]) < 3:
                    raise IngestError(f"{host} 返回内容过短")
                if is_suspect(text):
                    raise IngestError(f"{host} 返回疑似反爬或验证页，已拦截")
                return IngestedDocument(
                    url=url, title=title or url, text=text, platform="web",
                    extractor=f"markdown-proxy:{host}",
                    warnings=[f"通过 {host} 提取公开网页；原文未用于摘要之外的自动决策"],
                )
            except IngestError as exc:
                if any(mark in str(exc) for mark in ("内网", "私有", "禁止请求")):
                    raise
                errors.append(f"{host}: {exc}")
            except (httpx.HTTPError, UnicodeError, ValueError) as exc:
                errors.append(f"{host}: {exc}")
        raise IngestError("Markdown 代理提取失败：" + "；".join(errors))

    @staticmethod
    def _clean_markdown(raw: str) -> tuple[str, str]:
        raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S).strip()
        title = ""
        match = re.search(r"(?:^|\n)Title:\s*(.+)", raw)
        if match:
            title = match.group(1).strip()
        raw = re.sub(r"(?:^|\n)Title:\s*.+(?=\n|$)", "", raw)
        raw = re.sub(r"(?:^|\n)URL Source:\s*.+(?=\n|$)", "", raw)
        raw = raw.replace("Markdown Content:", "")
        if not title:
            heading = re.search(r"(?:^|\n)#\s+([^\n]+)", raw)
            title = heading.group(1).strip() if heading else ""
        lines = [line.rstrip() for line in raw.splitlines()]
        while lines and not lines[0].strip():
            lines.pop(0)
        return title[:500], "\n".join(lines).strip()
