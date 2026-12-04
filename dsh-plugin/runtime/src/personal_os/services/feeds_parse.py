"""RSS/Atom normalization with stable entry identities and safe outbound links."""
from __future__ import annotations

import calendar
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit

import feedparser

from .base import DomainError


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.ignored = 0

    def handle_starttag(self, tag, _attrs):
        if tag in {"script", "style"}:
            self.ignored += 1
        elif tag in {"p", "br", "li", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.ignored:
            self.ignored -= 1

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data)


def plain_text(value: object, limit: int = 12000) -> str:
    parser = _Text()
    parser.feed(str(value or "")[:200_000])
    text = re.sub(r"[ \t]+", " ", "".join(parser.parts))
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:limit]


def safe_link(value: object) -> str:
    link = str(value or "").strip()
    parsed = urlsplit(link)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        return ""
    return link[:2048]


def _date(entry: dict) -> str | None:
    value = entry.get("published_parsed") or entry.get("updated_parsed")
    if not value:
        return None
    try:
        return datetime.fromtimestamp(calendar.timegm(value), timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def parse_feed(raw: str, *, kind: str = "rss", limit: int = 200) -> dict:
    parsed = feedparser.parse(raw)
    feed = parsed.get("feed", {})
    if not feed.get("title") and not parsed.get("entries"):
        detail = parsed.get("bozo_exception", "缺少频道标题与条目")
        raise DomainError(f"无法识别 RSS / Atom：{detail}")
    image = feed.get("image", {}) or {}
    itunes_image = feed.get("itunes_image", {}) or {}
    entries = []
    for entry in parsed.get("entries", [])[:limit]:
        title = plain_text(entry.get("title"), 500) or "未命名条目"
        link = safe_link(entry.get("link"))
        external = str(entry.get("id") or entry.get("guid") or link or f"{title}:{entry.get('published', '')}").strip()[:1000]
        if not link:
            continue
        content = ""
        if entry.get("content"):
            content = plain_text(entry["content"][0].get("value"), 200_000)
        summary = plain_text(entry.get("summary") or entry.get("description"), 20_000)
        enclosures = entry.get("enclosures", []) or []
        media_url = next((safe_link(item.get("href") or item.get("url")) for item in enclosures
                          if safe_link(item.get("href") or item.get("url"))), "")
        entries.append({
            "external_id": external, "title": title, "url": link,
            "published_at": _date(entry), "summary": summary, "content": content,
            "media_url": media_url,
        })
    return {
        "channel_name": plain_text(feed.get("title"), 180) or "未命名频道",
        "avatar_url": safe_link(image.get("href") or itunes_image.get("href")),
        "kind": kind, "entries": entries,
    }
