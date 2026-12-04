from __future__ import annotations

import re
import sqlite3
import uuid
from typing import TYPE_CHECKING, Any

from .base import DomainError

if TYPE_CHECKING:
    from . import PersonalOS

_CAPTURE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


class LayFusionService:
    """A recoverable Personal OS working projection of an existing Lay capture.

    Lay remains the canonical capture owner. The deterministic source id and the
    original-content check make a lost HTTP response safe to reconcile without
    creating another source or overwriting a human-edited Personal OS note.
    """

    def __init__(self, service: PersonalOS):
        self.service = service
        self.db = service.db

    @staticmethod
    def _validated(payload: dict[str, Any]) -> tuple[str, str, str]:
        capture_id = str(payload.get("lay_capture_id", ""))
        title = str(payload.get("title", "")).strip()
        content = payload.get("content", "")
        if not _CAPTURE_ID.fullmatch(capture_id):
            raise DomainError("Lay 捕获 ID 格式无效")
        if not title or len(title) > 200:
            raise DomainError("关联捕获标题必填且不超过 200 字")
        if not isinstance(content, str) or not content.strip() or len(content) > 200_000:
            raise DomainError("关联捕获正文必填且不超过 20 万字")
        return capture_id, title, content

    @staticmethod
    def source_id_for(capture_id: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, "lay-capture:" + capture_id))

    @staticmethod
    def reference_for(capture_id: str) -> str:
        return "lay-capture:" + capture_id

    def _row(self, capture_id: str) -> dict[str, Any] | None:
        return self.db.one("""SELECT s.id AS source_id,s.title,s.domain,s.channel,s.state,s.deleted_at,
            p.raw_content,p.processing_state,p.source_url FROM sources s
            JOIN source_payloads p ON p.source_id=s.id WHERE s.id=?""", (self.source_id_for(capture_id),))

    @staticmethod
    def _matches(row: dict[str, Any], capture_id: str, title: str, content: str) -> bool:
        return (row["source_url"] == LayFusionService.reference_for(capture_id)
                and row["title"] == title and row["domain"] == "胶囊快捕"
                and row["channel"] == "capsule" and row["raw_content"] == content)

    @staticmethod
    def _receipt(row: dict[str, Any], capture_id: str, *, idempotent: bool) -> dict[str, Any]:
        deleted = bool(row["deleted_at"])
        return {
            "lay_capture_id": capture_id,
            "source_id": row["source_id"],
            "state": row["state"],
            "processing_state": row["processing_state"],
            "deleted": deleted,
            "idempotent": idempotent,
            "receipt": "关联素材已删除，请人工处理" if deleted else "Personal OS 已保存并关联 Lay 捕获",
        }

    def get(self, capture_id: str) -> dict[str, Any] | None:
        if not _CAPTURE_ID.fullmatch(capture_id):
            raise DomainError("Lay 捕获 ID 格式无效")
        row = self._row(capture_id)
        if not row or row["source_url"] != self.reference_for(capture_id):
            return None
        return self._receipt(row, capture_id, idempotent=True)

    def capture(self, payload: dict[str, Any]) -> dict[str, Any]:
        capture_id, title, content = self._validated(payload)
        row = self._row(capture_id)
        if row:
            if row["deleted_at"] and row["source_url"] == self.reference_for(capture_id):
                raise DomainError("原 Personal OS 关联素材已删除，请人工处理")
            if self._matches(row, capture_id, title, content):
                return self._receipt(row, capture_id, idempotent=True)
            raise DomainError("同一 Lay 捕获的内容或标题已变化，不能覆盖现有 Personal OS 素材")
        try:
            created = self.service.capture_source(
                title, "胶囊快捕", "capsule", content, defer_segmentation=True,
                source_id=self.source_id_for(capture_id), source_url=self.reference_for(capture_id),
            )
        except sqlite3.IntegrityError:
            # A concurrent retry may commit between our read and insert. Read
            # the deterministic id back instead of replaying with a random id.
            row = self._row(capture_id)
            if row and not row["deleted_at"] and self._matches(row, capture_id, title, content):
                return self._receipt(row, capture_id, idempotent=True)
            raise DomainError("Lay 捕获关联发生冲突，请按关联 ID 核对后再处理")
        row = self._row(capture_id)
        if not row or not self._matches(row, capture_id, title, content):
            raise DomainError("Personal OS 关联回执不完整，请按 Lay 捕获 ID 核对")
        return {**self._receipt(row, capture_id, idempotent=False), "state": created["state"]}
