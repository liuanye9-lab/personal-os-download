from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from typing import Callable, TYPE_CHECKING

from ..db import utcnow
from ..ingestors import IngestError, classify_url, ingest_url
from ..ingestors.models import IngestedDocument, TranscriptSegment
from ..observability import log_event
from .base import DomainError, _id
from .distillation import DocumentDistiller

if TYPE_CHECKING:
    from . import PersonalOS


def _seconds(anchor: str) -> float | None:
    parts = anchor.strip().split(":")
    if len(parts) not in {2, 3} or not all(part.isdigit() for part in parts):
        return None
    numbers = [int(part) for part in parts]
    if len(numbers) == 2:
        minutes, seconds = numbers
        return float(minutes * 60 + seconds) if seconds < 60 else None
    hours, minutes, seconds = numbers
    return float(hours * 3600 + minutes * 60 + seconds) if minutes < 60 and seconds < 60 else None


class UrlIngestionManager:
    _pool: ThreadPoolExecutor | None = None
    _pool_lock = Lock()

    def __init__(self, service: PersonalOS, background: Callable[[Callable[[], None]], None] | None = None):
        self.service = service
        self.background = background

    def submit(self, raw_url: str, skill_id: str | None = None, prefix_instruction: str = "",
               *, job_id: str | None = None) -> dict:
        dispatch = self.service._resolve_skill("qingcheng", skill_id, prefix_instruction)
        try:
            route = classify_url(raw_url)
        except IngestError as exc:
            raise DomainError(str(exc)) from exc
        if job_id is None:
            active = self.service.db.one(
                "SELECT id FROM ingest_jobs WHERE url=? AND status IN ('queued','extracting','distilling') ORDER BY created_at DESC LIMIT 1",
                (route.url,),
            )
            if active:
                return self.job(active["id"])
            job_id = _id()
        self.service.db.execute(
            """INSERT INTO ingest_jobs(id,url,platform,status,stage,progress,selected_skill_id,prefix_instruction)
               VALUES (?,?,?,'queued','等待后台解析',0,?,?)""",
            (job_id, route.url, route.platform, dispatch["id"], dispatch["prefix_instruction"]),
        )
        try:
            self._schedule(lambda: self.run(job_id))
        except Exception as exc:
            self._fail(job_id, f"BACKGROUND_SCHEDULE_FAILED：{exc}")
        return self.job(job_id)

    def resume_inbox_job(self, job_id: str) -> dict:
        """Resume the job owned by this listener after its predecessor exited."""
        self.service.db.execute(
            """UPDATE ingest_jobs SET status='queued',updated_at=?
               WHERE id=? AND status IN ('extracting','distilling','interrupted')""", (utcnow(), job_id),
        )
        self.run(job_id)
        return self.job(job_id)

    def ingest_sync(self, raw_url: str, skill_id: str | None = None, prefix_instruction: str = "") -> dict:
        original = self.background
        self.background = lambda work: work()
        try:
            created = self.submit(raw_url, skill_id, prefix_instruction)
            return self.job(created["id"])
        finally:
            self.background = original

    def ingest_document_sync(self, document: IngestedDocument, skill_id: str | None = None,
                             prefix_instruction: str = "") -> dict:
        """Capture an already extracted public document without downloading it twice."""
        dispatch = self.service._resolve_skill("qingcheng", skill_id, prefix_instruction)
        route = classify_url(document.url)
        job_id = _id()
        self.service.db.execute(
            """INSERT INTO ingest_jobs(id,url,platform,status,stage,progress,selected_skill_id,prefix_instruction)
               VALUES (?,?,?,'extracting','已复用阅读画布原文 · 无需重复下载',15,?,?)""",
            (job_id, route.url, route.platform, dispatch["id"], dispatch["prefix_instruction"]),
        )
        source_id = None
        try:
            with self.service.db.transaction() as conn:
                source = self.service.capture_ingested_document(document, conn=conn)
                conn.execute("UPDATE ingest_jobs SET source_id=?,warnings_json=?,progress=60,stage='完整原文已落盘',updated_at=? WHERE id=?",
                             (source["id"], json.dumps(document.warnings, ensure_ascii=False), utcnow(), job_id))
            source_id = source["id"]
            self.service._mirror_source(source_id, "feed preview original and anchors")
            self._distill(job_id, document, source_id)
        except Exception as exc:
            self._fail(job_id, str(exc), source_id)
        return self.job(job_id)

    def job(self, job_id: str) -> dict:
        row = self.service.db.one("SELECT * FROM ingest_jobs WHERE id=?", (job_id,))
        if not row:
            raise DomainError("链接解析任务不存在")
        row["warnings"] = json.loads(row.pop("warnings_json") or "[]")
        return row

    def run(self, job_id: str) -> None:
        with self.service.db.transaction() as conn:
            claimed = conn.execute("""UPDATE ingest_jobs SET status='extracting',stage='阶段 1 / 2 · 提取正文或本地转写',
                progress=MAX(progress,15),error=NULL,updated_at=? WHERE id=? AND status='queued'""", (utcnow(), job_id)).rowcount
        if not claimed:
            return
        job = self.job(job_id)
        source_id = job.get("source_id")
        try:
            document = self._saved_document(job) if source_id else None
            if document is None:
                document = ingest_url(job["url"])
                with self.service.db.transaction() as conn:
                    source = self.service.capture_ingested_document(document, conn=conn)
                    conn.execute("""UPDATE ingest_jobs SET source_id=?,warnings_json=?,progress=60,
                        stage='阶段 1 / 2 · 完整原文已落盘',updated_at=? WHERE id=?""",
                                 (source["id"], json.dumps(document.warnings, ensure_ascii=False), utcnow(), job_id))
                source_id = source["id"]
                self.service._mirror_source(source_id, "url ingestion complete original and anchors")
            else:
                self._update(job_id, stage="复用已落盘原文 · 不重新下载或转写", progress=60)
            self._distill(job_id, document, source_id)
        except Exception as exc:
            self._fail(job_id, str(exc), source_id)

    def retry(self, job_id: str, skill_id: str | None = None, prefix_instruction: str = "") -> dict:
        current = self.job(job_id)
        if not current["url"].startswith(("https://", "http://")):
            raise DomainError("本地文档请通过原文中的文档重跑入口续跑")
        if self._active_status(current):
            return current
        if skill_id:
            self.service._resolve_skill("qingcheng", skill_id, prefix_instruction)
        with self.service.db.transaction() as conn:
            saved = current.get("source_id")
            if saved and not conn.execute("SELECT 1 FROM sources WHERE id=? AND deleted_at IS NULL", (saved,)).fetchone():
                raise DomainError("原文已移入回收箱，请恢复后再重跑总结")
            selected = skill_id or current["selected_skill_id"]
            prefix = prefix_instruction.strip() if skill_id or prefix_instruction.strip() else current["prefix_instruction"]
            claimed = conn.execute("""UPDATE ingest_jobs SET status='queued',progress=?,error=NULL,completed_at=NULL,
                stage=?,selected_skill_id=?,prefix_instruction=?,updated_at=? WHERE id=? AND status IN ('failed','interrupted','ready')""",
                                   (60 if saved else 0, "等待复用原文重跑蒸馏" if saved else "等待重新提取原文",
                                    selected, prefix, utcnow(), job_id)).rowcount
        if not claimed:
            return self.job(job_id)
        try:
            self._schedule(lambda: self.run(job_id))
        except Exception as exc:
            self._fail(job_id, f"BACKGROUND_SCHEDULE_FAILED：{exc}", current.get("source_id"))
        return self.job(job_id)

    def recover_interrupted(self) -> int:
        """A process restart cannot leave an unretryable zombie behind."""
        with self.service.db.transaction() as conn:
            rows = conn.execute(
                """SELECT j.id,j.source_id FROM ingest_jobs j WHERE j.status IN ('queued','extracting','distilling')
                   AND NOT EXISTS (SELECT 1 FROM feishu_events f WHERE f.asset_id=j.id
                                   AND f.capture_type='link' AND f.state='ingesting')""").fetchall()
            for row in rows:
                self._mark_interrupted(conn, row["id"], row["source_id"])
        return len(rows)

    def interrupt_inbox_job(self, job_id: str) -> str | None:
        with self.service.db.transaction() as conn:
            row = conn.execute("SELECT status,source_id FROM ingest_jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                return None
            if self._active_status(dict(row)):
                self._mark_interrupted(conn, job_id, row["source_id"])
            return row["source_id"]

    @staticmethod
    def _mark_interrupted(conn, job_id: str, source_id: str | None) -> None:
        now = utcnow()
        conn.execute("""UPDATE ingest_jobs SET status='interrupted',progress=CASE WHEN source_id IS NULL THEN progress ELSE MAX(progress,60) END,
            stage='服务重启 · 可一键续跑',error='服务重启中断了任务；已落盘原文会保留并复用',completed_at=?,updated_at=? WHERE id=?""",
                     (now, now, job_id))
        if source_id:
            conn.execute("UPDATE source_payloads SET processing_state='failed',error=? WHERE source_id=? AND processing_state='processing'",
                         ("蒸馏被服务重启中断；可从原任务续跑", source_id))

    def _distill(self, job_id: str, document: IngestedDocument, source_id: str | None) -> None:
        if not source_id:
            raise DomainError("原文入库失败，无法开始蒸馏")
        self._update(job_id, source_id=source_id, status="distilling", stage="阶段 2 / 2 · 真实模型三层无损蒸馏", progress=75)
        self.service.db.execute("UPDATE source_payloads SET processing_state='processing',error=NULL,updated_at=? WHERE source_id=?",
                                (utcnow(), source_id))
        job = self.job(job_id)
        distillation, receipt = DocumentDistiller(self.service).generate(
            document, job.get("selected_skill_id"), job.get("prefix_instruction", ""),
        )
        self.service.save_ingested_distillation(source_id, distillation, receipt)
        self._update(job_id, status="ready", stage="三层总结已就绪", progress=100, completed_at=utcnow(), error=None)
        log_event("url_ingest_ready", job_id=job_id, source_id=source_id, platform=document.platform)

    def _saved_document(self, job: dict) -> IngestedDocument | None:
        source_id = job.get("source_id")
        if not source_id:
            return None
        source = self.service.db.one("SELECT title FROM sources WHERE id=? AND deleted_at IS NULL", (source_id,))
        payload = self.service.db.one("SELECT * FROM source_payloads WHERE source_id=?", (source_id,))
        if not source or not payload or not payload["raw_content"].strip():
            raise DomainError("已落盘原文不可用，未重新下载或生成总结")
        rows = self.service.db.fetch("SELECT timecode,content FROM current_segments WHERE source_id=? AND timecode NOT LIKE 'SEL:%' ORDER BY timecode", (source_id,))
        timed = [row for row in rows if _seconds(row["timecode"]) is not None]
        if timed and len(timed) == len(rows):
            segments = [TranscriptSegment(_seconds(row["timecode"]) or 0, None, row["content"]) for row in rows]
            text = ""
        else:
            segments, text = [], payload["raw_content"]
        try:
            warnings = json.loads(payload["extraction_warning"] or "[]")
        except json.JSONDecodeError:
            warnings = []
        return IngestedDocument(url=payload["source_url"] or job["url"], platform=payload["media_kind"] or job["platform"],
                                title=source["title"], text=text, segments=segments,
                                extractor=payload["extractor"] or "saved-original", warnings=warnings,
                                media_url=payload["media_url"] or "")

    @staticmethod
    def _active_status(row: dict) -> bool:
        return row.get("status") in {"queued", "extracting", "distilling"}

    def _schedule(self, work: Callable[[], None]) -> None:
        if self.background:
            self.background(work)
            return
        with self._pool_lock:
            if type(self)._pool is None:
                workers = max(1, min(4, int(os.environ.get("POS_INGEST_WORKERS", "2"))))
                type(self)._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="pos-ingest")
        type(self)._pool.submit(work)

    def _update(self, job_id: str, **values) -> None:
        if not values:
            return
        values["updated_at"] = utcnow()
        columns = ",".join(f"{key}=?" for key in values)
        self.service.db.execute(f"UPDATE ingest_jobs SET {columns} WHERE id=?", (*values.values(), job_id))

    def _fail(self, job_id: str, error: str, source_id: str | None = None) -> None:
        safe_error = (error or "未知解析失败")[:1800]
        self._update(job_id, source_id=source_id, status="failed", stage="解析失败 · 原文与错误状态已保留" if source_id else "解析失败",
                     error=safe_error, completed_at=utcnow())
        if source_id:
            self.service.db.execute("""UPDATE source_payloads SET processing_state='failed',error=? WHERE source_id=?
                AND EXISTS(SELECT 1 FROM sources WHERE id=? AND deleted_at IS NULL)""", (safe_error, source_id, source_id))
        log_event("url_ingest_failed", job_id=job_id, source_id=source_id)
