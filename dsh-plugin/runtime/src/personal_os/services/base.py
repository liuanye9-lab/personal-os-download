from __future__ import annotations

import json
import re
import uuid

from ..config import PROJECT_ROOT
from ..db import Database
from ..gitstore import GitStore
from ..human_gate import human_token as _issue_human_token, kill_switch_state
from ..sentinel import SentinelBridge


class DomainError(ValueError):
    """A caller-safe domain violation with an explicit HTTP status."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _id() -> str:
    return str(uuid.uuid4())


class BaseService:
    """Shared infrastructure and read-only projections for the domain mixins."""

    def __init__(self, db: Database | None = None):
        self.db = db or Database()
        self.store = GitStore()
        self.sentinel = SentinelBridge(self.db)

    def human_token(self) -> str:
        """Local human token for the owner's UI/TTY; never exposed by HTTP or MCP."""
        return _issue_human_token()

    def _resolve_skill(self, name: str, skill_id: str | None = None, prefix_instruction: str = "") -> dict:
        if len(prefix_instruction) > 4000:
            raise DomainError("本次前缀最多 4000 字符")
        if skill_id:
            row = self.db.one(
                "SELECT * FROM skills_registry WHERE id=? AND enabled=1 AND is_current=1 AND deleted_at IS NULL",
                (skill_id,),
            )
            if not row:
                raise DomainError("所选 Skill 不存在、已停用或不是当前版本")
        else:
            row = self.db.one(
                "SELECT * FROM skills_registry WHERE (skill_key=? OR (skill_key IS NULL AND name=?)) "
                "AND enabled=1 AND is_current=1 AND deleted_at IS NULL ORDER BY rowid DESC LIMIT 1",
                (name, name),
            )
        if skill_id:
            body, version = row["prompt_body"], row["version"]
        else:
            body, version = self._skill_prompt(name)
        prefix = prefix_instruction.strip()
        prompt = (f"本次前缀约束（仅本次生效）：\n{prefix}\n\n" if prefix else "") + body
        return {
            "id": row["id"] if row else None,
            "name": row["name"] if row else name,
            "display_name": (row["display_name"] or row["name"]) if row else name,
            "version": version,
            "employee_id": row["bound_emp"] if row else name,
            "prompt": prompt,
            "prefix_instruction": prefix,
        }

    def _skill_prompt(self, name: str) -> tuple[str, str]:
        row = self.db.one(
            "SELECT prompt_body,version FROM skills_registry WHERE (skill_key=? OR (skill_key IS NULL AND name=?)) "
            "AND enabled=1 AND is_current=1 AND deleted_at IS NULL ORDER BY rowid DESC LIMIT 1",
            (name, name),
        )
        if row:
            return row["prompt_body"], row["version"]
        path = PROJECT_ROOT / "skills" / name / "SKILL.md"
        return (path.read_text(encoding="utf-8") if path.exists() else ""), "builtin"

    @staticmethod
    def _model_json(text: str, owner: str) -> dict:
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
        start = cleaned.find("{")
        if start < 0:
            raise DomainError(f"{owner}模型未返回 JSON")
        try:
            data, _ = json.JSONDecoder().raw_decode(cleaned[start:])
        except (ValueError, TypeError) as exc:
            raise DomainError(f"{owner}模型返回了无效 JSON：{exc}") from exc
        if not isinstance(data, dict):
            raise DomainError(f"{owner}模型 JSON 顶层必须是对象")
        return data

    def status(self) -> dict:
        counts = {}
        for table in ("sources", "segments", "cognitive_nodes", "decisions", "agent_tasks", "skills_registry"):
            if table == "segments":
                counts[table] = self.db.one("SELECT COUNT(*) n FROM current_segments s JOIN sources src ON src.id=s.source_id WHERE src.deleted_at IS NULL")["n"]
            elif table in {"sources", "cognitive_nodes", "decisions", "skills_registry"}:
                counts[table] = self.db.one(f"SELECT COUNT(*) n FROM {table} WHERE deleted_at IS NULL")["n"]
            else:
                counts[table] = self.db.one(f"SELECT COUNT(*) n FROM {table}")["n"]
        counts["trash"] = self.db.one("SELECT COUNT(*) n FROM trash")["n"]
        return {
            "name": "Personal OS", "mode": "local", "database": self.db.check_permissions(), "counts": counts,
            "human_only": ["标红", "公理最终措辞", "决策拍板与复盘定性", "思维树划除/补全/分叉", "kill_switch"],
            "human_gate": "token_header", "kill_switch": kill_switch_state(self.db),
        }

    def _mirror_source(self, source_id: str, message: str) -> None:
        source = self.db.one("SELECT * FROM sources WHERE id=?", (source_id,))
        segments = self.db.fetch("SELECT * FROM current_segments WHERE source_id=? ORDER BY timecode", (source_id,))
        body = [f"# {source['title']}", "", "> AI 高亮仅为清澄参考，不是人工标红。", ""]
        for segment in segments:
            human = f" · 人工标红：{segment['keyword']}" if segment["marked_by_human"] else ""
            reference = f" · AI 高亮参考：{segment['ai_highlight_reason']}" if segment["ai_highlight"] else ""
            body.extend([f"## `{segment['timecode']}`{human}{reference}", "", segment["content"], ""])
        payload = self.db.one("SELECT raw_content FROM source_payloads WHERE source_id=?", (source_id,))
        if payload:
            body.extend(["## 完整原文", "", payload["raw_content"], ""])
        self.store.write("sources", source_id, source, "\n".join(body))
        self.store.snapshot(message)

    def _mirror_decision(self, decision_id: str, message: str) -> None:
        decision = self.get_decision(decision_id)
        evidence = "\n".join(f"- {e['evidence_type']}: {e['summary']}" for e in decision["evidences"])
        body = f"# {decision['question']}\n\n## 拍板\n\n{decision['conclusion']}\n\n## 事前预期\n\n{decision['blind_guess'] or ''}\n\n## 事前验尸\n\n{decision['premortem'] or ''}\n\n## 三锚点依据\n\n{evidence}"
        self.store.write("decisions", decision_id, decision, body)
        self.store.snapshot(message)
