"""Resolve channel pages to RSS without executing page scripts."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from ..ingestors import classify_url
from ..ingestors.safe_http import fetch_public_url
from .base import DomainError

_CHANNEL = re.compile(r'"channelId"\s*:\s*"(UC[\w-]+)"|itemprop="channelId"\s+content="(UC[\w-]+)"')
_ALTERNATE = re.compile(r'<link[^>]+(?:type=["\']application/(?:rss|atom)\+xml["\'][^>]+href=["\']([^"\']+)|href=["\']([^"\']+)["\'][^>]+type=["\']application/(?:rss|atom)\+xml["\'])', re.I)


def resolve_feed_url(raw_url: str) -> str:
    url = classify_url(raw_url).url
    host = (urlsplit(url).hostname or "").lower()
    path = urlsplit(url).path
    if host.endswith("youtube.com"):
        match = re.search(r"/channel/(UC[\w-]+)", path)
        if match:
            return f"https://www.youtube.com/feeds/videos.xml?channel_id={match.group(1)}"
        if "/feeds/videos.xml" in path:
            return url
        page = fetch_public_url(url).text
        match = _CHANNEL.search(page)
        if not match:
            raise DomainError("YouTube 页面没有公开频道 ID")
        channel_id = match.group(1) or match.group(2)
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    if host == "podcasts.apple.com":
        match = re.search(r"/id(\d+)", path)
        if not match:
            raise DomainError("Apple Podcasts 链接缺少节目 ID")
        lookup = fetch_public_url(f"https://itunes.apple.com/lookup?id={match.group(1)}&entity=podcast").text
        try:
            payload = json.loads(lookup)
            feed_url = payload["results"][0]["feedUrl"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise DomainError("Apple Podcasts 未提供公开 RSS 地址") from exc
        return classify_url(feed_url).url
    return url


def discover_alternate(page: str) -> str:
    match = _ALTERNATE.search(page[:500_000])
    return (match.group(1) or match.group(2)).strip() if match else ""
