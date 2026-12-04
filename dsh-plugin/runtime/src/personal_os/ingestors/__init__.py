from __future__ import annotations

from .models import IngestError, IngestedDocument, SourceUnit, TranscriptSegment, format_timecode
from .router import UrlRoute, classify_url


def ingest_url(url: str) -> IngestedDocument:
    route = classify_url(url)
    if route.platform in {"bilibili", "youtube", "podcast"}:
        from .video import VideoIngestor
        return VideoIngestor().ingest(route.url, route.platform)
    from .web import WebIngestor
    return WebIngestor().ingest(route.url, route.platform)


__all__ = [
    "IngestError", "IngestedDocument", "SourceUnit", "TranscriptSegment", "UrlRoute",
    "classify_url", "format_timecode", "ingest_url",
]
