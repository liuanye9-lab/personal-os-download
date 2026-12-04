from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from time import monotonic
from typing import BinaryIO

from ..db import LOCAL_DOCUMENT_PATH_PREFIX, utcnow
from ..ingestors.documents import MAX_UPLOAD, UploadedDocument, extract_document, upload_format
from ..ingestors.models import IngestError, SourceUnit
from ..observability import log_event
from .base import DomainError, _id
from .distillation import DocumentDistiller, _original_quote_span
from .ingest import UrlIngestionManager

_DOCUMENT_BLOB = re.compile(r"document:([a-f0-9]{64}\.(?:pdf|epub|txt|markdown))\Z")
DISTILLATION_SECONDS = 1200


class DocumentIngestionManager(UrlIngestionManager):
    @property
    def _blob_dir(self) -> Path:
        return self.service.db.path.parent / ".document-originals"

    def _stash(self, file: BinaryIO, temporary: BinaryIO) -> str:
        digest = hashlib.sha256()
        total = 0
        while chunk := file.read(1024 * 1024):
            total += len(chunk)
            if total > MAX_UPLOAD:
                raise IngestError("上传文件超过 32 MiB，请分卷上传")
            digest.update(chunk)
            temporary.write(chunk)
        if not total:
            raise IngestError("上传文件为空")
        temporary.flush()
        os.fsync(temporary.fileno())
        return digest.hexdigest()

    def _dispatch(self, skill_id: str | None, prefix: str) -> dict:
        if len(prefix) > 4_000:
            raise DomainError("本次前缀最多 4000 字符")
        return self.service._resolve_skill("qingcheng", skill_id, prefix)

    def upload(self, file: BinaryIO, filename: str, skill_id: str | None, prefix: str) -> dict:
        dispatch = self._dispatch(skill_id, prefix)
        if self._blob_dir.is_symlink():
            raise DomainError("本地原件目录不可用")
        self._blob_dir.mkdir(mode=0o700, exist_ok=True)
        try:
            title, format = upload_format(filename)
            with tempfile.NamedTemporaryFile(dir=self._blob_dir) as temporary:
                temporary_path = Path(temporary.name)
                key = f"document:{self._stash(file, temporary)}.{format}"
                with self.service.db.transaction() as conn:
                    existing = self._latest(conn, "j.url", key)
                    if existing:
                        self._retain_blob(temporary_path, key)
                        job_id = self._reuse_or_create(conn, existing, dispatch)
                if existing:
                    return self._schedule_job(job_id)
                document = extract_document(temporary_path, title, format)
                source_id = _id()
                document.url = f"{LOCAL_DOCUMENT_PATH_PREFIX}{source_id}/original"
                with self.service.db.transaction() as conn:
                    existing = self._latest(conn, "j.url", key)
                    if existing:
                        self._retain_blob(temporary_path, key)
                        job_id = self._reuse_or_create(conn, existing, dispatch)
                    else:
                        created_blob = self._retain_blob(temporary_path, key)
                        try:
                            self.service.capture_ingested_document(document, source_id=source_id, conn=conn)
                            job_id = self._create(conn, key, format, source_id, document.warnings, dispatch)
                        except Exception:
                            if created_blob:
                                created_blob.unlink(missing_ok=True)
                            raise
                if not existing:
                    self._mirror(source_id, "local document extracted and anchored")
                return self._schedule_job(job_id)
        except IngestError as error:
            raise DomainError(str(error)) from error

    def retry(self, source_id: str, skill_id: str | None, prefix: str) -> dict:
        dispatch = self._dispatch(skill_id, prefix) if skill_id or prefix.strip() else None
        with self.service.db.transaction() as conn:
            existing = self._latest(conn, "j.source_id", source_id)
            if not existing:
                raise DomainError("本地文档不存在")
            if dispatch is None:
                dispatch = {"id": existing["selected_skill_id"], "prefix_instruction": existing["prefix_instruction"]}
            job_id = self._reuse_or_create(conn, existing, dispatch, retry_ready=True)
        return self._schedule_job(job_id)

    @staticmethod
    def _latest(conn, column: str, key: str):
        return conn.execute(
            f"""SELECT j.*,s.title FROM ingest_jobs j JOIN sources s ON s.id=j.source_id
                WHERE {column}=? AND j.url LIKE 'document:%' AND s.deleted_at IS NULL
                ORDER BY j.rowid DESC LIMIT 1""",
            (key,),
        ).fetchone()

    def _blob_path(self, key: str) -> Path:
        match = _DOCUMENT_BLOB.fullmatch(key)
        if not match:
            raise DomainError("本地原件记录无效")
        return self._blob_dir / match[1]

    def remove_unreferenced_originals(self, keys: list[str]) -> bool:
        complete = True
        with self.service.db.transaction() as conn:
            for key in keys:
                if conn.execute("SELECT 1 FROM ingest_jobs WHERE url=? AND source_id IS NOT NULL", (key,)).fetchone():
                    continue
                try:
                    self._blob_path(key).unlink(missing_ok=True)
                except (OSError, DomainError) as error:
                    complete = False
                    log_event("document_original_cleanup_failed", error_type=type(error).__name__)
        return complete

    def _retain_blob(self, temporary: Path, key: str) -> Path | None:
        blob = self._blob_path(key)
        if blob.is_symlink():
            raise DomainError("本地原件路径不可用")
        if blob.is_file():
            return None
        os.link(temporary, blob)
        return blob

    def original(self, source_id: str) -> tuple[Path, str, str] | None:
        conn = self.service.db.connect()
        try:
            row = self._latest(conn, "j.source_id", source_id)
        finally:
            conn.close()
        if row is None or self._blob_dir.is_symlink():
            return None
        blob = self._blob_path(row["url"])
        if blob.is_symlink() or not blob.is_file():
            return None
        extension = "md" if row["platform"] == "markdown" else row["platform"]
        return blob, f"{row['title']}.{extension}", row["platform"]

    def _reuse_or_create(self, conn, existing, dispatch: dict, retry_ready: bool = False) -> str:
        if existing["status"] == "queued":
            return existing["id"]
        if existing["status"] == "distilling":
            stale = conn.execute("SELECT julianday(?) < julianday('now','-30 minutes')", (existing["updated_at"],)).fetchone()[0]
            if not stale:
                return existing["id"]
            conn.execute(
                "UPDATE ingest_jobs SET status='failed',stage='上次模型任务中断',error='上次模型任务中断',completed_at=?,updated_at=? WHERE id=?",
                (utcnow(), utcnow(), existing["id"]),
            )
        same_skill = (
            existing["selected_skill_id"] == dispatch["id"]
            and existing["prefix_instruction"] == dispatch["prefix_instruction"]
        )
        if existing["status"] == "ready" and same_skill and not retry_ready:
            return existing["id"]
        conn.execute(
            "UPDATE source_payloads SET processing_state='processing',error=NULL,updated_at=? WHERE source_id=?",
            (utcnow(), existing["source_id"]),
        )
        return self._create(
            conn, existing["url"], existing["platform"], existing["source_id"],
            json.loads(existing["warnings_json"] or "[]"), dispatch,
        )

    @staticmethod
    def _create(conn, key: str, format: str, source_id: str, warnings: list[str], dispatch: dict) -> str:
        job_id = _id()
        conn.execute(
            """INSERT INTO ingest_jobs(id,url,platform,source_id,status,stage,progress,warnings_json,selected_skill_id,prefix_instruction)
               VALUES (?,?,?,?,'queued','原文已入库 · 等待后台蒸馏',40,?,?,?)""",
            (job_id, key, format, source_id, json.dumps(warnings, ensure_ascii=False),
             dispatch["id"], dispatch["prefix_instruction"]),
        )
        return job_id

    def _schedule_job(self, job_id: str) -> dict:
        receipt = self.job(job_id)
        if receipt["status"] == "queued":
            try:
                self._schedule(lambda: self.run(job_id))
            except Exception as error:
                self._fail(job_id, f"后台蒸馏调度失败：{error}", receipt["source_id"])
                return self.job(job_id)
        return receipt

    def _mirror(self, source_id: str, message: str) -> None:
        try:
            self.service._mirror_source(source_id, message)
        except Exception as error:
            log_event("document_mirror_failed", source_id=source_id, error_type=type(error).__name__)

    def _document(self, job: dict) -> UploadedDocument:
        source_id = job["source_id"]
        conn = self.service.db.connect()
        try:
            payload = conn.execute(
                """SELECT s.title,p.raw_content,p.source_url,p.extractor FROM sources s
                   JOIN source_payloads p ON p.source_id=s.id WHERE s.id=? AND s.deleted_at IS NULL""",
                (source_id,),
            ).fetchone()
            if not payload:
                raise DomainError("本地文档已移除")
            rows = conn.execute(
                "SELECT timecode,content FROM current_segments WHERE source_id=? AND timecode NOT LIKE 'SEL:%' ORDER BY timecode",
                (source_id,),
            ).fetchall()
        finally:
            conn.close()
        return UploadedDocument(
            payload["source_url"], job["platform"], payload["title"], payload["raw_content"],
            extractor=payload["extractor"], warnings=job["warnings"],
            anchored_units=[SourceUnit(row["timecode"], row["content"]) for row in rows],
        )

    def run(self, job_id: str) -> None:
        with self.service.db.transaction() as conn:
            claimed = conn.execute(
                """UPDATE ingest_jobs SET status='distilling',stage='正在按真实锚点分批蒸馏',progress=45,updated_at=?
                   WHERE id=? AND status='queued'""",
                (utcnow(), job_id),
            ).rowcount
        if not claimed:
            return
        job = self.job(job_id)
        try:
            document = self._document(job)
            distillation, receipt = self._distill(document, job)
            self.service.save_ingested_distillation(job["source_id"], distillation, receipt)
            self._update(job_id, status="ready", stage="三层总结已就绪", progress=100, completed_at=utcnow(), error=None)
            log_event("document_ingest_ready", job_id=job_id, source_id=job["source_id"])
        except Exception as error:
            self._fail(job_id, str(error), job["source_id"])

    def _distill(self, document: UploadedDocument, job: dict) -> tuple[dict, dict]:
        generator = DocumentDistiller(self.service)
        batches = list(document.batches())
        if not batches:
            raise DomainError("本地文档没有可蒸馏的锚点")
        result, receipt = {}, {}
        hashes, models = [], []
        ordered = {unit.anchor: index for index, unit in enumerate(document.units())}
        deadline = monotonic() + DISTILLATION_SECONDS
        for index, batch in enumerate(batches, 1):
            if monotonic() >= deadline:
                raise DomainError("分批蒸馏超时，完整原文和锚点已保留，可重新提交")
            self._update(job["id"], stage=f"正在蒸馏第 {index}/{len(batches)} 批", progress=45 + (index - 1) * 50 // len(batches))
            output, current = generator.generate(batch, job["selected_skill_id"], job["prefix_instruction"])
            hashes.append(current["prompt_sha256"])
            models.append({"provider": current.get("provider"), "model": current.get("model")})
            if not result:
                result = output
                receipt = dict(current)
            else:
                result["insights"].extend(output["insights"])
                result["skeleton"].extend(output["skeleton"])
        self._restore_quotes(document, result["insights"])
        result["insights"].sort(key=lambda item: item["evidence_range"]["start"])
        result["skeleton"].sort(key=lambda item: ordered[item["anchor"]])
        result["batches"] = [{"batch": index, **model} for index, model in enumerate(models, 1)]
        receipt["prompt_sha256"] = hashlib.sha256("\n".join(hashes).encode()).hexdigest()
        if len({(model["provider"], model["model"]) for model in models}) > 1:
            receipt["provider"] = "mixed"
            receipt["model"] = "multiple"
        return result, receipt

    @staticmethod
    def _restore_quotes(document: UploadedDocument, insights: list[dict]) -> None:
        original = document.full_text
        offsets: dict[str, tuple[int, int]] = {}
        cursor = 0
        for unit in document.units():
            start = original.find(unit.text, cursor)
            if start < 0:
                raise DomainError(f"本地文档无法回读锚点 {unit.anchor} 的逐字原文")
            cursor = start + len(unit.text)
            offsets[unit.anchor] = (start, cursor)
        following = dict(zip(offsets, list(offsets)[1:]))
        for insight in insights:
            anchor = insight["anchor"]
            start, end = offsets[anchor]
            next_anchor = following.get(anchor, anchor)
            next_start, window_end = offsets[next_anchor]
            evidence = insight["evidence"]
            quote_start = original.find(evidence, start, window_end)
            quote_end = quote_start + len(evidence)
            if quote_start < 0:
                span = _original_quote_span(evidence, original[start:window_end])
                if span is None:
                    raise DomainError(f"文档证据无法定位原文锚点 {anchor}")
                quote_start, quote_end = start + span[0], start + span[1]
            insight["anchor"] = next_anchor if quote_start >= end else anchor
            insight["evidence"] = original[quote_start:quote_end]
            # Offsets are half-open Unicode code points in the stored full text.
            insight["evidence_range"] = {
                "start": quote_start, "end": quote_end,
                "end_anchor": next_anchor if quote_end > next_start else anchor,
            }
