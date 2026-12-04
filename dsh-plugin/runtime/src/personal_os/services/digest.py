from __future__ import annotations

import hashlib
import json
import os
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from itertools import islice
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, uuid5

from ..config import load_config
from ..db import utcnow
from ..feishu_credentials import feishu_credentials, safe_error
from ..feishu_sdk import _SDKResponder, workbench_button
from ..human_gate import audit, kill_switch_state, require_human
from ..providers import ProviderError, ProviderRouter
from .base import DomainError, _id
from .digest_evidence import evidence_for_window

if TYPE_CHECKING:
    from . import PersonalOS

_INSIGHTS = {
    "new_cognition": ("本周长出的新认知", "近七天暂无可引用的新认知。"),
    "recurring_question": ("反复出现的待剥离主题", "暂无至少两条相关记录支持同一反复主题。"),
    "axiom_risk": ("值得重新检验的旧公理", "近七天暂无已证伪的复盘或可核对的旧公理动摇迹象。"),
}


@dataclass(frozen=True)
class _DeliveryTarget:
    app_id: str
    app_secret: str = field(repr=False)
    recipient: str

    @property
    def key(self) -> str:
        identity = json.dumps([self.app_id, self.recipient], separators=(",", ":"))
        return hashlib.sha256(identity.encode()).hexdigest()

    @property
    def label(self) -> str:
        kind = "群聊" if self.recipient.startswith("oc_") else "用户"
        return f"飞书应用 …{self.app_id[-6:]} · {kind} …{self.recipient[-6:]}"


