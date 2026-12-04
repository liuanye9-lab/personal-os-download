from __future__ import annotations

import hashlib
import json
import math

from ..db import utcnow
from ..human_gate import audit, require_human
from .base import DomainError, _id

REVIEW_FIELDS = ("why_paid", "real_pain", "solution_actions", "verified_value", "transferable_knowhow")
REVIEW_LABELS = {
    "why_paid": "客户为什么付费",
    "real_pain": "真实业务痛点",
    "solution_actions": "解决了什么问题",
    "verified_value": "可量化商业价值与成果证据",
    "transferable_knowhow": "可迁移到其他行业的经验",
}


class ProjectAssetService:
    """Private, human-approved project evidence and its desensitized read models."""

    @staticmethod
    def _text(value, label: str, limit: int = 12000, required: bool = False) -> str:
        text = str(value or "").strip()
        if required and not text:
            raise DomainError(f"{label}不能为空")
        if len(text) > limit:
            raise DomainError(f"{label}最多 {limit} 字符")
        return text

    @staticmethod
    def _hours(value, label: str) -> float:
        if value in (None, ""):
            return 0.0
        if isinstance(value, bool):
            raise DomainError(f"{label}必须是非负数字")
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise DomainError(f"{label}必须是非负数字") from exc
        if not math.isfinite(number) or number < 0 or number > 1_000_000:
            raise DomainError(f"{label}必须在 0–1000000 之间")
        return number

    def _asset_input(self, data: dict) -> tuple[dict, list[dict]]:
        asset = {
            "title": self._text(data.get("title"), "项目标题", 200, True),
            "client_alias": self._text(data.get("client_alias"), "客户代号", 200, True),
            "industry": self._text(data.get("industry"), "行业标签", 100),
            "value_band": self._text(data.get("value_band"), "成果量级区间", 100),
            "category_id": data.get("category_id") or None,
            "total_hours": self._hours(data.get("total_hours"), "总投入工时"),
            "compounding_hours": self._hours(data.get("compounding_hours"), "复利型工时"),
            "consumptive_hours": self._hours(data.get("consumptive_hours"), "消耗型工时"),
        }
        for field in REVIEW_FIELDS:
            asset[field] = self._text(data.get(field), REVIEW_LABELS[field], required=True)
        if asset["compounding_hours"] + asset["consumptive_hours"] > asset["total_hours"] + 1e-9:
            raise DomainError("复利型工时 + 消耗型工时不能超过总投入工时")
        raw_trust = data.get("trust_ledger") or []
        if not isinstance(raw_trust, list) or len(raw_trust) > 50:
            raise DomainError("信任账本必须是最多 50 条记录的数组")
        trust = []
        for item in raw_trust:
            if not isinstance(item, dict):
                raise DomainError("信任账本记录格式无效")
            trust.append({
                "counterparty_alias": self._text(item.get("counterparty_alias"), "对方代号", 200, True),
                "problem_solved": self._text(item.get("problem_solved"), "为对方解决的问题"),
                "promise_kept": self._text(item.get("promise_kept"), "兑现的承诺", required=True),
                "recognized_domain": self._text(item.get("recognized_domain"), "被认可的能力域", 200),
            })
        return asset, trust

    def create_project_asset(self, data: dict, human_token: str = "") -> dict:
        actor = require_human(human_token, "项目 5 问商业复盘入账")
        asset, trust = self._asset_input(data)
        asset_id, node_id = _id(), _id() if data.get("crystallize") else None
        created_at = utcnow()
        with self.db.transaction() as conn:
            if asset["category_id"] and not conn.execute("SELECT id FROM categories WHERE id=?", (asset["category_id"],)).fetchone():
                raise DomainError("所选分类不存在")
            columns = ("id", *asset.keys(), "is_private", "created_at", "updated_at")
            values = (asset_id, *asset.values(), 1, created_at, created_at)
            marks = ",".join("?" for _ in columns)
            conn.execute(f"INSERT INTO project_assets({','.join(columns)}) VALUES ({marks})", values)
            for item in trust:
                conn.execute(
                    """INSERT INTO trust_ledger(id,project_asset_id,counterparty_alias,problem_solved,
                       promise_kept,recognized_domain,is_private,created_at) VALUES (?,?,?,?,?,?,1,?)""",
                    (_id(), asset_id, *item.values(), created_at),
                )
            if node_id:
                conn.execute(
                    """INSERT INTO cognitive_nodes(id,quadrant,label,kind,axiom,failure_boundary,confidence,
                       cited_count,human_edit_ratio,revoked,category_id,project_asset_id,created_at)
                       VALUES (?,'left',?,'verified',?,'仅适用于已入账项目证据覆盖的边界',NULL,0,1,0,?,?,?)""",
                    (node_id, f"{asset['title']} · 可迁移经验", asset["transferable_knowhow"],
                     asset["category_id"], asset_id, created_at),
                )
            audit(conn, "project_asset_commit", "project_asset", asset_id, actor,
                  {"trust_count": len(trust), "cognitive_node_id": node_id, "is_private": True})
        return self.get_project_asset(asset_id)

    def get_project_asset(self, asset_id: str) -> dict:
        asset = self.db.one("SELECT * FROM project_assets WHERE id=? AND deleted_at IS NULL", (asset_id,))
        if not asset:
            raise DomainError("项目资产不存在或已移入回收箱")
        asset["trust_ledger"] = self.db.fetch(
            "SELECT * FROM trust_ledger WHERE project_asset_id=? AND deleted_at IS NULL ORDER BY created_at,id", (asset_id,),
        )
        asset["cognitive_node_ids"] = [row["id"] for row in self.db.fetch(
            "SELECT id FROM cognitive_nodes WHERE project_asset_id=? AND deleted_at IS NULL AND revoked=0", (asset_id,),
        )]
        return asset

    def list_project_assets(self) -> list[dict]:
        return self.db.fetch("SELECT * FROM project_assets WHERE deleted_at IS NULL ORDER BY created_at DESC,id")

    def list_trust_ledger(self, domain: str = "") -> list[dict]:
        params: tuple = ()
        where = ""
        if domain.strip():
            where = "AND t.recognized_domain=?"
            params = (domain.strip(),)
        return self.db.fetch(
            f"""SELECT t.*,p.title AS project_title,p.industry,p.value_band FROM trust_ledger t
                JOIN project_assets p ON p.id=t.project_asset_id AND p.deleted_at IS NULL
                WHERE t.deleted_at IS NULL {where} ORDER BY t.created_at DESC,t.id""", params,
        )

    def delete_project_asset(self, asset_id: str, human_token: str = "") -> dict:
        return self.soft_delete("project_asset", asset_id, human_token)

    def delete_trust_ledger(self, ledger_id: str, human_token: str = "") -> dict:
        return self.soft_delete("trust_ledger", ledger_id, human_token)

    def list_transferable_knowhow(self) -> list[dict]:
        """MCP allowlist: never join trust or return local evidence/client prose."""
        return self.db.fetch(
            """SELECT id AS project_asset_id,industry,value_band,transferable_knowhow,category_id,created_at
               FROM project_assets WHERE deleted_at IS NULL AND trim(transferable_knowhow)<>''
               ORDER BY created_at DESC,id"""
        )

    def guide_project_review(self, data: dict) -> dict:
        raw_draft = data.get("draft") or {}
        if not isinstance(raw_draft, dict):
            raise DomainError("复盘草稿格式无效")
        draft = {field: self._text(raw_draft.get(field), REVIEW_LABELS[field]) for field in REVIEW_FIELDS}
        field = str(data.get("field") or next((key for key in REVIEW_FIELDS if not draft[key]), REVIEW_FIELDS[0]))
        if field not in REVIEW_FIELDS:
            raise DomainError("当前复盘问题无效")
        answer = self._text(data.get("answer"), "本次回答")
        dispatch = self._resolve_skill(
            "project_business_review", data.get("skill_id"), str(data.get("prefix_instruction", "")),
        )
        context = {
            "title": self._text(data.get("title"), "项目标题", 200),
            "client_alias": self._text(data.get("client_alias"), "客户代号", 200),
            "industry": self._text(data.get("industry"), "行业标签", 100),
            "value_band": self._text(data.get("value_band"), "成果量级区间", 100),
            "draft": draft, "current_field": field, "answer": answer,
        }
        prompt = f"""{dispatch['prompt']}

任务：项目 5 问商业复盘实时引导。只输出 JSON，不要 Markdown。
当前字段是 {field}（{REVIEW_LABELS[field]}）。resolved=true 表示用户回答已形成可核对候选，content 是保留事实与未知项的该字段草稿；resolved=false 表示仍需追问，next_question 只追问一个最关键缺口。
无论是否 resolved，都不能虚构事实、精确金额、客户身份或量化成果。信息不足就继续问，不得用模板补齐。
只输出：{{"resolved":false,"content":"","next_question":"一个且仅一个问题？"}}
<脱敏上下文>{json.dumps(context, ensure_ascii=False)}</脱敏上下文>"""
        generated = None
        from ..providers import ProviderError, ProviderRouter
        from .telemetry import Telemetry
        try:
            generated = Telemetry(self.db).llm_call(operation="project.review_five_questions", prompt=prompt,
                prompt_version=f"project.review_five_questions.{dispatch['version']}", skill_id=dispatch["id"],
                skill_version=dispatch["version"], object_type="project_review", object_id=str(data.get("object_id") or context["title"][:180]),
                invoke=lambda: ProviderRouter(self.db).generate(dispatch["employee_id"], prompt, timeout=180))
            parsed = self._parse_guide(generated["text"], field, draft, answer)
        except Exception as exc:
            self._record_guide(dispatch, field, prompt, generated, "failed", {}, str(exc))
            if isinstance(exc, ProviderError):
                raise
            raise ProviderError(f"项目复盘真实模型输出未通过校验：{exc}") from exc
        self._record_guide(dispatch, field, prompt, generated, "completed", parsed, "")
        return parsed | {
            "model_used": True, "model_provider": generated["provider"], "model_name": generated["model"],
            "skill_id": dispatch["id"], "skill_version": dispatch["version"], "trace_id": generated["trace_id"],
        }

    def _parse_guide(self, text: str, field: str, draft: dict, answer: str) -> dict:
        data = self._model_json(text, "项目 5 问商业复盘")
        if not isinstance(data.get("resolved"), bool):
            raise DomainError("项目复盘模型必须返回布尔 resolved")
        resolved = data["resolved"]
        content = str(data.get("content", "")).strip()
        if len(content) > 12000 or (resolved and not content):
            raise DomainError("已解决字段必须有非空且适度长度的候选内容")
        if resolved and not answer and not draft[field]:
            raise DomainError("没有用户回答时不能替用户补齐复盘")
        updated = dict(draft)
        if content:
            updated[field] = content
        completed = all(updated[key] for key in REVIEW_FIELDS)
        next_field = None if completed else field if not resolved else next(key for key in REVIEW_FIELDS if not updated[key])
        question = str(data.get("next_question", "")).strip()
        if next_field and question.count("?") + question.count("？") != 1:
            raise DomainError("项目复盘每次必须只追问一个问题")
        return {"field": field, "resolved": resolved, "draft": updated,
                "completed": completed, "next_field": next_field,
                "next_question": "" if completed else question}

    def _record_guide(self, dispatch, field, prompt, generated, status, output, error) -> None:
        self.db.execute(
            """INSERT INTO skill_runs(id,skill_name,employee_id,entity_id,mode,provider,model,status,
               prompt_sha256,output_json,error,skill_id,skill_version,prefix_instruction)
               VALUES (?,?,?,?,'model',?,?,?,?,?,?,NULLIF(?,''),?,?)""",
            (_id(), dispatch["name"], dispatch["employee_id"], field,
             generated.get("provider") if generated else None, generated.get("model") if generated else None,
             status, hashlib.sha256(prompt.encode()).hexdigest(), json.dumps(output, ensure_ascii=False), error[:1600],
             dispatch["id"], dispatch["version"], dispatch["prefix_instruction"]),
        )
