from __future__ import annotations

import json
from contextlib import closing

from .. import subscriptions
from ..db import Database, utcnow
from ..human_gate import audit, require_human
from ..products import is_standalone
from .base import DomainError, _id
from .workflow_tools import validate_tools


def bounded_text(value: str, label: str, minimum: int, maximum: int) -> str:
    stripped = value.strip()
    if not minimum <= len(stripped) <= maximum:
        raise DomainError(f"{label}长度须为 {minimum}–{maximum} 个字符")
    return stripped


def _current_skill(conn, skill_id: str):
    rows = conn.execute(
        """WITH RECURSIVE versions(id) AS (
               SELECT id FROM skills_registry WHERE id=? AND deleted_at IS NULL
               UNION
               SELECT s.id FROM skills_registry s JOIN versions v ON s.prev_version_id=v.id
               WHERE s.deleted_at IS NULL
           )
           SELECT s.id,s.name,s.version,s.prompt_body FROM skills_registry s JOIN versions v ON v.id=s.id
           WHERE s.enabled=1 AND s.is_current=1 LIMIT 2""",
        (skill_id,),
    ).fetchall()
    return rows[0] if len(rows) == 1 else None


def active_skill(conn, skill_id: str | None):
    if skill_id is None:
        return None
    row = _current_skill(conn, skill_id)
    if not row:
        raise DomainError("步骤 Skill 已停用、回收或找不到唯一的生效版本，请在模板中重新选择")
    return row


def snapshot_skill_valid(conn, skill_id):
    if not skill_id:
        return True
    row = conn.execute("SELECT enabled,is_current,deleted_at FROM skills_registry WHERE id=?", (skill_id,)).fetchone()
    return bool(row and row["deleted_at"] is None and (row["enabled"] or not row["is_current"]))


def template_view(row) -> dict:
    result = dict(row)
    result["steps"] = json.loads(result.pop("steps_json"))
    return result


BASELINES = (
    ("learning-loop", "高效学习闭环", "真实输入 → 机制提炼 → 反例复核 → 人工确认回流", (
        {"id": "ingest", "title": "提炼原始材料", "instruction": "只根据用户输入提炼机制、证据与待验证问题；不编造来源。", "employee_id": "qingcheng", "skill_id": None, "human_gate": False, "tools": ["search_personal_brain"]},
        {"id": "challenge", "title": "反例与边界复核", "instruction": "检查上一工位的交付物，给出反例、失效边界与下一步验证；不得引入无来源事实。", "employee_id": "mingli", "skill_id": None, "human_gate": True, "depends_on": ["ingest"]},
    )),
    ("product-build", "产品与软件构造闭环", "真实需求 → 可运行实现 → 独立审查 → 自动修订 → 人工验收", (
        {"id": "build", "title": "构造可验收实现", "instruction": "根据真实需求给出最小可运行实现、验证命令与已知边界，不宣称未执行的验证。", "employee_id": "luban", "skill_id": None, "human_gate": False, "tools": ["search_personal_brain"]},
        {"id": "review", "title": "独立审查与验收", "instruction": "审查上一工位，返回 review.verdict=pass/rework 与 reason；列出阻断项、回归风险和人工拍板事项。", "employee_id": "tiemian", "skill_id": None, "human_gate": True, "depends_on": ["build"], "on_rework_target": "build", "max_auto_loops": 2, "tools": ["decision_ammunition"]},
    )),
    ("parallel-build", "鲁班 + 清澄并行 → 铁面汇聚", "同层双 Agent 并行，真实资产进入共享黑板后汇聚审查", (
        {"id": "build", "title": "鲁班方案泳道", "instruction": "输出最小实现、交付物和可复核证据。", "employee_id": "luban", "skill_id": None, "human_gate": False, "depends_on": [], "tools": ["search_personal_brain"]},
        {"id": "wisdom", "title": "清澄原则泳道", "instruction": "独立输出适用公理、失效边界与反例。", "employee_id": "qingcheng", "skill_id": None, "human_gate": False, "depends_on": [], "tools": ["get_active_axioms_by_category"]},
        {"id": "review", "title": "铁面汇聚审查", "instruction": "核对两个上游泳道，返回 review.verdict=pass/rework 与 reason。", "employee_id": "tiemian", "skill_id": None, "human_gate": True, "depends_on": ["build", "wisdom"], "on_rework_target": "build", "max_auto_loops": 1, "tools": ["decision_ammunition"]},
    )),
)


def _check_graph(steps: list[dict]) -> None:
    by_id = {step["id"]: step for step in steps}
    visiting, visited = set(), set()

    def visit(step_id: str):
        if step_id in visiting:
            raise DomainError("工作流 DAG 不能存在依赖环")
        if step_id in visited:
            return
        visiting.add(step_id)
        for dependency in by_id[step_id]["depends_on"]:
            if dependency not in by_id:
                raise DomainError("步骤 depends_on 引用了不存在的工位")
            visit(dependency)
        visiting.remove(step_id)
        visited.add(step_id)

    for step in steps:
        if step["id"] in step["depends_on"]:
            raise DomainError("步骤不能依赖自身")
        target = step["on_rework_target"]
        if target and (not step["human_gate"] or target not in by_id):
            raise DomainError("自动回环必须绑定人审工位与有效返工目标")
        visit(step["id"])


