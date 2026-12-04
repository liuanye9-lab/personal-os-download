from __future__ import annotations

import json
from typing import TYPE_CHECKING

from ..db import utcnow
from .base import DomainError
from .personal_brain import PersonalBrain

if TYPE_CHECKING:
    from . import PersonalOS

READ_ONLY_TOOLS = (
    "search_personal_brain", "decision_ammunition", "get_active_axioms_by_category", "read_personal_note",
)


def validate_tools(names: object, inputs: object) -> tuple[list[str], dict]:
    if not isinstance(names, list) or len(set(names)) != len(names):
        raise DomainError("步骤 tools 必须是不重复的只读工具数组")
    unknown = set(names) - set(READ_ONLY_TOOLS)
    if unknown:
        raise DomainError(f"工作流工具不在只读白名单：{'、'.join(sorted(unknown))}")
    if not isinstance(inputs, dict) or set(inputs) - {"category", "source_id"}:
        raise DomainError("tool_inputs 仅支持 category / source_id")
    clean = {key: value.strip() for key, value in inputs.items() if isinstance(value, str) and value.strip()}
    if len(clean) != len(inputs):
        raise DomainError("tool_inputs 的值必须是非空字符串")
    if "read_personal_note" in names and not clean.get("source_id"):
        raise DomainError("读取本地笔记必须显式指定 source_id")
    return names, clean


class WorkflowTools:
    """Server-mediated, template-declared read-only prefetch. The model receives receipts, not tool access."""

    def __init__(self, service: PersonalOS):
        self.service = service

    def run(self, step: dict, user_input: str) -> list[dict]:
        names = json.loads(step["tools_json"] or "[]")
        inputs = json.loads(step["tool_inputs_json"] or "{}")
        query = user_input.strip() or step["instruction"]
        receipts = []
        for name in names:
            result = self._call(name, query, inputs)
            receipts.append({
                "tool": name, "arguments": self._arguments(name, query, inputs), "result": result,
                "read_only": True, "status": "completed", "executed_at": utcnow(),
            })
        return receipts

    @staticmethod
    def _arguments(name: str, query: str, inputs: dict) -> dict:
        if name in {"search_personal_brain", "decision_ammunition"}:
            return {"query" if name == "search_personal_brain" else "question": query, "limit": 5} if name == "search_personal_brain" else {"question": query}
        if name == "get_active_axioms_by_category":
            return {"category_id": inputs.get("category")}
        return {"source_id": inputs["source_id"]}

    def _call(self, name: str, query: str, inputs: dict):
        brain = PersonalBrain(self.service)
        if name == "search_personal_brain":
            return brain.search(query, inputs.get("category"), 5)
        if name == "decision_ammunition":
            return self.service.decision_ammunition(query)
        if name == "get_active_axioms_by_category":
            return brain.axioms(inputs.get("category"))
        if name == "read_personal_note":
            row = self.service.db.one(
                """SELECT s.id,s.title,p.raw_content full_text,p.processing_state FROM sources s
                   JOIN source_payloads p ON p.source_id=s.id WHERE s.id=? AND s.deleted_at IS NULL""",
                (inputs["source_id"],),
            )
            if not row:
                raise DomainError("指定本地笔记不存在或已删除")
            return row
        raise DomainError("工作流工具不在只读白名单")
