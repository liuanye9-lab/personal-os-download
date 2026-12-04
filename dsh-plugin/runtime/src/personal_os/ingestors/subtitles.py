from __future__ import annotations

import html
import json
import re
from typing import Any, Callable
from urllib.parse import urljoin

import httpx

from .models import IngestError, TranscriptSegment


_SENTENCE_END = re.compile(r"[。！？!?；;][\"'”’）)]*$|[.!?][\"'”’）)]*$")


def _join_caption_text(parts: list[str]) -> str:
    result = ""
    for raw in parts:
        text = raw.strip()
        if not text:
            continue
        separator = " " if result and result[-1].isascii() and result[-1].isalnum() and text[0].isascii() and text[0].isalnum() else ""
        result += separator + text
    return result


def merge_transcript_segments(segments: list[TranscriptSegment]) -> list[TranscriptSegment]:
    """Merge caption fragments into readable 30–60s / 180–300-character paragraphs."""
    merged: list[TranscriptSegment] = []
    pending: list[TranscriptSegment] = []
    for segment in sorted((item for item in segments if item.text.strip()), key=lambda item: item.start):
        pending.append(segment)
        text = _join_caption_text([item.text for item in pending])
        duration = max(0.0, (segment.end if segment.end is not None else segment.start) - pending[0].start)
        semantic_ready = bool(_SENTENCE_END.search(text)) and (duration >= 30 or len(text) >= 180)
        if not (semantic_ready or duration >= 60 or len(text) >= 300):
            continue
        merged.append(TranscriptSegment(pending[0].start, segment.end, text))
        pending = []
    if pending:
        merged.append(TranscriptSegment(
            pending[0].start, pending[-1].end,
            _join_caption_text([item.text for item in pending]),
        ))
    return merged
from .router import classify_url


def _seconds(value: str) -> float:
    parts = value.replace(",", ".").split(":")
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])


def parse_vtt(payload: str) -> list[TranscriptSegment]:
    lines = payload.replace("\r", "").split("\n")
    segments: list[TranscriptSegment] = []
    index = 0
    while index < len(lines):
        match = re.search(r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})\s+-->\s+(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})", lines[index])
        if not match:
            index += 1
            continue
        index += 1
        text_lines: list[str] = []
        while index < len(lines) and lines[index].strip():
            text_lines.append(lines[index])
            index += 1
        text = html.unescape(re.sub(r"<[^>]+>", "", " ".join(text_lines))).strip()
        if text:
            segments.append(TranscriptSegment(_seconds(match.group(1)), _seconds(match.group(2)), re.sub(r"\s+", " ", text)))
    return segments


def parse_json_subtitles(payload: str) -> list[TranscriptSegment]:
    data = json.loads(payload)
    if isinstance(data, dict) and isinstance(data.get("body"), list):
        return [TranscriptSegment(float(item.get("from", 0)), float(item.get("to", 0)), str(item.get("content", "")).strip())
                for item in data["body"] if str(item.get("content", "")).strip()]
    segments: list[TranscriptSegment] = []
    for event in data.get("events", []) if isinstance(data, dict) else []:
        text = "".join(str(part.get("utf8", "")) for part in event.get("segs", [])).replace("\n", " ").strip()
        if text:
            start = float(event.get("tStartMs", 0)) / 1000
            segments.append(TranscriptSegment(start, start + float(event.get("dDurationMs", 0)) / 1000, re.sub(r"\s+", " ", text)))
    return segments


def parse_subtitles(payload: str) -> list[TranscriptSegment]:
    stripped = payload.lstrip("\ufeff\x00 \t\r\n")
    return parse_json_subtitles(stripped) if stripped.startswith("{") else parse_vtt(stripped)


def _language_priority(language: str) -> tuple[int, str]:
    lowered = language.lower()
    priority = 0 if lowered.startswith(("zh", "cmn")) else 1 if lowered.startswith("en") else 2
    return priority, language


def select_subtitle(info: dict[str, Any]) -> tuple[str, str] | None:
    for field in ("subtitles", "automatic_captions"):
        tracks = info.get(field) or {}
        for language in sorted(tracks, key=_language_priority):
            formats = [item for item in tracks[language] if item.get("url") and item.get("ext") in {"json3", "json", "vtt"}]
            if formats:
                formats.sort(key=lambda item: {"json3": 0, "json": 1, "vtt": 2}.get(item["ext"], 9))
                return formats[0]["url"], formats[0]["ext"]
    return None


def extract_cc(info: dict[str, Any], opener: Callable[[str], str] | None = None) -> list[TranscriptSegment]:
    selected = select_subtitle(info)
    if not selected:
        return []
    url, _ = selected
    try:
        if opener:
            payload = opener(url)
        else:
            with httpx.Client(follow_redirects=False, timeout=30) as client:
                current = classify_url(url).url
                for redirect_count in range(6):
                    response = client.get(current)
                    if response.status_code not in {301, 302, 303, 307, 308}:
                        response.raise_for_status()
                        payload = response.text
                        break
                    if redirect_count == 5 or not response.headers.get("location"):
                        raise IngestError("CC_SUBTITLE_FAILED：字幕重定向次数过多或缺少目标地址")
                    current = classify_url(urljoin(current, response.headers["location"])).url
                else:
                    raise IngestError("CC_SUBTITLE_FAILED：字幕重定向未结束")
        return parse_subtitles(payload)
    except (httpx.HTTPError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise IngestError(f"CC_SUBTITLE_FAILED：字幕下载或解析失败：{exc}") from exc