class WorkflowTemplates:
    def __init__(self, db: Database):
        self.db = db
        self.ensure_baselines()

    def ensure_baselines(self):
        now = utcnow()
        with self.db.transaction() as conn:
            for template_id, name, description, steps in BASELINES:
                conn.execute("""INSERT INTO workflow_templates(id,name,description,steps_json,created_at,updated_at)
                    VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                    (template_id, name, description, json.dumps(steps, ensure_ascii=False), now, now))

    def list(self) -> list[dict]:
        with closing(self.db.connect()) as conn:
            templates = [template_view(row) for row in conn.execute("SELECT * FROM workflow_templates ORDER BY updated_at DESC,id")]
            bindings = {}
            for template in templates:
                for step in template["steps"]:
                    skill_id = step["skill_id"]
                    if skill_id and skill_id not in bindings:
                        current = _current_skill(conn, skill_id)
                        bindings[skill_id] = current["id"] if current else skill_id
                    step["skill_id"] = bindings.get(skill_id)
        return templates

    def save(self, payload: dict, token: str, template_id: str | None = None) -> dict:
        actor = require_human(token, "保存工作流模板")
        name = bounded_text(payload["name"], "模板名称", 1, 120)
        description = bounded_text(payload["description"], "模板说明", 0, 2400)
        steps = self._normalized_steps(payload["steps"])
        now = utcnow()
        with self.db.transaction() as conn:
            for step in steps:
                if not conn.execute("SELECT 1 FROM employees WHERE id=?", (step["employee_id"],)).fetchone():
                    raise DomainError("步骤绑定的数字员工不存在")
                skill = active_skill(conn, step["skill_id"])
                if skill:
                    step["skill_id"] = skill["id"]
            if template_id is None:
                template_id = _id()
                conn.execute("INSERT INTO workflow_templates(id,name,description,steps_json,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                             (template_id, name, description, json.dumps(steps, ensure_ascii=False), now, now))
                action = "workflow_template_create"
            else:
                revision = payload.get("revision")
                if revision is None:
                    raise DomainError("编辑模板需要提供读取时的 revision")
                changed = conn.execute("""UPDATE workflow_templates SET name=?,description=?,steps_json=?,revision=revision+1,updated_at=?
                    WHERE id=? AND revision=?""", (name, description, json.dumps(steps, ensure_ascii=False), now, template_id, revision)).rowcount
                if not changed:
                    raise DomainError("模板不存在或已被更新，请刷新后再编辑")
                action = "workflow_template_update"
            saved = conn.execute("SELECT * FROM workflow_templates WHERE id=?", (template_id,)).fetchone()
            audit(conn, action, "workflow_template", template_id, actor, {"revision": saved["revision"], "steps": len(steps)})
        return template_view(saved)

    @classmethod
    def _normalized_steps(cls, input_steps: list[dict]) -> list[dict]:
        if not 1 <= len(input_steps) <= 20:
            raise DomainError("工作流模板需要 1–20 个步骤")
        output, seen, validated_routes = [], set(), set()
        for index, step in enumerate(input_steps):
            step_id = bounded_text(step.get("id") or _id(), "步骤 ID", 1, 120)
            if step_id in seen:
                raise DomainError("同一模板中的步骤 ID 不能重复")
            seen.add(step_id)
            route = step.get("model_route")
            if route is not None:
                if "dsh_provider" in route or "dsh_model" in route:
                    if is_standalone():
                        raise DomainError("Personal OS 独立应用版工作流禁止使用 DSH 路由")
                    configuration = ("dsh", route["dsh_provider"].strip(), route["dsh_model"].strip())
                    if configuration not in validated_routes and not subscriptions.configured_dsh_route(*configuration[1:]):
                        raise DomainError("步骤的 DSH 账号或模型不在当前配置中")
                    route = {"dsh_provider": configuration[1], "dsh_model": configuration[2]}
                else:
                    if not is_standalone():
                        raise DomainError("Personal OS 插件版工作流仅支持 DSH 路由")
                    configuration = ("direct", route["provider"].strip(), route["model"].strip())
                    if configuration not in validated_routes and not subscriptions.configured_direct_route(*configuration[1:]):
                        raise DomainError("步骤的 Provider 与模型未在当前独立应用版模型目录中启用")
                    route = {"provider": configuration[1], "model": configuration[2]}
                validated_routes.add(configuration)
            dependencies = step.get("depends_on")
            if dependencies is None:
                dependencies = [output[-1]["id"]] if output else []
            if not isinstance(dependencies, list) or len(dependencies) != len(set(dependencies)):
                raise DomainError("depends_on 必须是不重复的步骤 ID 数组")
            tools, tool_inputs = validate_tools(step.get("tools", []), step.get("tool_inputs", {}))
            max_loops = step.get("max_auto_loops", 0)
            if not isinstance(max_loops, int) or isinstance(max_loops, bool) or not 0 <= max_loops <= 5:
                raise DomainError("max_auto_loops 必须是 0–5 的整数")
            output.append({
                "id": step_id, "title": bounded_text(step["title"], "步骤名称", 1, 120),
                "instruction": bounded_text(step["instruction"], "步骤说明", 1, 6000),
                "employee_id": step["employee_id"], "skill_id": step.get("skill_id") or None,
                "human_gate": step.get("human_gate", False), "model_route": route,
                "depends_on": dependencies, "on_rework_target": step.get("on_rework_target") or None,
                "max_auto_loops": max_loops, "tools": tools, "tool_inputs": tool_inputs,
            })
        _check_graph(output)
        return output

    @classmethod
    def runtime_steps(cls, stored_steps: list[dict]) -> list[dict]:
        """Fill defaults for pre-DAG templates without revalidating their historical DSH configuration."""
        output = []
        for step in stored_steps:
            normalized = dict(step)
            normalized["depends_on"] = step.get("depends_on") if step.get("depends_on") is not None else ([output[-1]["id"]] if output else [])
            normalized.setdefault("on_rework_target", None)
            normalized.setdefault("max_auto_loops", 0)
            normalized["tools"], normalized["tool_inputs"] = validate_tools(step.get("tools", []), step.get("tool_inputs", {}))
            output.append(normalized)
        _check_graph(output)
        return output
