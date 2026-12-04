from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING

from .base import DomainError
from .brain_search import CATEGORY_SUBTREE, BrainSearch
from .conflicts import CognitiveConflictService

if TYPE_CHECKING:
    from . import PersonalOS

_ACTIVE_AXIOMS = "deleted_at IS NULL AND COALESCE(revoked,0)=0 AND kind IN ('verified','delta')"
_SECRET_LIKE = re.compile(
    r"(?ix)"
    r"\b(?:authorization|cookie|human[ _-]?token|app[ _-]?secret|api[ _-]?key|"
    r"access[ _-]?token|refresh[ _-]?token|verification[ _-]?token|password|secret)\s*[:=]"
    r"|\bbearer\s+\S+|https?://|\bauth\.json\b|-----BEGIN\s"
    r"|\b(?:sk-[A-Za-z0-9_-]{10,}|(?:gh[pousr]|github_pat|cli|mcpat)_[A-Za-z0-9_-]{8,}"
    r"|xox[baprs]-[A-Za-z0-9_-]{8,}|AKIA[A-Z0-9]{16}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b"
)
_TOKEN_SHAPE = re.compile(r"(?=[A-Za-z0-9_-]{32,})(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{32,}")
_IDENTIFIER = re.compile(r"[\w][\w .-]{0,159}")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,59}")
_SCENE = re.compile(r"[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*){0,5}", re.IGNORECASE)
_CONFLICT_FIELDS = ("axiom_id", "title", "created_at", "previous_statement", "previous_quote", "statement_quote", "explanation")


def _category_path(value: str) -> tuple[str, ...]:
    return tuple(part.strip().casefold() for part in unicodedata.normalize("NFKC", value).split("/"))


def _public_skill_metadata(row: dict) -> bool:
    if any(not isinstance(row[key], str) for key in ("id", "name", "display_name", "scene", "version")):
        return False
    if not _IDENTIFIER.fullmatch(row["id"]) or not _IDENTIFIER.fullmatch(row["name"]):
        return False
    if not _VERSION.fullmatch(row["version"]) or not _SCENE.fullmatch(row["scene"]) or len(row["scene"]) > 80:
        return False
    if not 1 <= len(row["display_name"]) <= 160 or not row["display_name"].isprintable():
        return False
    for value in row.values():
        if value and (_SECRET_LIKE.search(value) or _TOKEN_SHAPE.search(value)):
            return False
    return True


class PersonalBrain:
    def __init__(self, service: PersonalOS):
        self.service = service
        self.db = service.db

    def _category_id(self, value: str) -> str | None:
        key = value.strip()
        categories = self.service.list_categories()
        if any(item["id"] == key for item in categories):
            return key
        matches = [item["id"] for item in categories if _category_path(item["path"]) == _category_path(key)]
        if len(matches) > 1:
            raise DomainError("分类路径不唯一，请使用分类 ID")
        return matches[0] if matches else None

    def search(self, query: str, category: str | None = None, limit: int = 12) -> list[dict]:
        text = query.strip()
        if not text:
            return []
        if len(text) > 1500:
            raise DomainError("检索词不能超过 1500 个字符")
        if category is not None:
            category = self._category_id(category)
            if category is None:
                return []
        return BrainSearch(self.db).find(text, category_id=category, limit=limit)

    def skills(self, scene: str | None = None) -> list[dict]:
        scoped = "AND bound_ui_action=?" if scene is not None else ""
        rows = self.db.fetch(
            f"""SELECT id,name,COALESCE(NULLIF(display_name,''),name) display_name,version,
                       bound_ui_action scene,bound_emp employee_id
                FROM skills_registry WHERE enabled=1 AND is_current=1 AND deleted_at IS NULL {scoped}
                ORDER BY display_name COLLATE NOCASE,id""",
            (scene.strip(),) if scene is not None else (),
        )
        return [row for row in rows if _public_skill_metadata(row)]

    def axioms(self, category_id: str | None = None) -> list[dict]:
        if category_id is not None:
            category_id = self._category_id(category_id)
            if category_id is None:
                return []
        category_sql = CATEGORY_SUBTREE if category_id is not None else ""
        scope = "AND category_id IN (SELECT id FROM category_subtree)" if category_id is not None else ""
        return self.db.fetch(
            category_sql + f"""SELECT id,label,axiom,kind,failure_boundary,created_at,category_id
                               FROM cognitive_nodes WHERE {_ACTIVE_AXIOMS} {scope}
                               ORDER BY datetime(created_at) DESC,id""",
            (category_id,) if category_id is not None else (),
        )

    def conflicts(self, statement: str) -> dict:
        evaluated = CognitiveConflictService(self.db).evaluate(statement, include_review_tokens=False)
        result = {key: evaluated[key] for key in ("status", "candidate_count", "reason", "error", "provider", "model") if key in evaluated}
        result["conflicts"] = [{key: match[key] for key in _CONFLICT_FIELDS} for match in evaluated["conflicts"]]
        return result
