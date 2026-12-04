from __future__ import annotations

import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import BinaryIO

from ..db import utcnow
from ..human_gate import audit, require_human
from ..ingestors.transcribe import transcribe_audio
from ..providers import ProviderError, ProviderRouter
from .base import DomainError, _id
from .voice import MAX_AUDIO_BYTES, _audio_header


class FeynmanService:
    """Human-gated three-sentence recall; AI may identify gaps but never revise the axiom."""

    def __init__(self, service):
        self.service = service
        self.db = service.db

    @staticmethod
    def _sentences(transcript: str) -> list[str]:
        return [part.strip() for part in re.split(r"(?<=[。！？!?])|\n+", transcript) if part.strip()]

    def submit(self, source_id: str, transcript: str, input_mode: str = "text", human_token: str = "") -> dict:
        actor = require_human(human_token, "费曼 30 秒重构复述")
        transcript = transcript.strip()
        if input_mode not in {"text", "voice"}:
            raise DomainError("费曼输入仅支持 text 或 voice")
        if not 12 <= len(transcript) <= 2000 or len(self._sentences(transcript)) != 3:
            raise DomainError("请盖住总结后，用恰好三句话、12–2000 字复述机制")
        source = self.db.one("""SELECT s.id,s.title,p.raw_content FROM sources s
            JOIN source_payloads p ON p.source_id=s.id WHERE s.id=? AND s.deleted_at IS NULL""", (source_id,))
        if not source or not source["raw_content"].strip():
            raise DomainError("费曼复述需要已保存的完整原文")
        prompt = self._prompt(source["title"], source["raw_content"][:100_000], transcript)
        attempt_id = _id()
        try:
            generated = ProviderRouter(self.db).generate("mingli", prompt, timeout=180)
            feedback = self._parse(generated["text"])
        except Exception as exc:
            self.db.execute("""INSERT INTO feynman_attempts(id,source_id,input_mode,transcript,status,error,created_at)
                VALUES (?,?,?,?,'failed',?,?)""", (attempt_id, source_id, input_mode, transcript, str(exc)[:1000], utcnow()))
            if isinstance(exc, ProviderError):
                raise
            raise ProviderError(f"明理费曼评审输出未通过校验：{exc}") from exc
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO feynman_attempts(id,source_id,input_mode,transcript,status,feedback_json,
                model_provider,model_name,created_at) VALUES (?,?,?,?,'completed',?,?,?,?)""",
                         (attempt_id, source_id, input_mode, transcript, json.dumps(feedback, ensure_ascii=False),
                          generated["provider"], generated["model"], utcnow()))
            conn.execute("""INSERT INTO skill_runs(id,skill_name,employee_id,entity_id,mode,provider,model,status,
                prompt_sha256,output_json) VALUES (?,?,'mingli',?,'model',?,?,'completed',?,?)""",
                         (_id(), "feynman_review", source_id, generated["provider"], generated["model"],
                          hashlib.sha256(prompt.encode()).hexdigest(), json.dumps(feedback, ensure_ascii=False)))
            audit(conn, "feynman_recall", "source", source_id, actor, {"attempt_id": attempt_id, "input_mode": input_mode})
        return {"id": attempt_id, "source_id": source_id, "input_mode": input_mode, "transcript": transcript,
                **feedback, "model_provider": generated["provider"], "model_name": generated["model"], "model_used": True}

    def latest(self, source_id: str) -> dict | None:
        row = self.db.one("""SELECT * FROM feynman_attempts WHERE source_id=? AND status='completed'
            ORDER BY created_at DESC,id DESC LIMIT 1""", (source_id,))
        if not row:
            return None
        return {**row, **json.loads(row.pop("feedback_json") or "{}"), "model_used": True}

    @staticmethod
    def transcribe(audio: BinaryIO, filename: str) -> str:
        suffix = Path(filename).suffix.lower()
        if suffix not in {".m4a", ".mp3", ".wav", ".webm", ".ogg", ".mp4"}:
            raise DomainError("费曼语音仅支持 M4A、MP3、WAV、WebM、OGG 或 MP4")
        with tempfile.TemporaryDirectory(prefix="personal-os-feynman-") as directory:
            path = Path(directory) / f"recall{suffix}"
            header = audio.read(12)
            if not _audio_header(header):
                raise DomainError("费曼语音内容为空或格式无效")
            size = len(header)
            with path.open("wb") as output:
                output.write(header)
                while chunk := audio.read(64 * 1024):
                    size += len(chunk)
                    if size > MAX_AUDIO_BYTES:
                        raise DomainError("费曼语音文件不能超过 25 MB")
                    output.write(chunk)
            segments = transcribe_audio(path, engine="mlx-whisper", max_seconds=30)
        transcript = "".join(segment.text.strip() for segment in segments if segment.text.strip())
        if not transcript:
            raise DomainError("本地 mlx-whisper 未识别出复述内容")
        return transcript

    @staticmethod
    def _prompt(title: str, original: str, transcript: str) -> str:
        return f"""你是 Personal OS 明理。用户已盖住 AI 总结，并用三句话费曼复述。只依据真实原文挑出逻辑跳步，不替用户重写结论或确认公理。
只输出 JSON：{{"overall":"一句整体评价","strengths":["复述中准确保留的机制"],"logic_gaps":[{{"claim":"用户复述中的原话或明确指代","gap":"与原文相比缺失或跳步的逻辑","question":"引导用户自行补全的一个问题"}}]}}。
logic_gaps 可为空，但不能为了挑错而挑错；不得虚构原文或用户没有说过的事实。
素材标题：{title}
真实原文：{original}
用户三句话复述：{transcript}"""

    @staticmethod
    def _parse(text: str) -> dict:
        from .base import BaseService
        data = BaseService._model_json(text, "明理费曼评审")
        overall = str(data.get("overall", "")).strip()
        strengths, gaps = data.get("strengths"), data.get("logic_gaps")
        if not overall or not isinstance(strengths, list) or not isinstance(gaps, list):
            raise DomainError("费曼评审缺少整体评价、优点或逻辑跳步")
        if any(not isinstance(item, str) or not item.strip() for item in strengths):
            raise DomainError("费曼评审优点格式无效")
        parsed = []
        for item in gaps:
            if not isinstance(item, dict) or any(not str(item.get(key, "")).strip() for key in ("claim", "gap", "question")):
                raise DomainError("每个逻辑跳步必须包含复述指代、缺口与追问")
            parsed.append({key: str(item[key]).strip() for key in ("claim", "gap", "question")})
        return {"overall": overall, "strengths": [item.strip() for item in strengths], "logic_gaps": parsed}
