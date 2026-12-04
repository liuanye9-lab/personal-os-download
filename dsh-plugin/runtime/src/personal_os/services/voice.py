from __future__ import annotations

import hashlib
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Callable

from ..db import utcnow
from ..human_gate import audit, require_human
from ..ingestors.models import IngestError
from ..ingestors.transcribe import transcribe_audio
from ..observability import log_event
from ..providers import ProviderRouter
from .base import DomainError, _id

if TYPE_CHECKING:
    from . import PersonalOS

MAX_AUDIO_BYTES = 25 * 1024 * 1024
_AUDIO_SUFFIXES = {".aac", ".amr", ".flac", ".m4a", ".mp3", ".mp4", ".oga", ".ogg", ".opus", ".wav", ".webm"}
_CANDIDATE_KINDS = {"note", "drill_candidate", "task_draft"}


def _audio_header(header: bytes) -> bool:
    return (
        header.startswith((b"#!AMR", b"fLaC", b"ID3", b"OggS", b"\x1a\x45\xdf\xa3"))
        or (header.startswith(b"RIFF") and header[8:12] == b"WAVE")
        or header[4:8] == b"ftyp"
        or (len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0)
    )


class VoiceService:
    def __init__(self, service: PersonalOS):
        self.service = service
        self.db = service.db

    def ingest(self, audio: BinaryIO, filename: str, channel: str, skill_id: str | None = None,
               prefix_instruction: str = "", *, draft_id: str | None = None) -> dict:
        saved = self.resume_inbox_draft(draft_id) if draft_id else None
        if saved:
            return saved
        if channel not in {"web", "capsule", "feishu"}:
            raise DomainError("语音来源仅支持 Web、灵动胶囊或飞书")
        suffix = Path(filename).suffix.lower()
        if suffix not in _AUDIO_SUFFIXES:
            raise DomainError("请选择受支持的音频文件，例如 M4A、WAV、MP3、OGG 或 WebM")
        with tempfile.TemporaryDirectory(prefix="personal-os-voice-") as directory:
            path = Path(directory) / f"voice{suffix}"
            header = audio.read(12)
            if not _audio_header(header):
                raise DomainError("音频内容为空或格式无效")
            size = len(header)
            with path.open("wb") as output:
                output.write(header)
                while chunk := audio.read(64 * 1024):
                    size += len(chunk)
                    if size > MAX_AUDIO_BYTES:
                        raise DomainError("语音文件不能超过 25 MB")
                    output.write(chunk)
            draft_id = draft_id or _id()
            if not self.db.one("SELECT id FROM voice_drafts WHERE id=?", (draft_id,)):
                dispatch = self.service._resolve_skill("qingcheng", skill_id, prefix_instruction) if skill_id or prefix_instruction.strip() else {"id": None, "prefix_instruction": ""}
                self.db.execute(
                    """INSERT INTO voice_drafts(id,channel,status,created_at,selected_skill_id,prefix_instruction)
                       VALUES (?,?,'processing',?,?,?)""",
                    (draft_id, channel, utcnow(), dispatch["id"], dispatch["prefix_instruction"]),
                )
            self._prepare(draft_id, lambda: self._transcribe(path))
        return self.get(draft_id)

    def resume_inbox_draft(self, draft_id: str) -> dict | None:
        saved = self.db.one("SELECT status,transcript FROM voice_drafts WHERE id=?", (draft_id,))
        if saved is None:
            return None
        if saved["status"] == "processing":
            if not saved["transcript"]:
                return None
            self._prepare(draft_id, lambda: saved["transcript"])
        return self.get(draft_id)

    @staticmethod
    def _transcribe(path: Path) -> str:
        segments = transcribe_audio(path, engine="mlx-whisper", max_seconds=120)
        return "\n".join(segment.text.strip() for segment in segments if segment.text.strip())

    def _prepare(self, draft_id: str, read_transcript: Callable[[], str]) -> None:
        try:
            transcript = read_transcript()
            if not transcript:
                raise DomainError("本地 ASR 未识别出文字")
            self.db.execute("UPDATE voice_drafts SET transcript=? WHERE id=?", (transcript, draft_id))
            employees = {row["id"]: row["name"] for row in self.db.fetch("SELECT id,name FROM employees")}
            available = "、".join(f"{employee_id}（{name}）" for employee_id, name in employees.items())
            saved = self.db.one("SELECT selected_skill_id,prefix_instruction FROM voice_drafts WHERE id=?", (draft_id,))
            custom = bool(saved["selected_skill_id"] or saved["prefix_instruction"].strip())
            dispatch = self.service._resolve_skill("qingcheng", saved["selected_skill_id"], saved["prefix_instruction"]) if custom else None
            constraints = f"""\n以下是用户选择的个人 Skill 与前缀约束；候选 JSON 格式与安全规则始终优先：
{dispatch['prompt'] if dispatch else ''}
{dispatch['prefix_instruction'] if dispatch else ''}
""" if custom else ""
            prompt = f"""你是 Personal OS 的语音分流助手。将下方语音转写作为素材，只返回候选建议。{constraints}
不要调用工具、执行任务、标红或确认公理。不要编造内容，保留说话者原意。
只返回 JSON 对象，格式为 {{"candidates":[{{"kind":"note","title":"短标题","content":"正文"}}]}}。
提供 1–12 个候选，kind 只能是 note（灵感笔记）、drill_candidate（待剥离问题）或 task_draft（待办草稿）。
task_draft 另带 employee_id，从以下数字员工选择：{available}。不要为其他类型指定员工。
<语音转写>
{transcript}
</语音转写>"""
            result = ProviderRouter(self.db).generate(dispatch["employee_id"] if dispatch else "qingcheng", prompt, timeout=120)
            candidates = self._parse(result["text"], employees)
            with self.db.transaction() as conn:
                if dispatch:
                    conn.execute("""INSERT INTO skill_runs(id,skill_name,employee_id,entity_id,mode,provider,model,status,
                        prompt_sha256,output_json,skill_id,skill_version,prefix_instruction) VALUES (?,?,?,?,'model',?,?,?,?,?,?,?,?)""",
                        (_id(), dispatch["name"], dispatch["employee_id"], draft_id, result["provider"], result["model"],
                         "fallback" if result.get("fallback") else "completed", hashlib.sha256(prompt.encode()).hexdigest(),
                         json.dumps({"candidate_count": len(candidates)}), dispatch["id"], dispatch["version"], dispatch["prefix_instruction"]))
                conn.executemany(
                    """INSERT INTO voice_candidates(id,draft_id,position,kind,title,content,employee_id)
                       VALUES (?,?,?,?,?,?,?)""",
                    [(_id(), draft_id, index, *candidate) for index, candidate in enumerate(candidates)],
                )
                conn.execute("UPDATE voice_drafts SET status='ready' WHERE id=?", (draft_id,))
        except (IngestError, DomainError, OSError, RuntimeError) as error:
            message = str(error)[:600] if isinstance(error, (IngestError, DomainError)) else "真实模型分流失败，请检查模型连接和工作台状态"
            self.db.execute("UPDATE voice_drafts SET status='failed',error=? WHERE id=?", (message, draft_id))
            log_event("voice_draft_failed", draft_id=draft_id, error_type=type(error).__name__)

    def _parse(self, text: str, employees: dict[str, str]) -> list[tuple[str, str, str, str | None]]:
        items = self.service._model_json(text, "语音分流").get("candidates")
        if not isinstance(items, list) or not 1 <= len(items) <= 12:
            raise DomainError("语音分流必须提供 1–12 条候选")
        candidates = []
        for item in items:
            if not isinstance(item, dict):
                raise DomainError("语音候选必须是 JSON 对象")
            kind, title, content = (item.get(key) for key in ("kind", "title", "content"))
            if not isinstance(kind, str) or kind not in _CANDIDATE_KINDS:
                raise DomainError("语音候选类型无效")
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
                raise DomainError("语音候选标题应为 1–120 个字符")
            if not isinstance(content, str) or not 1 <= len(content.strip()) <= 12000:
                raise DomainError("语音候选正文应为 1–12000 个字符")
            employee_id = item.get("employee_id")
            if kind == "task_draft" and (not isinstance(employee_id, str) or employee_id not in employees):
                raise DomainError("语音任务候选必须指定现有数字员工")
            if kind != "task_draft" and employee_id is not None:
                raise DomainError("只有语音任务候选可指定数字员工")
            candidates.append((kind, title.strip(), content.strip(), employee_id))
        return candidates

    def get(self, draft_id: str) -> dict:
        draft = self.db.one("SELECT id,transcript,status,error FROM voice_drafts WHERE id=?", (draft_id,))
        if not draft:
            raise DomainError("语音草稿不存在")
        draft["candidates"] = []
        candidates = self.db.fetch(
            "SELECT id,kind,title,content,employee_id,confirmed_at FROM voice_candidates WHERE draft_id=? ORDER BY position",
            (draft_id,),
        )
        for item in candidates:
            confirmed_at = item.pop("confirmed_at")
            if not item["employee_id"]:
                del item["employee_id"]
            if confirmed_at:
                item["confirmed"] = True
            draft["candidates"].append(item)
        if draft["error"] is None:
            del draft["error"]
        return draft

    def list_pending(self) -> list[dict]:
        rows = self.db.fetch("SELECT id FROM voice_drafts WHERE status<>'confirmed' ORDER BY created_at DESC, id")
        return [self.get(row["id"]) for row in rows]

    def confirm(self, draft_id: str, candidate_ids: list[str], human_token: str) -> dict:
        actor = require_human(human_token, "确认语音分流候选")
        if not 1 <= len(candidate_ids) <= 12 or len(set(candidate_ids)) != len(candidate_ids):
            raise DomainError("请选择 1–12 条不同的语音候选")
        receipts = []
        new_source_ids = []
        with self.db.transaction() as conn:
            draft = conn.execute("SELECT status,channel,selected_skill_id,prefix_instruction FROM voice_drafts WHERE id=?", (draft_id,)).fetchone()
            if not draft or draft["status"] not in ("ready", "confirmed"):
                raise DomainError("语音草稿未准备好")
            rows = conn.execute("SELECT * FROM voice_candidates WHERE draft_id=?", (draft_id,)).fetchall()
            candidates = {row["id"]: row for row in rows}
            if any(candidate_id not in candidates for candidate_id in candidate_ids):
                raise DomainError("所选语音候选不属于当前草稿")
            for candidate_id in candidate_ids:
                item = candidates[candidate_id]
                source_id, task_id = item["source_id"], item["task_id"]
                if not item["confirmed_at"]:
                    if item["kind"] == "task_draft":
                        task_id = self._write_task(conn, item)
                    else:
                        source_id = self._write_source(conn, item, draft["channel"], draft["selected_skill_id"], draft["prefix_instruction"])
                        new_source_ids.append(source_id)
                    conn.execute(
                        "UPDATE voice_candidates SET confirmed_at=?,source_id=?,task_id=? WHERE id=?",
                        (utcnow(), source_id, task_id, candidate_id),
                    )
                    audit(conn, "confirm_voice_candidate", "voice_draft", draft_id, actor,
                          {"candidate_id": candidate_id, "kind": item["kind"], "source_id": source_id, "task_id": task_id})
                receipt = {"candidate_id": candidate_id, "kind": item["kind"]}
                if source_id:
                    receipt["source_id"] = source_id
                if task_id:
                    receipt["task_id"] = task_id
                receipts.append(receipt)
            conn.execute(
                """UPDATE voice_drafts SET status='confirmed' WHERE id=?
                   AND NOT EXISTS(SELECT 1 FROM voice_candidates WHERE draft_id=? AND confirmed_at IS NULL)""",
                (draft_id, draft_id),
            )
        for source_id in new_source_ids:
            try:
                self.service._mirror_source(source_id, "human confirm voice note")
            except (OSError, RuntimeError) as error:
                log_event("voice_source_mirror_failed", source_id=source_id, error_type=type(error).__name__)
        return {"id": draft_id, "confirmed": receipts}

    def _write_source(self, conn, candidate, channel: str, skill_id: str | None = None,
                      prefix_instruction: str = "") -> str:
        source_id = _id()
        today = datetime.now(timezone.utc).date().isoformat()
        quota = conn.execute(
            "SELECT count(*) FROM sources WHERE daily_quota_date=? AND state='todo' AND deleted_at IS NULL", (today,)
        ).fetchone()[0]
        state = "todo" if quota < 2 else "cold"
        domain = "待剥离" if candidate["kind"] == "drill_candidate" else "语音灵感"
        conn.execute(
            "INSERT INTO sources(id,title,domain,channel,state,daily_quota_date,cold_archived_at) VALUES (?,?,?,?,?,?,?)",
            (source_id, candidate["title"], domain, channel, state, today, utcnow() if state == "cold" else None),
        )
        conn.execute("""INSERT INTO source_payloads(source_id,raw_content,processing_state,selected_skill_id,prefix_instruction)
                        VALUES (?,?,'pending',?,?)""",
                     (source_id, candidate["content"], skill_id, prefix_instruction))
        self.db.outbox(conn, "source", source_id, "upsert",
                       {"id": source_id, "title": candidate["title"], "domain": domain, "state": state})
        return source_id

    @staticmethod
    def _write_task(conn, candidate) -> str:
        task_id = _id()
        conn.execute(
            """INSERT INTO agent_tasks(id,assigned_emp,execution_plane,status,idempotency_key,diff_snapshot)
               VALUES (?,?,'local','queued_for_local',?,?)""",
            (task_id, candidate["employee_id"], f"voice:{candidate['id']}", f"{candidate['title']}\n\n{candidate['content']}"),
        )
        return task_id
