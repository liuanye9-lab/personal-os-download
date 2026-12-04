from __future__ import annotations

import hashlib
import json
import os

from ..config import load_config
from ..db import utcnow
from ..human_gate import audit, require_human
from .base import DomainError, _id


class CeoStrategyService:
    """Real-model strategy review constrained to active, desensitized evidence IDs."""

    def review_strategy(self, data: dict | None = None, human_token: str = "") -> dict:
        data = data or {}
        push = bool(data.get("push_to_feishu"))
        actor = require_human(human_token, "CEO 战略审视简报推送飞书") if push else None
        sheet = self.get_balance_sheet()
        counts = self._evidence_counts(sheet)
        if counts["project_assets"] + counts["axioms"] == 0:
            return {
                "status": "insufficient_data", "message": "尚无已入账项目或有效公理，不能生成战略判断。请先完成真实项目复盘。",
                "strengths": [], "warnings": [], "actions": [], "evidence_counts": counts,
                "model_used": False, "feishu": {"state": "not_generated"},
            }
        recent = self._recent_material()
        snapshot = self._snapshot(sheet, recent)
        prompt = f"""你是 Personal OS 的 CEO 战略审视 Agent。只能依据给定 JSON 证据，不得编造客户、成果、复用次数、技术趋势或分数。
输出《个人战略审视简报》，只输出 JSON，不要 Markdown：
{{"strengths":[{{"summary":"正在形成复利壁垒的优势资产","project_asset_ids":["真实项目ID"],"cognitive_node_ids":["真实公理ID"]}}],
"warnings":[{{"summary":"高消耗或可能贬值的投入警报；证据不足就明确写局限","project_asset_ids":[]}}],
"actions":[{{"action":"下阶段高杠杆补缺动作","expected_evidence":"完成后应新增的真实凭证"}}]}}
strengths 1–3 条，每条至少引用一个输入中真实存在的 project_asset_id 或 cognitive_node_id；warnings 0–3 条；actions 1–3 条。
消耗判断必须对应输入工时；复利优势必须对应 Know-how、复用、成果或承诺证据。不要说“能力提升 80%”等无凭证判断。
<脱敏证据>{json.dumps(snapshot, ensure_ascii=False)}</脱敏证据>"""
        from ..providers import ProviderError, ProviderRouter
        from .telemetry import Telemetry
        generated = None
        try:
            generated = Telemetry(self.db).llm_call(operation="ceo.strategy_review", prompt=prompt,
                prompt_version="ceo.strategy_review.v1", object_type="balance_sheet", object_id="current",
                invoke=lambda: ProviderRouter(self.db).generate("mingli", prompt, timeout=180))
            report = self._parse_review(generated["text"], sheet)
        except Exception as exc:
            self._record_run(prompt, generated, "failed", {}, str(exc))
            if isinstance(exc, ProviderError):
                raise
            raise ProviderError(f"CEO 战略审视真实模型输出未通过校验：{exc}") from exc
        self._record_run(prompt, generated, "completed", report, "")
        result = {
            "status": "ok", "generated_at": utcnow(), **report, "evidence_counts": counts,
            "recent_material": {"active_notes_14d": len(recent["notes"]), "active_axioms_14d": len(recent["axioms"]),
                                "upstream_intelligence": "not_connected"},
            "model_used": True, "model_provider": generated["provider"], "model_name": generated["model"], "trace_id": generated["trace_id"],
            "feishu": {"state": "not_requested"},
        }
        if push:
            result["feishu"] = self._push_review(result, data.get("receive_id", ""), actor)
        return result

    @staticmethod
    def _evidence_counts(sheet: dict) -> dict:
        dimensions = sheet["dimensions"]
        return {
            "project_assets": dimensions["practical_experience"]["project_count"],
            "axioms": dimensions["commercial_cognition"]["axiom_count"],
            "promises": dimensions["trust_relationships"]["promise_count"],
            "verified_decisions": dimensions["verified_outcomes"]["verified_decision_count"],
        }

    def _recent_material(self) -> dict:
        return {
            "notes": self.db.fetch(
                """SELECT id,title,domain,created_at FROM sources WHERE deleted_at IS NULL
                   AND datetime(created_at)>=datetime('now','-14 days') ORDER BY created_at DESC,id LIMIT 30"""
            ),
            "axioms": self.db.fetch(
                """SELECT id,axiom,created_at FROM cognitive_nodes WHERE kind='verified' AND revoked=0 AND deleted_at IS NULL
                   AND datetime(created_at)>=datetime('now','-14 days') ORDER BY created_at DESC,id LIMIT 30"""
            ),
        }

    def _snapshot(self, sheet: dict, recent: dict) -> dict:
        metrics = {key: {metric: value for metric, value in dimension.items() if metric != "evidence"}
                   for key, dimension in sheet["dimensions"].items()}
        projects = self.db.fetch(
            """SELECT id AS project_asset_id,industry,value_band,transferable_knowhow,total_hours,compounding_hours,
               consumptive_hours,created_at FROM project_assets WHERE deleted_at IS NULL ORDER BY created_at DESC,id"""
        )
        return {
            "asset_metrics": metrics, "time_roi": sheet["time_roi"], "desensitized_projects": projects,
            "recent_notes": recent["notes"], "recent_axioms": recent["axioms"],
            "upstream_intelligence": {"state": "not_connected", "items": []},
            "privacy": "未提供客户原名、精确成果原文、信任承诺原文或原始客户敏感字段",
        }

    def _parse_review(self, text: str, sheet: dict) -> dict:
        data = self._model_json(text, "CEO 战略审视")
        project_ids = {row["id"] for row in sheet["dimensions"]["practical_experience"]["evidence"]["projects"]}
        node_ids = {row["id"] for row in sheet["dimensions"]["commercial_cognition"]["evidence"]["axioms"]}
        strengths = self._strengths(data.get("strengths"), project_ids, node_ids)
        warnings = self._warnings(data.get("warnings"), project_ids)
        actions = self._actions(data.get("actions"))
        return {"strengths": strengths, "warnings": warnings, "actions": actions}

    @staticmethod
    def _text(value, label: str, limit: int = 1200) -> str:
        text = str(value or "").strip()
        if not text or len(text) > limit:
            raise DomainError(f"CEO 简报字段 {label} 缺失或过长")
        return text

    def _strengths(self, raw, project_ids: set[str], node_ids: set[str]) -> list[dict]:
        if not isinstance(raw, list) or not 1 <= len(raw) <= 3:
            raise DomainError("CEO 简报必须包含 1–3 条真实优势资产")
        result = []
        for item in raw:
            if not isinstance(item, dict):
                raise DomainError("优势资产格式无效")
            projects = item.get("project_asset_ids") or []
            nodes = item.get("cognitive_node_ids") or []
            if not isinstance(projects, list) or not isinstance(nodes, list) or not projects and not nodes:
                raise DomainError("每条优势资产必须引用真实项目或公理 ID")
            if any(not isinstance(value, str) for value in projects + nodes):
                raise DomainError("优势资产证据 ID 必须是字符串")
            if not set(projects) <= project_ids or not set(nodes) <= node_ids:
                raise DomainError("优势资产引用了不存在或已删除的项目/公理 ID")
            result.append({"summary": self._text(item.get("summary"), "优势资产"),
                           "project_asset_ids": sorted(set(projects)), "cognitive_node_ids": sorted(set(nodes))})
        return result

    def _warnings(self, raw, project_ids: set[str]) -> list[dict]:
        if raw is None:
            return []
        if not isinstance(raw, list) or len(raw) > 3:
            raise DomainError("投入警报必须是最多 3 条的数组")
        result = []
        for item in raw:
            if not isinstance(item, dict):
                raise DomainError("投入警报格式无效")
            projects = item.get("project_asset_ids") or []
            if not isinstance(projects, list) or not set(projects) <= project_ids:
                raise DomainError("投入警报引用了无效项目 ID")
            result.append({"summary": self._text(item.get("summary"), "投入警报"), "project_asset_ids": sorted(set(projects))})
        return result

    def _actions(self, raw) -> list[dict]:
        if not isinstance(raw, list) or not 1 <= len(raw) <= 3:
            raise DomainError("CEO 简报必须包含 1–3 条行动建议")
        result = []
        for item in raw:
            if not isinstance(item, dict):
                raise DomainError("行动建议格式无效")
            result.append({"action": self._text(item.get("action"), "行动建议"),
                           "expected_evidence": self._text(item.get("expected_evidence"), "行动验收凭证")})
        return result

    def _record_run(self, prompt: str, generated: dict | None, status: str, output: dict, error: str) -> None:
        self.db.execute(
            """INSERT INTO skill_runs(id,skill_name,employee_id,entity_id,mode,provider,model,status,prompt_sha256,output_json,error,skill_version)
               VALUES (?,?,?,'ceo_strategy','model',?,?,?,?,?,?,'builtin')""",
            (_id(), "ceo_strategy_review", "mingli", generated.get("provider") if generated else None,
             generated.get("model") if generated else None, status, hashlib.sha256(prompt.encode()).hexdigest(),
             json.dumps(output, ensure_ascii=False), error[:1600]),
        )

    @staticmethod
    def _card(report: dict) -> dict:
        strengths = "\n".join(f"• {row['summary']}（证据：{', '.join(row['project_asset_ids'] + row['cognitive_node_ids'])}）" for row in report["strengths"])
        warnings = "\n".join(f"• {row['summary']}" for row in report["warnings"]) or "• 暂无额外警报"
        actions = "\n".join(f"{index}. {row['action']} → 验收：{row['expected_evidence']}" for index, row in enumerate(report["actions"], 1))
        text = f"**优势资产**\n{strengths}\n\n**投入警报**\n{warnings}\n\n**下阶段行动**\n{actions}\n\n仅基于脱敏真实凭证，无主观评分。"
        return {"schema": "2.0", "config": {"update_multi": True},
                "header": {"title": {"tag": "plain_text", "content": "Personal OS · 个人战略审视简报"}},
                "body": {"elements": [{"tag": "markdown", "content": text}]}}

    def _push_review(self, report: dict, receive_id: str, actor: dict) -> dict:
        from ..feishu import FeishuBridge
        bridge = FeishuBridge(self.db)
        target = receive_id or os.environ.get("POS_FEISHU_RECEIVE_ID", "") or str(load_config().get("feishu", {}).get("receive_id") or "")
        card = self._card(report)
        if not target:
            result = {"state": "not_configured", "message": "缺少 receive_id / POS_FEISHU_RECEIVE_ID", "card": card}
        else:
            result = bridge._call(["im", "message", "create", "--receive-id", target, "--msg-type", "interactive", "--content", json.dumps(card, ensure_ascii=False)])
            result["card"] = card
        with self.db.transaction() as conn:
            audit(conn, "ceo_strategy_delivery", "strategy_review", report["generated_at"], actor,
                  {"state": result["state"], "report_sha256": hashlib.sha256(json.dumps(report, ensure_ascii=False).encode()).hexdigest()})
        return result
