from __future__ import annotations

import json
from typing import Any


def _payload_fields(source: dict[str, Any], payload: dict[str, Any] | None) -> None:
    source["full_text"] = payload["raw_content"] if payload else ""
    source["suggested_domain"] = payload["suggested_domain"] if payload else None
    source["insight"] = payload["insight"] if payload else None
    source["processing_state"] = payload["processing_state"] if payload else "missing"
    source["processing_error"] = payload["error"] if payload else "素材原文缺失"
    source["model_provider"] = payload["model_provider"] if payload else None
    source["model_name"] = payload["model_name"] if payload else None
    source["source_url"] = payload["source_url"] if payload else None
    source["media_url"] = payload["media_url"] if payload else None
    source["media_kind"] = payload["media_kind"] if payload else None
    source["extractor"] = payload["extractor"] if payload else None
    try:
        source["extraction_warnings"] = json.loads(payload["extraction_warning"] or "[]") if payload else []
    except json.JSONDecodeError:
        source["extraction_warnings"] = []
    try:
        source["distillation"] = json.loads(payload["distillation_json"]) if payload and payload["distillation_json"] else None
    except json.JSONDecodeError:
        source["distillation"] = None


def list_source_page(db, *, source_id: str | None = None, limit: int | None = None, offset: int = 0) -> list[dict]:
    scope, params = (" AND id=?", [source_id]) if source_id is not None else ("", [])
    pagination = ""
    if limit is not None:
        pagination = " LIMIT ? OFFSET ?"
        params.extend([limit, max(0, offset)])
    sources = db.fetch(f"SELECT * FROM sources WHERE deleted_at IS NULL{scope} ORDER BY created_at DESC,id DESC{pagination}", tuple(params))
    ids = [source["id"] for source in sources]
    if not ids:
        return []
    segments_by: dict[str, list[dict]] = {item: [] for item in ids}
    payloads: dict[str, dict] = {}
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        marks = ",".join("?" for _ in batch)
        for segment in db.fetch(f"SELECT * FROM current_segments WHERE source_id IN ({marks}) ORDER BY source_id,timecode", tuple(batch)):
            segments_by[segment["source_id"]].append(segment)
        for payload in db.fetch(f"SELECT * FROM source_payloads WHERE source_id IN ({marks})", tuple(batch)):
            payloads[payload["source_id"]] = payload
    for source in sources:
        segments = segments_by[source["id"]]
        source["segments"] = segments
        source["highlights"] = [segment for segment in segments if segment["marked_by_human"]][:5]
        source["ai_references"] = [segment for segment in segments if segment["ai_highlight"]]
        _payload_fields(source, payloads.get(source["id"]))
    return sources
