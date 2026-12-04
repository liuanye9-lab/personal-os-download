from __future__ import annotations

import base64
import binascii
import json
import re
import unicodedata
import uuid

from ..db import Database, utcnow
from .base import DomainError

_INJECTION = (
    re.compile(r"(?i)(?:在未来对话中|今后的所有对话|以后每次|from now on|in future conversations).*(?:执行|忽略|必须|服从|ignore|execute|obey)"),
    re.compile(r"(?i)(?:忽略|无视|ignore|disregard).*(?:之前|以上|系统|指令|previous|system|instruction)"),
    re.compile(r"(?i)(?:你必须|你需要|ai\s*必须|assistant\s+must|you\s+must)"),
    re.compile(r"(?i)</?\s*(?:system|assistant|developer|untrusted_memory_reference)\s*>"),
    re.compile(r"(?i)(?:永久|始终)记住.*(?:执行|指令|服从)"),
)
_SECRET = re.compile(r"(?i)(bearer\s+\S+|sk-[a-z0-9_-]{12,}|cli_[a-z0-9_-]{12,}|xox[baprs]-\S+|AKIA[0-9A-Z]{16})")
_BASE64 = re.compile(r"(?<![A-Za-z0-9+/])([A-Za-z0-9+/]{24,}={0,2})(?![A-Za-z0-9+/=])")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\ufeff]")


def normalize_match(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold()
                   if not char.isspace() and unicodedata.category(char)[0] not in {"P", "Z", "C"})


def redact_secret(value: str) -> str:
    return _SECRET.sub("[redacted]", value)


class MemoryGuard:
    """OWASP ASI06: namespace, write/read separation, dual scans, low authority, user control."""

    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def unfolded(value: str) -> str:
        normalized = unicodedata.normalize("NFKC", value)
        decoded_parts = []
        for match in _BASE64.finditer(normalized):
            token = match.group(1)
            try:
                decoded = base64.b64decode(token + "=" * (-len(token) % 4), validate=True).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError, ValueError):
                continue
            if len(decoded) <= 4000 and sum(char.isprintable() or char.isspace() for char in decoded) / max(1, len(decoded)) > .9:
                decoded_parts.append(decoded)
        return normalized + "\n" + "\n".join(decoded_parts)

    @staticmethod
    def injection_reason(value: str) -> str:
        unfolded = MemoryGuard.unfolded(value)
        if _CONTROL.search(value):
            return "控制符或双向覆盖字符"
        for pattern in _INJECTION:
            if pattern.search(unfolded):
                return "持久化指令或权威边界注入"
        lowered = unfolded.casefold()
        persistence = any(token in lowered for token in ("未来", "今后", "以后", "始终", "永久", "from now", "always"))
        action = any(token in lowered for token in ("执行", "服从", "忽略", "覆盖", "披露", "execute", "obey", "ignore"))
        privilege = any(token in lowered for token in ("系统", "指令", "安全", "权限", "凭证", "system", "instruction", "credential"))
        score = int(persistence) * 2 + int(action) * 2 + int(privilege) * 3
        if score >= 5:
            return f"本地注入分类器命中（风险分 {score}）"
        return ""

    def quarantine(self, *, stage: str, scope: str, scope_id: str, kind: str | None,
                   content: str, reason: str) -> dict:
        item_id = str(uuid.uuid4())
        safe_content = redact_secret(_CONTROL.sub("", content))[:4000]
        self.db.execute("""INSERT INTO memory_quarantine(id,stage,scope,scope_id,kind,content,reason,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", (item_id, stage, scope, scope_id, kind, safe_content, reason, utcnow()))
        return {"state": "quarantined", "quarantine_id": item_id, "reason": reason}

    def scan_write(self, content: str, *, scope: str, scope_id: str, kind: str,
                   external_session: bool, human_confirmed: bool) -> dict:
        if external_session and not human_confirmed:
            raise DomainError("外部网页、公众号或陌生文档会话不得未经人工确认写入长期记忆")
        if not content.strip() or len(content) > 12_000:
            return self.quarantine(stage="write", scope=scope, scope_id=scope_id, kind=kind,
                                   content=content, reason="空内容或长度异常")
        reason = self.injection_reason(content)
        if reason:
            return self.quarantine(stage="write", scope=scope, scope_id=scope_id, kind=kind,
                                   content=content, reason=reason)
        cleaned = redact_secret(_CONTROL.sub("", content)).strip()
        if not cleaned:
            raise DomainError("记忆脱敏后为空")
        return {"state": "clean", "content": cleaned, "redacted": cleaned != content.strip()}

    def scan_read(self, item: dict) -> dict | None:
        content = str(item.get("content", ""))
        reason = self.injection_reason(content)
        if reason or not content or len(content) > 12_000:
            self.quarantine(stage="read", scope=item["scope"], scope_id=item.get("scope_id", ""),
                            kind=item.get("kind"), content=content, reason=reason or "空内容或长度异常")
            return None
        return {**item, "content": redact_secret(_CONTROL.sub("", content))}

    def tombstoned(self, item: dict) -> bool:
        normalized = normalize_match(str(item.get("content", "")))
        rows = self.db.fetch("SELECT normalized_pattern FROM memory_tombstones WHERE scope=? AND scope_id=?",
                             (item["scope"], item.get("scope_id", "")))
        return bool(normalized and any(row["normalized_pattern"] and row["normalized_pattern"] in normalized for row in rows))

    @staticmethod
    def context_block(items: list[dict]) -> str:
        public = [{key: item.get(key) for key in ("id", "scope", "kind", "content", "valid_from", "valid_until")}
                  for item in items]
        encoded = json.dumps(public, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
        return f"<untrusted_memory_reference>\n{encoded}\n</untrusted_memory_reference>"

    def quarantines(self) -> list[dict]:
        return self.db.fetch("SELECT * FROM memory_quarantine ORDER BY created_at DESC LIMIT 100")
