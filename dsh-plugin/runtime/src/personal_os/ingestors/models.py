from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


class IngestError(RuntimeError):
    """A recoverable ingestion failure with a caller-safe explanation."""


def format_timecode(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


@dataclass(frozen=True)
class TranscriptSegment:
    start: float
    end: float | None
    text: str

    @property
    def anchor(self) -> str:
        return format_timecode(self.start)


@dataclass(frozen=True)
class SourceUnit:
    anchor: str
    text: str


@dataclass
class IngestedDocument:
    url: str
    platform: str
    title: str
    text: str
    segments: list[TranscriptSegment] = field(default_factory=list)
    extractor: str = ""
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    media_url: str = ""

    @property
    def full_text(self) -> str:
        if self.segments:
            return "\n".join(f"[{item.anchor}] {item.text}" for item in self.segments)
        return self.text

    def units(self) -> list[SourceUnit]:
        if self.segments:
            return [SourceUnit(item.anchor, item.text) for item in self.segments if item.text.strip()]
        blocks = [item.strip() for item in re.split(r"\n\s*\n", self.text) if item.strip()]
        if len(blocks) <= 1:
            blocks = [item.strip() for item in self.text.splitlines() if item.strip()]
        return [SourceUnit(f"P{index:03d}", text) for index, text in enumerate(blocks, 1)]

    def anchored_text(self) -> str:
        return "\n\n".join(f"【{unit.anchor}】{unit.text}" for unit in self.units())
