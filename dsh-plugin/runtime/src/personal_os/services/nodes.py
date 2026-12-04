from __future__ import annotations

import hashlib
import json

from ..config import PROJECT_ROOT
from ..human_gate import audit, require_human
from .practices import insert_practice
from .base import DomainError, _id


class NodesService:
    """Human-approved cognitive nodes, real Guoxue collision, and revocation."""

    def recommend_guoxue(self, node_id: str, other_node_id: str = "") -> dict:
        ids = [node_id] + ([other_node_id] if other_node_id else [])
        nodes = [self.db.one("SELECT * FROM cognitive_nodes WHERE id=? AND revoked=0", (item,)) for item in ids]
        if any(not node for node in nodes):
            raise DomainError("对撞公理不存在或已撤回")
        corpus = json.loads((PROJECT_ROOT / "config" / "guoxue_corpus.json").read_text(encoding="utf-8"))
        skill, _ = self._skill_prompt("qingcheng")
        prompt = f"""{skill}

任务：国学对撞推荐。阅读当前公理，从给定的已校核经典语料中选择最相关的一条，并解释它与公理的现代桥接关系。
只输出 JSON：{{"quote_id":"语料中的 id","bridge":"现代语境桥接解释","reason":"为什么这一句话最相关"}}。
必须原样选择一个给定 quote_id，不得创作、改写或伪造古文；bridge 要指出相似机制和关键差异，不得替用户写最终认知增量。
当前公理：{json.dumps([{'label': node['label'], 'axiom': node['axiom'], 'failure_boundary': node['failure_boundary']} for node in nodes], ensure_ascii=False)}
已校核语料：{json.dumps(corpus, ensure_ascii=False)}"""
        from ..providers import ProviderError, ProviderRouter
        generated = ProviderRouter(self.db).generate("qingcheng", prompt, timeout=180)
        try:
            data = self._model_json(generated["text"], "清澄国学推荐")
            quote_id = str(data.get("quote_id", "")).strip()
            selected = next((item for item in corpus if item["id"] == quote_id), None)
            bridge, reason = str(data.get("bridge", "")).strip(), str(data.get("reason", "")).strip()
            if not selected or not bridge or not reason:
                raise DomainError("推荐必须引用有效语料并给出现代桥接与理由")
        except Exception as exc:
            raise ProviderError(f"清澄国学推荐输出未通过校验：{exc}") from exc
        result = {"quote_id": quote_id, "classic": selected["classic"], "quote": selected["quote"], "bridge": bridge, "reason": reason}
        reflection_id = _id()
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO guoxue_reflections(id,node_id,other_node_id,classic,quote,reflection) VALUES (?,?,?,?,?,?)", (reflection_id, node_id, other_node_id or None, selected["classic"], selected["quote"], f"{bridge}\n\n{reason}"))
            self.db.outbox(conn, "guoxue_reflection", reflection_id, "upsert", {"id": reflection_id})
            conn.execute("INSERT INTO skill_runs(id,skill_name,employee_id,entity_id,mode,provider,model,status,prompt_sha256,output_json) VALUES (?,?,?,?,'model',?,?,'completed',?,?)", (_id(), "qingcheng", "qingcheng", node_id, generated["provider"], generated["model"], hashlib.sha256(prompt.encode()).hexdigest(), json.dumps(result, ensure_ascii=False)))
        return {**result, "id": reflection_id, "model_used": True, "model_provider": generated["provider"], "model_name": generated["model"], "latency_ms": generated.get("latency_ms")}

    def create_cognitive_node(self, data: dict, human_token: str = "") -> dict:
        actor = require_human(human_token, "第一性原理最终措辞入网")
        if not data.get("axiom", "").strip():
            raise DomainError("最终公理文案不能为空")
        node_id = _id()
        parent_ids = list(dict.fromkeys(data.get("parent_node_ids") or []))
        if len(parent_ids) > 2:
            raise DomainError("对撞父节点必须是当前有效的认知节点，且最多两个")
        fields = {
            "id": node_id,
            "quadrant": data.get("quadrant", "left"),
            "label": data.get("label", "未命名公理"),
            "kind": data.get("kind", "hypothesis"),
            "axiom": data["axiom"].strip(),
            "failure_boundary": data.get("failure_boundary", ""),
            "confidence": int(data.get("confidence", 50)),
            "human_edit_ratio": float(data.get("human_edit_ratio", 1.0)),
            "source_id": data.get("source_id"),
            "segment_id": data.get("segment_id"),
            "guoxue_classic": data.get("guoxue_classic"),
            "guoxue_quote": data.get("guoxue_quote"),
            "pseudo_action": data.get("pseudo_action"),
        }
        with self.db.transaction() as conn:
            for parent_id in parent_ids:
                if not conn.execute("SELECT id FROM cognitive_nodes WHERE id=? AND revoked=0 AND deleted_at IS NULL", (parent_id,)).fetchone():
                    raise DomainError("对撞父节点已撤回、移动到回收箱或不存在")
            if fields["source_id"] and not conn.execute(
                "SELECT id FROM sources WHERE id=? AND deleted_at IS NULL", (fields["source_id"],)
            ).fetchone():
                raise DomainError("原文已移动到回收箱或不存在")
            if fields["segment_id"]:
                segment = conn.execute(
                    """SELECT g.source_id FROM current_segments g JOIN sources s ON s.id=g.source_id
                       WHERE g.id=? AND s.deleted_at IS NULL""", (fields["segment_id"],)
                ).fetchone()
                if segment is None or (fields["source_id"] and fields["source_id"] != segment["source_id"]):
                    raise DomainError("请选择该素材的当前原文切片")
            conn.execute(
                """INSERT INTO cognitive_nodes(id,quadrant,label,kind,axiom,failure_boundary,confidence,human_edit_ratio,source_id,segment_id,guoxue_classic,guoxue_quote,pseudo_action)
                   VALUES (:id,:quadrant,:label,:kind,:axiom,:failure_boundary,:confidence,:human_edit_ratio,:source_id,:segment_id,:guoxue_classic,:guoxue_quote,:pseudo_action)""",
                fields,
            )
            for parent_id in parent_ids:
                conn.execute(
                    "INSERT INTO cognitive_edges(id,from_node_id,to_node_id,relation_type) VALUES (?,?,?,?)",
                    (_id(), parent_id, node_id, "guoxue" if fields["guoxue_quote"] else "collide"),
                )
            if fields["kind"] == "delta" and fields["guoxue_quote"]:
                reflection_id = _id()
                conn.execute(
                    "INSERT INTO guoxue_reflections(id,node_id,other_node_id,classic,quote,reflection) VALUES (?,?,?,?,?,?)",
                    (reflection_id, node_id, parent_ids[0] if parent_ids else None, fields["guoxue_classic"] or "", fields["guoxue_quote"], fields["axiom"]),
                )
                self.db.outbox(conn, "guoxue_reflection", reflection_id, "upsert", {"id": reflection_id})
            if str(data.get("practice_experiment", "")).strip():
                insert_practice(conn, node_id, str(data["practice_experiment"]))
            self.db.outbox(conn, "cognitive_node", node_id, "upsert", fields)
            audit(conn, "create_cognitive_node", "cognitive_node", node_id, actor, {"parent_node_ids": parent_ids})
        self.store.write("nodes", node_id, fields, f"# {fields['label']}\n\n{fields['axiom']}\n\n## 失效边界\n\n{fields['failure_boundary'] or '待补全'}")
        self.store.snapshot("human approve cognitive node")
        return self.db.one("SELECT * FROM cognitive_nodes WHERE id=?", (node_id,))

    def list_nodes(self, include_revoked: bool = False, *, node_id: str | None = None) -> list[dict]:
        where = "WHERE deleted_at IS NULL" if include_revoked else "WHERE revoked=0 AND deleted_at IS NULL"
        scope, params = (" AND id=?", (node_id,)) if node_id is not None else ("", ())
        return self.db.fetch(f"SELECT * FROM cognitive_nodes {where}{scope} ORDER BY created_at DESC", params)

    def revoke_cognitive_node(self, node_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "公理撤回")
        node = self.db.one("SELECT * FROM cognitive_nodes WHERE id=?", (node_id,))
        if not node:
            raise DomainError("认知节点不存在")
        with self.db.transaction() as conn:
            conn.execute("UPDATE cognitive_nodes SET revoked=1 WHERE id=?", (node_id,))
            removed = conn.execute(
                "DELETE FROM context_segments WHERE node_id=? OR content LIKE ? OR content LIKE ?",
                (node_id, f"%{node['axiom']}%", f"%{node['label']}%"),
            ).rowcount
            self.db.outbox(conn, "cognitive_node", node_id, "revoke", {"id": node_id, "revoked": True})
            audit(conn, "revoke_cognitive_node", "cognitive_node", node_id, actor, {"removed_segments": removed})
        node = self.db.one("SELECT * FROM cognitive_nodes WHERE id=?", (node_id,))
        self.store.write("nodes", node_id, node, f"# {node['label']}（已撤回）\n\n{node['axiom']}")
        self.store.snapshot("human revoke cognitive node")
        remaining = self.db.one("SELECT COUNT(*) c FROM context_segments WHERE node_id=? OR content LIKE ?", (node_id, f"%{node['axiom']}%"))["c"]
        return {"id": node_id, "revoked": True, "employee_memory": "removed" if remaining == 0 else "partial", "removed_segments": removed, "remaining_segments": remaining}
