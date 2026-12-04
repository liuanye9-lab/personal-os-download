from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta

from ..config import PROJECT_ROOT
from ..human_gate import audit, require_human
from .base import DomainError, _id


class DailyGuoxueService:
    """One immutable, date-anchored classic with model-grounded context per natural day."""

    @staticmethod
    def _anchor_for_day(day: str, corpus: list[dict]) -> dict:
        ordered = sorted(corpus, key=lambda item: str(item["id"]))
        if not ordered:
            raise DomainError("每日国学语料为空")
        digest = hashlib.sha256(f"personal-os-guoxue-v1:{day}".encode()).digest()
        return ordered[int.from_bytes(digest[:8], "big") % len(ordered)]

    @staticmethod
    def _daily_prompt(skill: str, day: str, context: dict, corpus: list[dict]) -> str:
        return f"""{skill}

任务：为 {day} 生成当天唯一的每日国学定锚。原句已经由日期离线确定，禁止更换 quote_id 或改写古文。
当日 quote_id：{corpus[0]["id"] if len(corpus) == 1 else "见当日已确定语料"}
结合近 7 天真实笔记与公理，只解释这条原句与近期真实经历的机制桥接。
只输出 JSON：{{"quote_id":"语料 id","bridge":"与近期真实经历的机制桥接","reason":"选择理由"}}。
没有相关记录时也要诚实说明通用定锚理由，不得编造用户经历。
近 7 天真实上下文：{json.dumps(context, ensure_ascii=False)}
当日已确定语料：{json.dumps(corpus, ensure_ascii=False)}"""

    @classmethod
    def _parse_daily_output(cls, text: str, corpus: list[dict]) -> tuple[dict, dict, str, str]:
        data = cls._model_json(text, "每日国学定锚")
        quote_id = str(data.get("quote_id", "")).strip()
        selected = next((item for item in corpus if item["id"] == quote_id), None)
        bridge, reason = str(data.get("bridge", "")).strip(), str(data.get("reason", "")).strip()
        if not selected or not bridge or not reason:
            raise DomainError("每日定锚必须使用有效原句并说明桥接与理由")
        return {**data, "quote_id": quote_id}, selected, bridge, reason

    def list_daily_guoxue(self) -> list[dict]:
        rows = self.db.fetch("SELECT * FROM guoxue_daily ORDER BY day DESC")
        return [self._daily_view(row) for row in rows]

    def today_anchor(self) -> dict:
        """Return today's real corpus anchor without invoking a model on a read path."""
        key = datetime.now().astimezone().date().isoformat()
        existing = self.db.one("SELECT * FROM guoxue_daily WHERE day=?", (key,))
        if existing:
            return {**self._daily_view(existing), "available": True}
        corpus = json.loads((PROJECT_ROOT / "config" / "guoxue_corpus.json").read_text(encoding="utf-8"))
        selected = self._anchor_for_day(key, corpus)
        return {"day": key, "id": key, **selected, "quote_id": selected["id"], "bridge": "", "reason": "",
                "available": True, "cached": False, "anchor_algorithm": "sha256-date-v1"}

    def record_daily_reflection(self, reflection: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "保存今日国学一行感悟")
        text = str(reflection).strip()
        if not text or len(text) > 500 or "\n" in text or "\r" in text:
            raise DomainError("今日国学感悟须为 1–500 字的一行文本")
        anchor = self.today_anchor()
        reflection_id = _id()
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO guoxue_reflections(id,node_id,classic,quote,reflection)
                VALUES (?,?,?,?,?)""", (reflection_id, anchor.get("context_node_id"), anchor["classic"],
                                         anchor["quote"], text))
            self.db.outbox(conn, "guoxue_reflection", reflection_id, "upsert", {"id": reflection_id})
            audit(conn, "record_capsule_guoxue_reflection", "guoxue_reflection", reflection_id, actor,
                  {"day": anchor["day"], "quote_id": anchor["quote_id"]})
        return {"id": reflection_id, "day": anchor["day"], "classic": anchor["classic"], "quote": anchor["quote"]}

    def _daily_view(self, row: dict) -> dict:
        view = dict(row)
        context = json.loads(view.pop("context_snapshot_json", None) or "{}")
        node_id = view.get("context_node_id")
        node = self.db.one("SELECT * FROM cognitive_nodes WHERE id=? AND revoked=0 AND deleted_at IS NULL", (node_id,)) if node_id else None
        source_ids = context.get("source_ids", [])
        node_ids = context.get("node_ids", [node_id or (context.get("node") or {}).get("id")])
        rejected_context = (context.get("source_count", 0) != len(source_ids) or
                            any(not self.db.one("SELECT id FROM sources WHERE id=? AND deleted_at IS NULL", (item,)) for item in source_ids) or
                            any(item and not self.db.one("SELECT id FROM cognitive_nodes WHERE id=? AND revoked=0 AND deleted_at IS NULL", (item,)) for item in node_ids))
        if rejected_context:
            view.update(bridge="", reason="")
        return {**view, "id": row["day"], "context_node_id": node_id if node else None, "context_node": node, "cached": True,
                "anchor_algorithm": context.get("anchor_algorithm", "legacy_model_grounded")}

    def ensure_daily_guoxue(self, day: str = "", skill_id: str | None = None, prefix_instruction: str = "") -> dict:
        try:
            target = date.fromisoformat(day) if day else datetime.now().astimezone().date()
        except ValueError as exc:
            raise DomainError("日期必须使用 YYYY-MM-DD") from exc
        key = target.isoformat()
        existing = self.db.one("SELECT * FROM guoxue_daily WHERE day=?", (key,))
        if existing:
            return self._daily_view(existing)
        cutoff = (target - timedelta(days=6)).isoformat()
        nodes = self.db.fetch("SELECT * FROM cognitive_nodes WHERE revoked=0 AND deleted_at IS NULL AND created_at>=? ORDER BY created_at DESC LIMIT 5", (cutoff,))
        sources = self.db.fetch("SELECT s.id,s.title,p.raw_content AS full_text,s.created_at FROM sources s JOIN source_payloads p ON p.source_id=s.id WHERE s.deleted_at IS NULL AND s.created_at>=? ORDER BY s.created_at DESC LIMIT 5", (cutoff,))
        current = self.db.one("SELECT id FROM skills_registry WHERE skill_key='guoxue_daily' AND is_current=1 AND enabled=1 AND deleted_at IS NULL ORDER BY rowid DESC LIMIT 1")
        selected_id = skill_id or (current or {}).get("id")
        skill_meta = self._resolve_skill("guoxue_daily", selected_id, prefix_instruction)
        skill = skill_meta["prompt"]
        corpus = json.loads((PROJECT_ROOT / "config" / "guoxue_corpus.json").read_text(encoding="utf-8"))
        anchored = self._anchor_for_day(key, corpus)
        context = {
            "nodes": [{"id": n["id"], "label": n["label"], "axiom": n["axiom"], "failure_boundary": n["failure_boundary"]} for n in nodes],
            "sources": [{"id": s["id"], "title": s["title"], "excerpt": (s["full_text"] or "")[:600]} for s in sources],
        }
        prompt = self._daily_prompt(skill, key, context, [anchored])
        from ..providers import ProviderError, ProviderRouter
        generated = ProviderRouter(self.db).generate("qingcheng", prompt, timeout=180)
        try:
            data, selected, bridge, reason = self._parse_daily_output(generated["text"], [anchored])
            quote_id = data["quote_id"]
        except Exception as exc:
            raise ProviderError(f"每日国学定锚输出未通过校验：{exc}") from exc
        snapshot = {"node_ids": [node["id"] for node in nodes], "source_ids": [source["id"] for source in sources],
                    "source_count": len(sources), "window_start": cutoff, "anchor_algorithm": "sha256-date-v1"}
        with self.db.transaction() as conn:
            saved = conn.execute(
                """INSERT INTO guoxue_daily(day,quote_id,classic,quote,bridge,reason,context_node_id,context_snapshot_json,skill_id,skill_version,prefix_instruction)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(day) DO NOTHING""",
                (key, quote_id, selected["classic"], selected["quote"], bridge, reason, nodes[0]["id"] if nodes else None,
                 json.dumps(snapshot, ensure_ascii=False), skill_meta.get("id"), skill_meta.get("version"), prefix_instruction.strip()),
            ).rowcount
            if saved:
                conn.execute(
                    """INSERT INTO skill_runs(id,skill_name,skill_id,skill_version,employee_id,entity_id,mode,provider,model,status,prompt_sha256,prefix_instruction,output_json)
                       VALUES (?,?,?,?,?,?,'model',?,?,'completed',?,?,?)""",
                    (_id(), "guoxue_daily", skill_meta.get("id"), skill_meta.get("version"), "qingcheng", key,
                     generated["provider"], generated["model"], hashlib.sha256(prompt.encode()).hexdigest(), prefix_instruction.strip(), json.dumps(data, ensure_ascii=False)),
                )
        row = self.db.one("SELECT * FROM guoxue_daily WHERE day=?", (key,))
        view = self._daily_view(row)
        if saved:
            view.update(cached=False, model_provider=generated["provider"], model_name=generated["model"])
        return view
