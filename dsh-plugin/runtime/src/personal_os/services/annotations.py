from __future__ import annotations

from ..db import utcnow
from ..human_gate import audit, require_human
from .base import DomainError, _id


class AnnotationService:
    def __init__(self, db):
        self.db = db

    def list(self, source_id: str) -> list[dict]:
        return self.db.fetch("""SELECT a.*,g.timecode AS anchor FROM reader_annotations a
            JOIN sources s ON s.id=a.source_id AND s.deleted_at IS NULL
            LEFT JOIN segments g ON g.id=a.segment_id
            WHERE a.source_id=? ORDER BY a.created_at DESC,a.id""", (source_id,))

    def create(self, source_id: str, selected_text: str, note: str,
               segment_id: str | None = None, human_token: str = "") -> dict:
        actor = require_human(human_token, "保存精读划词笔记")
        selected_text, note = selected_text.strip(), note.strip()
        if not 1 <= len(selected_text) <= 500 or not 1 <= len(note) <= 4000:
            raise DomainError("划词原文最多 500 字，精读笔记为 1–4000 字")
        with self.db.transaction() as conn:
            payload = conn.execute("""SELECT p.raw_content FROM source_payloads p JOIN sources s ON s.id=p.source_id
                WHERE p.source_id=? AND s.deleted_at IS NULL""", (source_id,)).fetchone()
            if not payload or selected_text not in payload["raw_content"]:
                raise DomainError("划词内容必须逐字来自当前完整原文")
            if segment_id:
                segment = conn.execute("""SELECT content FROM current_segments WHERE id=? AND source_id=?""",
                                       (segment_id, source_id)).fetchone()
                if not segment or selected_text not in segment["content"]:
                    raise DomainError("划词锚点与当前切片不匹配")
            annotation_id = _id()
            conn.execute("""INSERT INTO reader_annotations(id,source_id,segment_id,selected_text,note,created_at)
                VALUES (?,?,?,?,?,?)""", (annotation_id, source_id, segment_id or None, selected_text, note, utcnow()))
            audit(conn, "create_reader_annotation", "reader_annotation", annotation_id, actor)
        return next(item for item in self.list(source_id) if item["id"] == annotation_id)

    def delete(self, annotation_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "删除精读划词笔记")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT id FROM reader_annotations WHERE id=?", (annotation_id,)).fetchone()
            if not row:
                raise DomainError("精读笔记不存在")
            conn.execute("DELETE FROM reader_annotations WHERE id=?", (annotation_id,))
            audit(conn, "delete_reader_annotation", "reader_annotation", annotation_id, actor)
        return {"deleted": annotation_id}
