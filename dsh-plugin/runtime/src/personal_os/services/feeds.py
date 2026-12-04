"""Subscribed intelligence sources, local relevance, and lossless distillation handoff."""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urljoin
from xml.sax.saxutils import escape, quoteattr

from defusedxml import ElementTree

from ..db import utcnow
from ..ingestors import classify_url, ingest_url
from ..ingestors.models import IngestedDocument, TranscriptSegment
from ..ingestors.safe_http import fetch_public_url
from .base import DomainError, _id, kill_switch_state
from .feed_relevance import score_items
from .feed_resolver import discover_alternate, resolve_feed_url
from .feeds_parse import parse_feed
from .ingest import UrlIngestionManager


def _seconds(anchor: str) -> float:
    parts = anchor.split(":")
    value = 0.0
    for part in parts:
        value = value * 60 + int(part)
    return value


class FeedService:
    def __init__(self, service):
        self.service = service
        self.db = service.db

    @staticmethod
    def _feed(row) -> dict:
        result = dict(row)
        result["enabled"] = bool(result["enabled"])
        return result

    @staticmethod
    def _item(row) -> dict:
        result = dict(row)
        result["read"] = bool(result.get("read_at"))
        result["distilled"] = bool(result.get("distillation_ready"))
        result["relevance_keywords"] = json.loads(result.get("relevance_keywords") or "[]")
        if "anchors_json" in result:
            result["anchors"] = json.loads(result.pop("anchors_json") or "[]")
        return result

    def _download(self, url: str) -> tuple[str, dict]:
        resolved = resolve_feed_url(url)
        response = fetch_public_url(resolved, accept="application/rss+xml, application/atom+xml, application/xml, text/xml, text/html")
        try:
            return response.url, parse_feed(response.text)
        except DomainError:
            alternate = discover_alternate(response.text)
            if not alternate:
                raise
            resolved = classify_url(urljoin(response.url, alternate)).url
            response = fetch_public_url(resolved, accept="application/rss+xml, application/atom+xml, application/xml")
            return response.url, parse_feed(response.text)

    def subscribe(self, raw_url: str, *, category: str = "", default_skill_id: str | None = None) -> dict:
        url = classify_url(raw_url).url
        existing = self.db.one("SELECT id FROM feeds WHERE url=?", (url,))
        if existing:
            return {**self.get_feed(existing["id"]), "new_items": 0, "already_subscribed": True}
        if default_skill_id:
            self.service._resolve_skill("qingcheng", default_skill_id, "")
        resolved, parsed = self._download(url)
        existing = self.db.one("SELECT id FROM feeds WHERE url=?", (resolved,))
        if existing:
            return {**self.get_feed(existing["id"]), "new_items": 0, "already_subscribed": True}
        feed_id = _id()
        kind = "youtube" if "youtube.com/feeds/videos.xml" in resolved else "rss"
        with self.db.transaction() as conn:
            self._add_feed(conn, feed_id, resolved, parsed["channel_name"], parsed["avatar_url"], category, kind, default_skill_id)
            inserted = self._save_entries(conn, feed_id, parsed["entries"])
            conn.execute("UPDATE feeds SET last_fetched_at=?,last_error=NULL WHERE id=?", (utcnow(), feed_id))
        result = self.get_feed(feed_id)
        result["new_items"] = len(inserted)
        return result

    @staticmethod
    def _add_feed(conn, feed_id: str, url: str, name: str, avatar: str, category: str, kind: str, skill_id: str | None) -> None:
        conn.execute("""INSERT INTO feeds(id,url,kind,channel_name,avatar_url,category,default_skill_id)
            VALUES(?,?,?,?,?,?,?)""", (feed_id, url, kind, name[:180], avatar[:2048], category[:100], skill_id))

    def _save_entries(self, conn, feed_id: str, entries: list[dict]) -> list[str]:
        inserted = []
        for entry in entries:
            item_id = hashlib.sha256(f"{feed_id}:{entry['external_id']}".encode()).hexdigest()[:32]
            cursor = conn.execute("""INSERT OR IGNORE INTO feed_items(id,feed_id,external_id,title,url,published_at,summary,content,media_url)
                VALUES(?,?,?,?,?,?,?,?,?)""", (item_id, feed_id, entry["external_id"], entry["title"], entry["url"],
                entry["published_at"], entry["summary"], entry["content"], entry["media_url"]))
            if cursor.rowcount:
                inserted.append(item_id)
        score_items(conn, inserted)
        return inserted

    def refresh(self, feed_id: str) -> dict:
        row = self.db.one("SELECT * FROM feeds WHERE id=?", (feed_id,))
        if not row:
            raise DomainError("订阅源不存在", 404)
        try:
            _resolved, parsed = self._download(row["url"])
            with self.db.transaction() as conn:
                conn.execute("UPDATE feeds SET channel_name=?,avatar_url=?,last_fetched_at=?,last_error=NULL,updated_at=? WHERE id=?",
                             (parsed["channel_name"], parsed["avatar_url"], utcnow(), utcnow(), feed_id))
                inserted = self._save_entries(conn, feed_id, parsed["entries"])
            return {"feed_id": feed_id, "new_items": len(inserted), "status": "completed"}
        except DomainError as exc:
            self.db.execute("UPDATE feeds SET last_error=?,updated_at=? WHERE id=?", (str(exc)[:500], utcnow(), feed_id))
            raise

    def refresh_all(self, *, scheduled: bool = False) -> dict:
        if scheduled and kill_switch_state(self.db)["engaged"]:
            return {"status": "suspended", "reason": "kill_switch_engaged", "refreshed": 0}
        rows = self.db.fetch("SELECT id FROM feeds WHERE enabled=1 ORDER BY created_at")
        results = []
        for row in rows:
            try:
                results.append(self.refresh(row["id"]))
            except DomainError as exc:
                results.append({"feed_id": row["id"], "status": "failed", "error": str(exc)})
        return {"status": "completed", "refreshed": len(rows), "results": results}

    def get_feed(self, feed_id: str) -> dict:
        row = self.db.one("SELECT * FROM feeds WHERE id=?", (feed_id,))
        if not row:
            raise DomainError("订阅源不存在", 404)
        return self._feed(row)

    def list_feeds(self) -> list[dict]:
        return [self._feed(row) for row in self.db.fetch("""SELECT f.*,
            (SELECT count(*) FROM feed_items i WHERE i.feed_id=f.id AND i.read_at IS NULL) AS unread_count
            FROM feeds f ORDER BY f.enabled DESC,f.updated_at DESC""")]

    def update_feed(self, feed_id: str, patch: dict) -> dict:
        allowed = {"enabled", "category", "default_skill_id"}
        if set(patch) - allowed:
            raise DomainError("不支持的订阅设置", 422)
        if patch.get("default_skill_id"):
            self.service._resolve_skill("qingcheng", patch["default_skill_id"], "")
        sets = [f"{key}=?" for key in patch]
        if sets:
            self.db.execute(f"UPDATE feeds SET {','.join(sets)},updated_at=? WHERE id=?", (*patch.values(), utcnow(), feed_id))
        return self.get_feed(feed_id)

    _ITEM_SELECT = """SELECT i.*,EXISTS(SELECT 1 FROM source_payloads p WHERE p.source_id=i.source_id AND p.processing_state='ready') AS distillation_ready
        FROM feed_items i"""

    def list_items(self, *, feed_id: str | None = None, filter_name: str = "relevance", limit: int = 100) -> list[dict]:
        where, params, order = [], [], "i.relevance_score DESC,i.published_at DESC,i.created_at DESC"
        if feed_id:
            where.append("i.feed_id=?")
            params.append(feed_id)
        if filter_name == "unread":
            where.append("i.read_at IS NULL")
        elif filter_name == "distilled":
            where.append("EXISTS(SELECT 1 FROM source_payloads p WHERE p.source_id=i.source_id AND p.processing_state='ready')")
        elif filter_name == "latest":
            order = "i.published_at DESC,i.created_at DESC"
        elif filter_name != "relevance":
            raise DomainError("未知条目筛选", 422)
        clause = " WHERE " + " AND ".join(where) if where else ""
        params.append(max(1, min(limit, 200)))
        return [self._item(row) for row in self.db.fetch(
            self._ITEM_SELECT + clause + f" ORDER BY {order} LIMIT ?", params)]

    def get_item(self, item_id: str) -> dict:
        row = self.db.one(self._ITEM_SELECT + " WHERE i.id=?", (item_id,))
        if not row:
            raise DomainError("情报条目不存在", 404)
        return self._item(row)

    def open_item(self, item_id: str, *, full_text: bool = False) -> dict:
        item = self.get_item(item_id)
        self.db.execute("UPDATE feed_items SET read_at=COALESCE(read_at,?),updated_at=? WHERE id=?", (utcnow(), utcnow(), item_id))
        if full_text and not item["content"]:
            document = ingest_url(item["url"])
            anchors = [{"anchor": unit.anchor, "text": unit.text} for unit in document.units()]
            with self.db.transaction() as conn:
                conn.execute("UPDATE feed_items SET content=?,extractor=?,anchors_json=?,fetched_at=?,updated_at=? WHERE id=?",
                             (document.full_text, document.extractor, json.dumps(anchors, ensure_ascii=False), utcnow(), utcnow(), item_id))
                score_items(conn, [item_id])
            item = self.get_item(item_id)
        if not item.get("anchors"):
            document = IngestedDocument(title=item["title"], url=item["url"], platform="web", text=item["content"] or item["summary"])
            item["anchors"] = [{"anchor": unit.anchor, "text": unit.text} for unit in document.units()]
        item["read"] = True
        return item

    def mark_read(self, item_id: str, read: bool) -> dict:
        self.get_item(item_id)
        self.db.execute("UPDATE feed_items SET read_at=?,updated_at=? WHERE id=?", (utcnow() if read else None, utcnow(), item_id))
        return self.get_item(item_id)

    def distill_item(self, item_id: str, *, skill_id: str | None = None, prefix_instruction: str = "") -> dict:
        item = self.open_item(item_id, full_text=True)
        manager = UrlIngestionManager(self.service)
        if item["source_id"]:
            job = self.db.one("SELECT id FROM ingest_jobs WHERE source_id=? ORDER BY created_at DESC LIMIT 1", (item["source_id"],))
            if not job:
                raise DomainError("已关联原文但摄入任务丢失", 409)
            return manager.retry(job["id"], skill_id=skill_id, prefix_instruction=prefix_instruction)
        feed = self.get_feed(item["feed_id"])
        anchors = item.get("anchors", [])
        segments = []
        if anchors and all(re.fullmatch(r"\d{2}:\d{2}(?::\d{2})?", unit["anchor"]) for unit in anchors):
            for index, unit in enumerate(anchors):
                start = _seconds(unit["anchor"])
                end = _seconds(anchors[index + 1]["anchor"]) if index + 1 < len(anchors) else start + 1
                segments.append(TranscriptSegment(start, end, unit["text"]))
        document = IngestedDocument(title=item["title"], url=item["url"],
                                    platform=feed["kind"] if feed["kind"] in {"youtube", "podcast"} else "web",
                                    text=item["content"] or item["summary"],
                                    extractor=item.get("extractor") or "rss", segments=segments,
                                    media_url=item.get("media_url") or "")
        job = manager.ingest_document_sync(document, skill_id=skill_id or feed["default_skill_id"], prefix_instruction=prefix_instruction)
        if job.get("source_id"):
            self.db.execute("UPDATE feed_items SET source_id=?,updated_at=? WHERE id=?", (job["source_id"], utcnow(), item_id))
        return job

    def import_opml(self, raw: str) -> dict:
        if len(raw.encode()) > 2_000_000:
            raise DomainError("OPML 超过 2 MB 上限", 413)
        try:
            root = ElementTree.fromstring(raw)
        except ElementTree.ParseError as exc:
            raise DomainError("OPML XML 无效") from exc
        if root.tag.lower() != "opml":
            raise DomainError("文件不是 OPML")
        outlines = [node for node in root.iter("outline") if node.attrib.get("xmlUrl")][:500]
        added, skipped = 0, 0
        with self.db.transaction() as conn:
            for node in outlines:
                try:
                    url = classify_url(node.attrib["xmlUrl"]).url
                    if conn.execute("SELECT 1 FROM feeds WHERE url=?", (url,)).fetchone():
                        skipped += 1
                        continue
                    name = node.attrib.get("title") or node.attrib.get("text") or url
                    self._add_feed(conn, _id(), url, name, "", node.attrib.get("category", ""), "rss", None)
                    added += 1
                except DomainError:
                    skipped += 1
        return {"imported": added, "skipped": skipped, "status": "imported"}

    def export_opml(self) -> str:
        rows = self.list_feeds()
        outlines = "\n".join(f'      <outline text={quoteattr(row["channel_name"])} title={quoteattr(row["channel_name"])} type="rss" xmlUrl={quoteattr(row["url"])} category={quoteattr(row["category"])}/>' for row in rows)
        return f'<?xml version="1.0" encoding="UTF-8"?>\n<opml version="2.0"><head><title>{escape("Personal OS 情报源")}</title></head><body>\n{outlines}\n</body></opml>\n'