class CognitiveDigestService:
    def __init__(self, service: PersonalOS):
        self.service = service
        self.db = service.db

    @staticmethod
    def _window(now):
        last = now.date()
        first = last - timedelta(days=6)
        return first.isoformat(), last.isoformat(), datetime.combine(first, time.min).astimezone().isoformat(), now.isoformat()

    @staticmethod
    def _generatable(evidence):
        return bool(evidence["new_cognition"] or evidence["axiom_risk"] or len(evidence["recurring_question"]) >= 2)

    @staticmethod
    def _saved(conn, window, signature):
        return conn.execute(
            "SELECT * FROM weekly_cognitive_digests WHERE period_start=? AND period_end=? AND evidence_sha256=?",
            (*window[:2], signature),
        ).fetchone()

    def _history(self, conn, last_day, exclude_id):
        for row in conn.execute(
            """SELECT * FROM weekly_cognitive_digests WHERE period_end<=? AND id<>?
               ORDER BY period_end DESC, created_at DESC,id""", (last_day, exclude_id),
        ):
            original = (row["period_start"], row["period_end"], row["evidence_start_at"], row["evidence_end_at"])
            _, signature, _ = evidence_for_window(conn, original)
            if signature == row["evidence_sha256"]:
                yield row

    @staticmethod
    def _delivery_config() -> _DeliveryTarget | None:
        credentials = feishu_credentials()
        configured = load_config().get("feishu", {}).get("receive_id", "")
        target = os.environ.get("POS_FEISHU_RECEIVE_ID", "").strip() or str(configured or "").strip()
        if target and credentials["app_id"] and credentials["app_secret"]:
            return _DeliveryTarget(credentials["app_id"], credentials["app_secret"], target)
        return None

    @staticmethod
    def _delivery_view(conn, report, target):
        current = {"state": "not_configured"}
        history = []
        if target:
            current = {"state": "ready", "target_key": target.key, "target_label": target.label}
        if not report:
            return current, history
        for row in conn.execute(
            """SELECT *, state='sending' AND datetime(claimed_at)<datetime('now','-5 minutes') AS expired
               FROM weekly_digest_deliveries WHERE report_id=? ORDER BY claimed_at DESC, target_key""",
            (report["id"],),
        ):
            receipt = {"state": row["state"], "target_label": row["target_label"], "target_key": row["target_key"]}
            if row["message_id"]:
                receipt["message_id"] = row["message_id"]
            if row["error"]:
                receipt["error"] = row["error"]
            if target and row["target_key"] == current["target_key"]:
                if row["expired"]:
                    receipt.update(state="failed", error="尚未收到上次的发送回执，可以重试。")
                current.update(receipt)
            elif row["state"] != "sending":
                history.append(receipt)
        if report["feishu_state"] == "sent" and report["feishu_message_id"]:
            history.append({"state": "sent", "target_label": "早期回执 · 发送目标未记录",
                            "message_id": report["feishu_message_id"]})
        return current, history

    @staticmethod
    def _report(row):
        return {
            "id": row["id"], "period_start": row["period_start"], "period_end": row["period_end"],
            "created_at": row["created_at"], "insights": json.loads(row["insights_json"]),
        }

    def _view(self, conn, window, signature, evidence, active, target, *, reason=None):
        current = self._saved(conn, window, signature)
        history = list(islice(self._history(conn, window[1], current["id"] if current else ""), 6))
        report = current
        if not report and history and history[0]["period_end"] >= window[0]:
            report = history.pop(0)
        can_generate = current is None and self._generatable(evidence)
        feishu, feishu_history = self._delivery_view(conn, report, target)
        result = {
            "state": "ready" if report else "insufficient_data" if active else "empty",
            "can_generate": can_generate, "report_is_current": current is not None,
            "history": [self._report(row) | {"feishu_history": self._delivery_view(conn, row, None)[1]} for row in history],
            "feishu": feishu, "feishu_history": feishu_history,
        }
        if report:
            result["report"] = self._report(report)
        if not current:
            result["reason"] = reason or ("not_generated" if can_generate else "insufficient_evidence" if active else "empty_period")
        return result

    def get(self) -> dict:
        window = self._window(datetime.now().astimezone())
        target = self._delivery_config()
        with closing(self.db.connect()) as conn:
            conn.execute("BEGIN")
            evidence, signature, active = evidence_for_window(conn, window)
            return self._view(conn, window, signature, evidence, active, target)

    def generate(self) -> dict:
        window = self._window(datetime.now().astimezone())
        with closing(self.db.connect()) as conn:
            conn.execute("BEGIN")
            evidence, signature, active = evidence_for_window(conn, window)
            if self._saved(conn, window, signature) or not self._generatable(evidence):
                return self._view(conn, window, signature, evidence, active, self._delivery_config())
        insights, result = self._generate_insights(window, evidence)
        with self.db.transaction() as conn:
            _, latest_signature, _ = evidence_for_window(conn, window)
            if latest_signature != signature:
                raise DomainError("周报证据已变化，请重新生成")
            if not any(item["links"] for item in insights):
                return self._view(conn, window, signature, evidence, active, self._delivery_config(),
                                  reason="insufficient_evidence")
            conn.execute(
                """INSERT OR IGNORE INTO weekly_cognitive_digests
                   (id,period_start,period_end,evidence_start_at,evidence_end_at,evidence_sha256,insights_json,provider,model,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (_id(), *window, signature, json.dumps(insights, ensure_ascii=False), result["provider"], result["model"], utcnow()),
            )
            return self._view(conn, window, signature, evidence, active, self._delivery_config())

    def _generate_insights(self, window, evidence):
        router = ProviderRouter(self.db)
        prompt = self._prompt(window, evidence)
        for attempt in range(2):
            try:
                result = router.generate("qingcheng", prompt, timeout=120)
            except (OSError, ValueError) as exc:
                raise ProviderError("周报真实模型配置不可用") from exc
            try:
                return self._parse(result["text"], evidence), result
            except (DomainError, TypeError, KeyError, AttributeError) as exc:
                if attempt:
                    raise ProviderError(f"周报输出未通过校验：{exc}") from exc
                prompt += f"\n上一次输出未通过校验（{exc}）。只重做完整 JSON。逐字复制本次证据的 link 或 links；没找到支持时返回空 links。"

    @staticmethod
    def _prompt(window, evidence):
        facts = {
            "new_cognition": [row | {"link": {"kind": "node", "id": row["id"]}} for row in evidence["new_cognition"]],
            "recurring_question": [row | {"link": {"kind": "source", "id": row["id"]}} for row in evidence["recurring_question"]],
            "axiom_risk": [
                row | {"links": [{"kind": "node", "id": row["node_id"]}, {"kind": "decision", "id": row["decision_id"]}]}
                for row in evidence["axiom_risk"]
            ],
        }
        return f"""你是 Personal OS 周度认知体检助手。整理 {window[0]} 到 {window[1]} 的个人工作素材。
仅根据输入判断。不要调用工具，不写入决策或公理，不填补缺失事实。
只返回 JSON 对象，顶层 insights 必须是长度为 3 的数组，按下列顺序。
1. kind: new_cognition。从 new_cognition 记录中复制 link 对象（kind 是 node）。
2. kind: recurring_question。只有至少两条记录指向同一个尚未沉淀的问题，才分别复制各自 link 对象（kind 是 source）。
3. kind: axiom_risk。从同一条 axiom_risk 记录原样复制完整 links，恰好一个 node 和一个 decision。
   signal 为 falsified_review 时写“复盘后待复查”，不宣称公理已推翻。
   signal 为 pending_fact 时，只有 fact_excerpt 中确有与公理或失效边界冲突的已观察事实才选，并提供 evidence_quote，逐字摘录对应原文。待复盘状态和事前推测本身不构成风险。
每条洞察给 title、summary 和 links（一个数组），引用必须使用证据中明示的 kind 和 id。不要生成链接、中文标签、序号或替代 ID。
写不出有证据的判断时，该类别只能返回 links: []，服务端会显示样本不足。每类最多六个链接。
<证据>
{json.dumps(facts, ensure_ascii=False)}
</证据>"""

    def _parse(self, text, evidence):
        items = self.service._model_json(text, "周度认知体检").get("insights")
        if not isinstance(items, list) or len(items) != 3:
            raise DomainError("必须给出三个固定类别")
        nodes = {("node", row["id"]): row["label"] for row in evidence["new_cognition"]}
        sources = {("source", row["id"]): row["label"] for row in evidence["recurring_question"]}
        risks, pairs = {}, {}
        for row in evidence["axiom_risk"]:
            node, decision = ("node", row["node_id"]), ("decision", row["decision_id"])
            risks[node], risks[decision] = row["node_label"], row["decision_label"]
            pairs.setdefault(frozenset((node, decision)), []).append(row)
        by_kind = {"new_cognition": nodes, "recurring_question": sources, "axiom_risk": risks}
        parsed = {}
        for item in items:
            kind = item.get("kind") if isinstance(item, dict) else None
            if not isinstance(kind, str) or kind not in _INSIGHTS or kind in parsed:
                raise DomainError("洞察类别无效或重复")
            references = item.get("links")
            if not isinstance(references, list) or len(references) > 6:
                raise DomainError("洞察缺少有效引用列表")
            selected = set()
            links = []
            for reference in references:
                link = (reference.get("kind"), reference.get("id")) if isinstance(reference, dict) else ()
                if len(link) != 2 or not all(isinstance(value, str) for value in link) or link not in by_kind[kind] or link in selected:
                    raise DomainError(f"{kind} 引用不属于当前类别的有效证据，或出现重复")
                selected.add(link)
                links.append({"kind": link[0], "id": link[1], "label": by_kind[kind][link]})
            if links and kind == "recurring_question" and len(links) < 2:
                raise DomainError("反复主题必须引用至少两条不同笔记")
            fact_quote = ""
            if links and kind == "axiom_risk":
                matches = pairs.get(frozenset(selected))
                if not matches:
                    raise DomainError("旧公理风险必须原样引用同一记录的一对公理与决策")
                if not any(row["signal"] == "falsified_review" for row in matches):
                    quote = item.get("evidence_quote")
                    fact_quote = quote.strip() if isinstance(quote, str) else ""
                    if not 4 <= sum(char.isalnum() for char in fact_quote) or len(fact_quote) > 300 or not any(
                        fact_quote in row["fact_excerpt"] for row in matches
                    ):
                        raise DomainError("待复盘旧公理的风险必须附现有事实原文中的逐字证据")
            title, summary = _INSIGHTS[kind]
            if links:
                model_title, model_summary = item.get("title"), item.get("summary")
                if not isinstance(model_title, str) or not 1 <= len(model_title.strip()) <= 120:
                    raise DomainError("洞察标题必须为 1–120 个字符")
                if not isinstance(model_summary, str) or not 1 <= len(model_summary.strip()) <= 1500:
                    raise DomainError("洞察摘要必须为 1–1500 个字符")
                title, summary = model_title.strip(), model_summary.strip()
            if fact_quote:
                summary = f"{summary}\n事实原文「{fact_quote}」"
            parsed[kind] = {"kind": kind, "title": title, "summary": summary, "links": links}
        return [parsed[kind] for kind in _INSIGHTS]

    def push(self, token: str, report_id: str | None = None, target_key: str | None = None) -> dict:
        actor = require_human(token, "推送周度认知体检到飞书")
        window = self._window(datetime.now().astimezone())
        target = self._delivery_config()
        if target_key is not None and (not target or target.key != target_key):
            raise DomainError("飞书发送目标已变更，请刷新后重新确认")
        with self.db.transaction() as conn:
            evidence, signature, active = evidence_for_window(conn, window)
            view = self._view(conn, window, signature, evidence, active, target)
            report = view.get("report")
            if report_id and (not report or report["id"] != report_id):
                raise DomainError("当前周报已过期，请重新查看后再推送")
            if not target or not report or view["feishu"]["state"] == "sent":
                return view
            if kill_switch_state(self.db)["engaged"]:
                raise DomainError("全局急停已启用，飞书推送暂停")
            claim_id = _id()
            claimed_at = utcnow()
            claimed = conn.execute(
                """INSERT INTO weekly_digest_deliveries(report_id,target_key,target_label,state,claim_id,claimed_at)
                   VALUES (?,?,?,'sending',?,?)
                   ON CONFLICT(report_id,target_key) DO UPDATE SET
                       state='sending',claim_id=excluded.claim_id,claimed_at=excluded.claimed_at,error=NULL
                   WHERE weekly_digest_deliveries.state='failed'
                      OR (weekly_digest_deliveries.state='sending'
                          AND datetime(weekly_digest_deliveries.claimed_at)<datetime(excluded.claimed_at,'-5 minutes'))""",
                (report["id"], target.key, target.label, claim_id, claimed_at),
            ).rowcount
            if not claimed:
                return view
            audit(conn, "push_weekly_digest", "weekly_cognitive_digest", report["id"], actor, {"target_key": target.key})
        message_id, error = None, None
        try:
            latest = self.get()
            if latest.get("report", {}).get("id") != report["id"]:
                raise DomainError("周报证据已变化，未推送旧报告")
            live_target = self._delivery_config()
            if not live_target or live_target.key != target.key:
                raise DomainError("飞书发送目标已变更，请刷新后重新确认")
            if kill_switch_state(self.db)["engaged"]:
                raise DomainError("全局急停已启用，飞书推送暂停")
            message_uuid = uuid5(NAMESPACE_URL, f"personal-os:weekly-digest:{report['id']}:{target.key}").hex
            sent = _SDKResponder(live_target.app_id, live_target.app_secret).send_card(
                live_target.recipient, self._card(report), message_uuid=message_uuid,
            )
            remote_id = sent.get("message_id")
            if sent.get("state") != "sent" or not isinstance(remote_id, str) or not remote_id.strip():
                raise RuntimeError("飞书未返回真实消息回执")
            message_id = remote_id.strip()
        except Exception as exc:
            error = safe_error(str(exc).replace(target.app_secret, "***").replace(target.recipient, "***"))
        self.db.execute(
            """UPDATE weekly_digest_deliveries SET state=?,message_id=?,error=?
               WHERE report_id=? AND target_key=? AND claim_id=?""",
            ("sent" if message_id else "failed", message_id, error, report["id"], target.key, claim_id),
        )
        return self.get()

    @staticmethod
    def _card(report):
        paths = {
            "source": {"tab": "notes", "action": "drill"},
            "node": {"tab": "knowledge", "view": "flow"},
            "decision": {"tab": "knowledge", "view": "bi"},
        }
        elements = []
        for insight in report["insights"]:
            text = f"{insight['title']}\n{insight['summary']}"
            elements.append({"tag": "div", "text": {"tag": "plain_text", "content": text}})
            for link in insight["links"][:3]:
                query = paths[link["kind"]] | {"item": link["id"]}
                if button := workbench_button(link["label"], query):
                    elements.append(button)
        return {"schema": "2.0", "header": {
            "title": {"tag": "plain_text", "content": "周度认知体检"},
            "subtitle": {"tag": "plain_text", "content": f"{report['period_start']} 至 {report['period_end']}"},
        }, "body": {"elements": elements}}
