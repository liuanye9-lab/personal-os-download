from __future__ import annotations

from uuid import uuid4

from .db import Database, utcnow

_PENDING = "('processing','captured','ingesting','transcribing')"
_KIND = "im.message.receive_v1"
MAX_ATTEMPTS = 3


class FeishuInbox:
    def __init__(self, db: Database):
        self.db = db

    def accept(self, event_id: str, message_id: str, capture_type: str, content: str) -> dict | None:
        now = utcnow()
        state = {"text": "processing", "link": "ingesting", "audio": "transcribing"}[capture_type]
        with self.db.transaction() as conn:
            inserted = conn.execute(
                """INSERT INTO feishu_events
                   (id,kind,state,created_at,updated_at,message_id,capture_type,capture_input,asset_id)
                   VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (event_id, _KIND, state, now, now, message_id or None, capture_type, content, str(uuid4())),
            ).rowcount
            return dict(conn.execute("SELECT * FROM feishu_events WHERE id=?", (event_id,)).fetchone()) if inserted else None

    def pending(self) -> list[dict]:
        return self.db.fetch(f"SELECT * FROM feishu_events WHERE kind=? AND state IN {_PENDING} ORDER BY created_at,id", (_KIND,))

    def begin(self, event_id: str) -> dict | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                f"SELECT * FROM feishu_events WHERE id=? AND state IN {_PENDING}", (event_id,),
            ).fetchone()
            if row is not None:
                if row["attempts"] < MAX_ATTEMPTS:
                    conn.execute("UPDATE feishu_events SET attempts=attempts+1,updated_at=? WHERE id=?", (utcnow(), event_id))
                return dict(row)
        return None

    def captured(self, event_id: str, source_id: str) -> None:
        self.db.execute("UPDATE feishu_events SET state='captured',source_id=?,updated_at=? WHERE id=?", (source_id, utcnow(), event_id))

    def finish(self, event_id: str, state: str, error: str | None = None,
               *, source_id: str | None = None, voice_draft_id: str | None = None) -> None:
        self.db.execute(
            """UPDATE feishu_events SET state=?,source_id=COALESCE(?,source_id),
               voice_draft_id=COALESCE(?,voice_draft_id),last_error=?,updated_at=?,
               capture_input=NULL,asset_attempt=NULL WHERE id=?""",
            (state, source_id, voice_draft_id, error, utcnow(), event_id),
        )

    def summary(self) -> dict[str, int]:
        row = self.db.one(
            f"""SELECT SUM(state IN {_PENDING}) AS pending,
                       SUM(state IN ('capture_failed','ingest_failed','voice_failed','process_failed',
                                     'reply_failed','recovery_unavailable','recovery_exhausted')) AS failed
                FROM feishu_events WHERE kind=?""", (_KIND,),
        )
        return {"pending": row["pending"] or 0, "failed": row["failed"] or 0}
