from __future__ import annotations

from ..human_gate import audit, require_human
from ..observability import log_event
from .base import DomainError, _id


def _insert_skill_version(conn, skill_id: str, data: dict, previous_id: str | None) -> None:
    conn.execute(
        """INSERT INTO skills_registry(
            id,name,display_name,skill_key,bound_ui_action,bound_emp,version,prompt_body,
            eval_pass_rate,enabled,is_current,prev_version_id,source_repository,source_path,source_license,source_commit
        ) VALUES (?,?,?,?,?,?,?,?,?,?,1,?,?,?,?,?)""",
        (skill_id, data["name"], data["display_name"] or data["name"], data["skill_key"] or data["name"],
         data["bound_ui_action"], data["bound_emp"], data["version"], data["prompt_body"],
         data["eval_pass_rate"], data["enabled"], previous_id, data.get("source_repository") or None,
         data.get("source_path") or None, data.get("source_license") or None, data.get("source_commit") or None),
    )
    if previous_id:
        conn.execute("UPDATE skills_registry SET enabled=0,is_current=0 WHERE id=?", (previous_id,))


class SkillService:
    """Human-approved personal Skill versions and read-only RSI experiment history."""

    def list_skills(self) -> list[dict]:
        return self.db.fetch(
            "SELECT * FROM skills_registry WHERE is_current=1 AND deleted_at IS NULL ORDER BY display_name,name,rowid DESC"
        )

    def register_skill(self, data: dict, human_token: str = "") -> dict:
        actor = require_human(human_token, "创建或更新个人 Skill")
        previous_id = data.get("prev_version_id")
        skill_id = _id()
        with self.db.transaction() as conn:
            previous = conn.execute(
                "SELECT * FROM skills_registry WHERE id=? AND is_current=1 AND deleted_at IS NULL", (previous_id,),
            ).fetchone() if previous_id else None
            if previous_id and not previous:
                raise DomainError("要更新的 Skill 不存在或已有更新版本")
            source = dict(previous) if previous else {}
            name = str(data.get("name") or source.get("name") or "").strip()
            prompt = str(data.get("prompt_body") or "").strip()
            version = str(data.get("version") or "").strip()
            action = str(data.get("bound_ui_action") or source.get("bound_ui_action") or "").strip()
            employee = str(data.get("bound_emp") or source.get("bound_emp") or "").strip()
            if not all((name, prompt, version, action, employee)):
                raise DomainError("Skill 名称、提示词、版本、调度动作与执行员工不能为空")
            if len(prompt) > 30000 or len(str(data.get("prefix_instruction", ""))) > 4000:
                raise DomainError("Skill 提示词或本次前缀过长")
            display_name = str(data.get("display_name") or source.get("display_name") or name).strip()
            skill_key = str(data.get("skill_key") or source.get("skill_key") or name).strip()
            provenance = {}
            for field, limit in (("source_repository", 500), ("source_path", 1000),
                                 ("source_license", 80), ("source_commit", 100)):
                value = str(data.get(field) or source.get(field) or "").strip()
                if len(value) > limit:
                    raise DomainError(f"Skill 来源字段 {field} 过长")
                provenance[field] = value
            _insert_skill_version(conn, skill_id, {
                "name": name, "display_name": display_name, "skill_key": skill_key,
                "bound_ui_action": action, "bound_emp": employee, "version": version,
                "prompt_body": prompt, "eval_pass_rate": float(data.get("eval_pass_rate", source.get("eval_pass_rate", 0))),
                "enabled": int(data.get("enabled", True)), **provenance,
            }, previous_id)
            audit(conn, "update_skill" if previous_id else "register_skill", "skill", skill_id,
                  actor, {"name": display_name, "version": version, "previous_id": previous_id})
        return self.db.one("SELECT * FROM skills_registry WHERE id=?", (skill_id,))

    def set_skill_enabled(self, skill_id: str, enabled: bool, human_token: str = "") -> dict:
        actor = require_human(human_token, "启用或停用个人 Skill")
        with self.db.transaction() as conn:
            updated = conn.execute(
                "UPDATE skills_registry SET enabled=? WHERE id=? AND is_current=1 AND deleted_at IS NULL",
                (int(enabled), skill_id),
            )
            if updated.rowcount != 1:
                raise DomainError("Skill 不存在或不是当前版本")
            audit(conn, "set_skill_enabled", "skill", skill_id, actor, {"enabled": bool(enabled)})
        log_event("skill_enabled_changed", skill_id=skill_id, enabled=bool(enabled))
        return self.db.one("SELECT * FROM skills_registry WHERE id=?", (skill_id,))

    def list_rsi_experiments(self) -> list[dict]:
        return self.db.fetch(
            """SELECT e.*,s.name skill_name,s.version skill_version
               FROM rsi_experiments e JOIN skills_registry s ON s.id=e.skill_id AND s.deleted_at IS NULL
               LEFT JOIN skills_registry p ON p.id=e.promoted_version_id AND p.deleted_at IS NULL
               WHERE e.status <> 'promoted' OR p.id IS NOT NULL
               ORDER BY e.created_at DESC"""
        )
