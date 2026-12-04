from __future__ import annotations

from ..human_gate import audit, require_human
from .base import DomainError, _id


class TaxonomyService:
    """User-owned tree categories; model output can only suggest a path."""

    def list_categories(self) -> list[dict]:
        rows = self.db.fetch("SELECT * FROM categories ORDER BY sort_order,name")
        by_id = {row["id"]: dict(row) for row in rows}
        def depth(row: dict) -> int:
            level, parent = 1, row.get("parent_id")
            seen = {row["id"]}
            while parent and parent in by_id and parent not in seen:
                seen.add(parent); level += 1; parent = by_id[parent].get("parent_id")
            return level
        def path(row: dict) -> str:
            names, current, seen = [row["name"]], row, {row["id"]}
            while current.get("parent_id") in by_id and current["parent_id"] not in seen:
                current = by_id[current["parent_id"]]; seen.add(current["id"]); names.append(current["name"])
            return " / ".join(reversed(names))
        return [{**row, "depth": depth(row), "path": path(row)} for row in rows]

    def save_category(self, data: dict, human_token: str = "") -> dict:
        actor = require_human(human_token, "新建或编辑分类")
        name = str(data.get("name", "")).strip()
        if not name:
            raise DomainError("分类名称不能为空")
        category_id, parent_id = data.get("id") or _id(), data.get("parent_id") or None
        rows = {row["id"]: row for row in self.db.fetch("SELECT id,parent_id FROM categories")}
        if parent_id and parent_id not in rows:
            raise DomainError("父分类不存在")
        depth, cursor, seen = 1, parent_id, {category_id}
        while cursor:
            if cursor in seen:
                raise DomainError("分类层级不能形成循环")
            seen.add(cursor); depth += 1; cursor = rows.get(cursor, {}).get("parent_id")
        if depth > 3:
            raise DomainError("分类最多支持 3 级")
        values = (parent_id, name, str(data.get("kind", "custom")), int(data.get("sort_order", 0)))
        with self.db.transaction() as conn:
            if data.get("id"):
                if category_id not in rows:
                    raise DomainError("待编辑分类不存在")
                conn.execute("UPDATE categories SET parent_id=?,name=?,kind=?,sort_order=? WHERE id=?", (*values, category_id))
                action = "update_category"
            else:
                conn.execute("INSERT INTO categories(id,parent_id,name,kind,sort_order) VALUES (?,?,?,?,?)", (category_id, *values))
                action = "create_category"
            audit(conn, action, "category", category_id, actor, {"parent_id": parent_id, "name": name})
        return next(row for row in self.list_categories() if row["id"] == category_id)

    def assign_category(self, entity_type: str, entity_id: str, category_id: str | None, human_token: str = "") -> dict:
        actor = require_human(human_token, "人工确认分类归档")
        tables = {"source": "sources", "cognitive_node": "cognitive_nodes", "guoxue_reflection": "guoxue_reflections"}
        table = tables.get(entity_type)
        if not table:
            raise DomainError("该实体不支持分类")
        if not self.db.one(f"SELECT id FROM {table} WHERE id=?", (entity_id,)):
            raise DomainError("待归档实体不存在")
        if category_id and not self.db.one("SELECT id FROM categories WHERE id=?", (category_id,)):
            raise DomainError("目标分类不存在")
        with self.db.transaction() as conn:
            conn.execute(f"UPDATE {table} SET category_id=? WHERE id=?", (category_id or None, entity_id))
            self.db.outbox(conn, entity_type, entity_id, "upsert", {"id": entity_id, "category_id": category_id or None})
            audit(conn, "assign_category", entity_type, entity_id, actor, {"category_id": category_id or None})
        return {"entity_type": entity_type, "entity_id": entity_id, "category_id": category_id or None}

    def _suggest_category_id(self, domain: str) -> str | None:
        text = domain.lower()
        if any(word in text for word in ("国学", "修身", "经典")):
            name = "修身与国学"
        elif "公众号" in text:
            name = "公众号拆解"
        elif any(word in text for word in ("商业", "增长", "营销")):
            name = "商业洞察"
        elif any(word in text for word in ("personal os", "产品", "事业")):
            name = "Personal OS"
        elif any(word in text for word in ("学习", "输出", "阅读")):
            name = "学习与输出"
        else:
            name = "底层认知"
        row = self.db.one("SELECT id FROM categories WHERE name=?", (name,))
        return row["id"] if row else None
