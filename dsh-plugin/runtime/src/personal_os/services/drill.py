from __future__ import annotations

import hashlib
import json
from difflib import SequenceMatcher

from ..db import LOCAL_DOCUMENT_PATH_PREFIX, utcnow
from ..human_gate import audit, require_human
from .base import DomainError, _id


class DrillService:
    """Human-marked Socratic drilling, editable thought trees, and challenges."""

    def mark_segment(self, segment_id: str, keyword: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "核心原句标红")
        if not keyword.strip():
            raise DomainError("标红关键词不能为空")
        marked_at = utcnow()
        with self.db.transaction() as conn:
            segment = conn.execute("SELECT source_id FROM current_segments WHERE id=?", (segment_id,)).fetchone()
            if not segment:
                raise DomainError("当前切片不存在")
            conn.execute("UPDATE segments SET marked_by_human=1,keyword=?,marked_at=? WHERE id=?", (keyword.strip(), marked_at, segment_id))
            conn.execute("UPDATE sources SET state='drilling' WHERE id=?", (segment["source_id"],))
            self.db.outbox(conn, "segment", segment_id, "human_mark", {"segment_id": segment_id, "keyword": keyword, "marked_by_human": True})
            audit(conn, "mark_segment", "segment", segment_id, actor)
        self._mirror_source(segment["source_id"], "human mark segment")
        return self.db.one("SELECT * FROM segments WHERE id=?", (segment_id,))

    def mark_text_selection(self, source_id: str, selected_text: str, keyword: str, human_token: str = "",
                            anchor_segment_id: str | None = None) -> dict:
        actor = require_human(human_token, "完整原文划词标红")
        selected = selected_text.strip()
        focus = keyword.strip()
        if not selected or not focus:
            raise DomainError("划词原文与关键词不能为空")
        if anchor_segment_id is not None and not isinstance(anchor_segment_id, str):
            raise DomainError("原文锚点必须是有效切片 ID")
        if focus not in selected:
            raise DomainError("标红关键词必须逐字来自当前选区")
        marked_at = utcnow()
        with self.db.transaction() as conn:
            payload = conn.execute("""SELECT p.raw_content,p.source_url FROM source_payloads p JOIN sources s ON s.id=p.source_id
                WHERE p.source_id=? AND s.deleted_at IS NULL""", (source_id,)).fetchone()
            if not payload:
                raise DomainError("素材原文不存在")
            offset = payload["raw_content"].find(selected)
            if offset < 0:
                raise DomainError("选区未逐字匹配完整原文，请重新划选")
            is_document = (payload["source_url"] or "").startswith(LOCAL_DOCUMENT_PATH_PREFIX)
            if is_document:
                timecode = self._document_selection_anchor(conn, source_id, selected, offset, anchor_segment_id)
                segment = conn.execute("""SELECT id,marked_by_human FROM current_segments WHERE source_id=? AND timecode=? AND content=?
                    AND (marked_by_human=0 OR keyword=?) ORDER BY marked_by_human DESC LIMIT 1""", (source_id, timecode, selected, focus)).fetchone()
                if segment and segment["marked_by_human"]:
                    return dict(conn.execute("SELECT * FROM segments WHERE id=?", (segment["id"],)).fetchone())
            else:
                timecode = f"SEL:{offset}"
                segment = conn.execute("SELECT id FROM current_segments WHERE source_id=? AND instr(content,?)>0 ORDER BY length(content) LIMIT 1",
                                       (source_id, selected)).fetchone()
            if segment:
                segment_id = segment["id"]
                conn.execute("UPDATE segments SET marked_by_human=1,keyword=?,marked_at=? WHERE id=?", (focus, marked_at, segment_id))
            else:
                segment_id = _id()
                conn.execute("INSERT INTO segments(id,source_id,timecode,content,marked_by_human,keyword,marked_at) VALUES (?,?,?,?,1,?,?)",
                             (segment_id, source_id, timecode, selected, focus, marked_at))
            conn.execute("UPDATE sources SET state='drilling' WHERE id=?", (source_id,))
            self.db.outbox(conn, "segment", segment_id, "human_mark", {"segment_id": segment_id, "keyword": focus, "marked_by_human": True})
            audit(conn, "mark_text_selection", "segment", segment_id, actor)
        self._mirror_source(source_id, "human mark full-text selection")
        return self.db.one("SELECT * FROM segments WHERE id=?", (segment_id,))

    @staticmethod
    def _document_selection_anchor(conn, source_id, selected, offset, anchor_segment_id) -> str:
        scoped = "AND id=?" if anchor_segment_id else ""
        params = (source_id, selected, anchor_segment_id) if anchor_segment_id else (source_id, selected)
        anchor = conn.execute(f"""SELECT timecode,content FROM current_segments WHERE source_id=? AND instr(content,?)>0
            AND timecode NOT LIKE 'SEL:%' {scoped} ORDER BY timecode LIMIT 1""", params).fetchone()
        if anchor:
            return f"SEL:{anchor['timecode']}:{anchor['content'].find(selected)}"
        if anchor_segment_id:
            raise DomainError("选区不属于当前的页码或章节锚点")
        return f"SEL:{offset}"

    def unmark_segment(self, segment_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "取消核心原句标红")
        with self.db.transaction() as conn:
            segment = conn.execute("SELECT source_id FROM current_segments WHERE id=?", (segment_id,)).fetchone()
            if not segment:
                raise DomainError("当前切片不存在")
            linked = conn.execute("SELECT id FROM drill_sessions WHERE segment_id=?", (segment_id,)).fetchone()
            node = conn.execute("SELECT id FROM cognitive_nodes WHERE segment_id=? AND revoked=0", (segment_id,)).fetchone()
            if linked or node:
                raise DomainError("该证据已产生思维树或公理，不能取消标红；请保留 L3 证据链")
            conn.execute("UPDATE segments SET marked_by_human=0,keyword=NULL,marked_at=NULL WHERE id=?", (segment_id,))
            self.db.outbox(conn, "segment", segment_id, "human_unmark", {"segment_id": segment_id, "marked_by_human": False})
            audit(conn, "unmark_segment", "segment", segment_id, actor)
        self._mirror_source(segment["source_id"], "human unmark segment")
        return self.db.one("SELECT * FROM segments WHERE id=?", (segment_id,))

    def drill_down(self, segment_id: str, answer: str = "", branch_id: str | None = None,
                   use_model: bool = True, skill_id: str | None = None,
                   prefix_instruction: str = "") -> dict:
        segment = self.db.one("SELECT s.*,src.title FROM segments s JOIN sources src ON src.id=s.source_id WHERE s.id=? AND src.deleted_at IS NULL", (segment_id,))
        if not segment:
            raise DomainError("切片不存在")
        if not segment["marked_by_human"]:
            raise DomainError("请先由你主动标红，再刨根问底")
        existing = self.db.one("SELECT * FROM drill_sessions WHERE segment_id=?", (segment_id,))
        if existing and not answer.strip() and not branch_id and not skill_id and not prefix_instruction.strip():
            return self._drill_payload(segment_id, segment["keyword"] or segment["content"][:24])
        keyword = segment["keyword"] or segment["content"][:24]
        parent = self.db.one("SELECT text FROM drill_branches WHERE id=?", (branch_id,)) if branch_id else None
        candidates, question, provenance = self._mingli_plan(
            keyword, answer, parent["text"] if parent else "", use_model, segment["content"],
            skill_id, prefix_instruction, segment_id,
        )
        with self.db.transaction() as conn:
            active = conn.execute("""SELECT 1 FROM segments g JOIN sources s ON s.id=g.source_id
                WHERE g.id=? AND s.deleted_at IS NULL AND g.marked_by_human=1""", (segment_id,)).fetchone()
            if not active:
                raise DomainError("原文证据已变更或移入回收箱，未保存思维树")
            session = conn.execute("SELECT * FROM drill_sessions WHERE segment_id=?", (segment_id,)).fetchone()
            if not session:
                session_id = _id()
                conn.execute(
                    """INSERT INTO drill_sessions(id,segment_id,question,skill_name,skill_version,model_used,
                       model_provider,model_name,model_status,model_error,selected_skill_id,prefix_instruction)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (session_id, segment_id, question, provenance["skill_name"], provenance["skill_version"], provenance["model_used"], provenance.get("model_provider"), provenance.get("model_name"), provenance["model_status"], provenance.get("model_error"), provenance.get("skill_id"), provenance.get("prefix_instruction", "")),
                )
                self._grow_drill_branches(conn, session_id, keyword, "root", candidates)
            else:
                session_id = session["id"]
                if branch_id:
                    owned = conn.execute("SELECT id FROM drill_branches WHERE id=? AND session_id=?", (branch_id, session_id)).fetchone()
                    if not owned:
                        raise DomainError("思维树分支不属于当前切片")
                conn.execute("""UPDATE drill_sessions SET question=?,skill_name=?,skill_version=?,model_used=?,model_provider=?,
                    model_name=?,model_status=?,model_error=?,selected_skill_id=?,prefix_instruction=?,updated_at=? WHERE id=?""",
                    (question, provenance["skill_name"], provenance["skill_version"], provenance["model_used"], provenance.get("model_provider"), provenance.get("model_name"), provenance["model_status"], provenance.get("model_error"), provenance.get("skill_id"), provenance.get("prefix_instruction", ""), utcnow(), session_id))
                self._grow_drill_branches(conn, session_id, keyword, branch_id or "root", candidates)
            self.db.outbox(conn, "drill_session", session_id, "upsert", {"session_id": session_id})
        return self._drill_payload(segment_id, keyword)

    def _mingli_plan(self, keyword: str, answer: str, parent: str, use_model: bool,
                     segment_content: str = "", skill_id: str | None = None,
                     prefix_instruction: str = "", segment_id: str = "") -> tuple[list[dict], str, dict]:
        if not use_model:
            raise DomainError("本地模板追问已移除；请使用真实模型，不会静默降级")
        dispatch = self._resolve_skill("mingli", skill_id, prefix_instruction)
        skill, version = dispatch["prompt"], dispatch["version"]
        employee_id = dispatch["employee_id"]
        axioms = self.db.fetch("SELECT label,axiom,failure_boundary FROM cognitive_nodes WHERE revoked=0 AND deleted_at IS NULL AND kind='verified' ORDER BY created_at DESC LIMIT 20")
        prompt = self._mingli_prompt(skill, keyword, segment_content, parent, answer, axioms)
        from ..providers import ProviderError, ProviderRouter
        from .telemetry import Telemetry
        generated = None
        try:
            generated = Telemetry(self.db).llm_call(operation="drill.socratic", prompt=prompt,
                prompt_version=f"drill.socratic.{version}", skill_id=dispatch["id"], skill_version=version,
                object_type="segment", object_id=segment_id,
                invoke=lambda: ProviderRouter(self.db).generate(employee_id, prompt, timeout=180))
            parsed = self._parse_mingli_output(generated["text"])
            question, candidates = parsed["question"], parsed["branches"]
        except Exception as exc:
            self.db.execute(
                """INSERT INTO skill_runs(id,skill_name,employee_id,entity_id,mode,provider,model,status,
                   prompt_sha256,output_json,error,skill_id,skill_version,prefix_instruction)
                   VALUES (?,?,?,?,'model',?,?,'failed',?,?,?,?,?,?)""",
                (_id(), dispatch["name"], employee_id, keyword, generated.get("provider") if generated else None,
                 generated.get("model") if generated else None, hashlib.sha256(prompt.encode()).hexdigest(), "{}",
                 str(exc)[:1600], dispatch["id"], version, dispatch["prefix_instruction"]),
            )
            if isinstance(exc, ProviderError):
                raise
            raise ProviderError(f"明理真实模型输出未通过校验：{exc}") from exc
        self.db.execute(
            """INSERT INTO skill_runs(id,skill_name,employee_id,entity_id,mode,provider,model,status,
               prompt_sha256,output_json,error,skill_id,skill_version,prefix_instruction)
               VALUES (?,?,?,?,'model',?,?,'completed',?,?,NULL,?,?,?)""",
            (_id(), dispatch["name"], employee_id, keyword, generated["provider"], generated["model"],
             hashlib.sha256(prompt.encode()).hexdigest(), json.dumps({"question": question, "branches": candidates}, ensure_ascii=False),
             dispatch["id"], version, dispatch["prefix_instruction"]),
        )
        provenance = {"skill_name": dispatch["name"], "skill_id": dispatch["id"], "prefix_instruction": dispatch["prefix_instruction"], "skill_version": version, "model_used": True, "model_status": "completed", "model_provider": generated["provider"], "model_name": generated["model"], "trace_id": generated["trace_id"]}
        return candidates, question, provenance

    @staticmethod
    def _mingli_prompt(skill: str, keyword: str, segment_content: str, parent: str, answer: str, axioms: list[dict]) -> str:
        return f"""{skill}

任务：明理真实 AI 苏格拉底追问。根据当前语境与历史公理，找出底层机制，不复用套话。
只输出一个 JSON 对象，不要 Markdown：
{{"question":"一个且仅一个直击机制的苏格拉底问题","branches":[{{"type":"pseudo","label":"伪原因","text":"贴合语境的伪原因"}},{{"type":"mechanism","label":"真机制候选","text":"贴合语境的机制候选"}},{{"type":"counterexample","label":"失效边界反例","text":"假设：能挑战机制的具体反例"}}]}}
严格要求：question 只能有一个问号；branches 恰好三条且 type 不重复；每条必须回应当前原文和用户回答，禁止“大家都这样做”“形成闭环才可能”等通用套话；不得替用户确认公理或拍板。counterexample 分支的 text 必须以“假设：”或“设想：”开头，禁止虚构真实机构、人物、年份、统计数字、观察结论或来源。
人工标红词：{keyword}
人工标红原文：{segment_content}
上一层分支：{parent}
用户本次回答：{answer}
历史有效公理库（仅供发现冲突和边界，不得当作新结论）：{json.dumps(axioms, ensure_ascii=False)}"""

    @classmethod
    def _parse_mingli_output(cls, text: str) -> dict:
        data = cls._model_json(text, "明理")
        question = str(data.get("question", "")).strip()
        if not question or question.count("？") + question.count("?") != 1:
            raise DomainError("明理必须每次只返回一个问题")
        required = {"pseudo", "mechanism", "counterexample"}
        raw_branches = data.get("branches")
        if not isinstance(raw_branches, list) or len(raw_branches) != 3:
            raise DomainError("明理模型必须恰好返回三条思维树分支")
        branches = []
        for item in raw_branches:
            if isinstance(item, dict) and item.get("type") in required and str(item.get("text", "")).strip():
                branches.append({"type": item["type"], "label": str(item.get("label") or item["type"]), "text": str(item["text"]).strip()})
        if len(branches) != 3 or {item["type"] for item in branches} != required:
            raise DomainError("明理模型缺少伪原因、真机制或反例分支，或类型重复")
        counterexample = next(item["text"] for item in branches if item["type"] == "counterexample")
        if not counterexample.startswith(("假设", "设想")):
            raise DomainError("明理反例必须明确标注为假设或设想，不能伪装成已观察事实")
        return {"question": question, "branches": branches}

    def challenge_axiom(self, segment_id: str, draft: str) -> dict:
        segment = self.db.one("SELECT * FROM segments WHERE id=? AND marked_by_human=1", (segment_id,))
        if not segment:
            raise DomainError("请先由你标红，再让明理挑战公理草稿")
        if not draft.strip():
            raise DomainError("请先写下你的公理草稿，再请求反例挑战")
        skill, _ = self._skill_prompt("mingli")
        axioms = self.db.fetch("SELECT label,axiom,failure_boundary FROM cognitive_nodes WHERE revoked=0 AND deleted_at IS NULL AND kind='verified' ORDER BY created_at DESC LIMIT 20")
        prompt = f"""{skill}

任务：反例挑战。针对用户尚未入网的公理草稿，找具体漏洞、逻辑或思想实验反例和适用边界，不替用户改写或拍板。
只输出 JSON：{{"challenge":"最关键漏洞","counterexample":"假设：……","boundary":"成立与失效的边界"}}。三项都必须紧扣草稿与原文，禁止通用套话。counterexample 字段必须以“假设：”或“设想：”开头，不得编造真实机构、人物、平台、年份、统计数字、已观察结果或来源；没有真实证据时只能做明确标注的思想实验，不得写成事实。
标红原文：{segment['content']}
公理草稿：{draft.strip()}
历史有效公理：{json.dumps(axioms, ensure_ascii=False)}"""
        from ..providers import ProviderError, ProviderRouter
        from .telemetry import Telemetry
        generated = Telemetry(self.db).llm_call(operation="drill.counterexample", prompt=prompt,
            prompt_version="drill.counterexample.v1", object_type="segment", object_id=segment_id,
            invoke=lambda: ProviderRouter(self.db).generate("mingli", prompt, timeout=180))
        try:
            data = self._model_json(generated["text"], "明理反例挑战")
            result = {key: str(data.get(key, "")).strip() for key in ("challenge", "counterexample", "boundary")}
            if any(not value for value in result.values()):
                raise DomainError("反例挑战缺少漏洞、反例或边界")
            if not result["counterexample"].startswith(("假设", "设想")):
                raise DomainError("反例必须明确标注为假设或设想，不能伪装成已观察事实")
        except Exception as exc:
            raise ProviderError(f"明理反例挑战输出未通过校验：{exc}") from exc
        self.db.execute("INSERT INTO skill_runs(id,skill_name,employee_id,entity_id,mode,provider,model,status,prompt_sha256,output_json) VALUES (?,?,?,?,'model',?,?,'completed',?,?)", (_id(), "mingli", "mingli", segment_id, generated["provider"], generated["model"], hashlib.sha256(prompt.encode()).hexdigest(), json.dumps(result, ensure_ascii=False)))
        return {**result, "model_used": True, "model_provider": generated["provider"], "model_name": generated["model"], "latency_ms": generated.get("latency_ms"), "trace_id": generated["trace_id"]}

    @staticmethod
    def _grow_drill_branches(conn, session_id: str, keyword: str, parent_id: str, candidates: list[dict]) -> None:
        position = conn.execute("SELECT COALESCE(MAX(position),-1)+1 FROM drill_branches WHERE session_id=? AND parent_id=?", (session_id, parent_id)).fetchone()[0]
        statuses = {"pseudo": "待你划除或保留", "mechanism": "待你补全", "counterexample": "反例挑战"}
        for offset, branch in enumerate(candidates):
            conn.execute(
                "INSERT INTO drill_branches(id,session_id,parent_id,type,label,text,status,position) VALUES (?,?,?,?,?,?,?,?)",
                (_id(), session_id, parent_id, branch["type"], branch["label"], branch["text"], statuses[branch["type"]], position + offset),
            )

    def _drill_payload(self, segment_id: str, keyword: str) -> dict:
        session = self.db.one("SELECT * FROM drill_sessions WHERE segment_id=?", (segment_id,))
        branches = self.db.fetch("SELECT * FROM drill_branches WHERE session_id=? ORDER BY created_at,position", (session["id"],))
        conflicts = []
        for node in self.db.fetch("SELECT id,label,axiom FROM cognitive_nodes WHERE revoked=0 AND deleted_at IS NULL"):
            ratio = SequenceMatcher(None, keyword, node["axiom"]).ratio()
            if ratio > 0.55:
                conflicts.append({"node_id": node["id"], "label": node["label"], "similarity": round(ratio, 2)})
        trace = self.db.one("SELECT trace_id FROM interaction_traces WHERE object_type='segment' AND object_id=? ORDER BY created_at DESC LIMIT 1", (segment_id,))
        return {"session_id": session["id"], "segment_id": segment_id, "question": session["question"], "branches": branches, "conflicts": conflicts, "axiom_status": "未入网：最终措辞必须由你确认", "skill_name": session["skill_name"], "skill_version": session["skill_version"], "skill_id": session["selected_skill_id"], "prefix_instruction": session["prefix_instruction"], "model_used": bool(session["model_used"]), "model_provider": session["model_provider"], "model_name": session["model_name"], "model_status": session["model_status"], "model_error": session["model_error"], "trace_id": trace["trace_id"] if trace else None}

    def latest_drill_for_source(self, source_id: str) -> dict | None:
        row = self.db.one(
            """SELECT s.id AS segment_id,s.keyword FROM drill_sessions d
               JOIN current_segments s ON s.id=d.segment_id JOIN sources src ON src.id=s.source_id
               WHERE s.source_id=? AND src.deleted_at IS NULL
               ORDER BY d.updated_at DESC,d.created_at DESC LIMIT 1""",
            (source_id,),
        )
        if not row:
            return None
        return self._drill_payload(row["segment_id"], row["keyword"] or "核心判断")

    def update_drill_branch(self, branch_id: str, action: str, text: str = "", human_token: str = "") -> dict:
        actor = require_human(human_token, "思维树划除、补全与分叉")
        branch = self.db.one("SELECT b.*,s.segment_id,g.keyword FROM drill_branches b JOIN drill_sessions s ON s.id=b.session_id JOIN segments g ON g.id=s.segment_id WHERE b.id=?", (branch_id,))
        if not branch:
            raise DomainError("思维树分支不存在")
        if action == "strike":
            if branch["type"] != "pseudo":
                raise DomainError("只有伪原因分支需要由你手动划除")
            with self.db.transaction() as conn:
                conn.execute("UPDATE drill_branches SET status='已划除',updated_at=? WHERE id=?", (utcnow(), branch_id))
                audit(conn, "drill_strike", "drill_branch", branch_id, actor)
        elif action == "keep":
            with self.db.transaction() as conn:
                conn.execute("UPDATE drill_branches SET status='已保留',updated_at=? WHERE id=?", (utcnow(), branch_id))
                audit(conn, "drill_keep", "drill_branch", branch_id, actor)
        elif action == "complete":
            if branch["type"] != "mechanism" or not text.strip():
                raise DomainError("请由你补全真机制的具体内容")
            with self.db.transaction() as conn:
                conn.execute("UPDATE drill_branches SET text=?,status='已补全',updated_at=? WHERE id=?", (text.strip(), utcnow(), branch_id))
                audit(conn, "drill_complete", "drill_branch", branch_id, actor)
        elif action == "fork":
            with self.db.transaction() as conn:
                conn.execute("UPDATE drill_branches SET status='已分叉',updated_at=? WHERE id=?", (utcnow(), branch_id))
                audit(conn, "drill_fork", "drill_branch", branch_id, actor)
            return self.drill_down(branch["segment_id"], text.strip() or branch["text"], branch_id)
        else:
            raise DomainError("action 仅支持 strike / keep / complete / fork")
        with self.db.transaction() as conn:
            self.db.outbox(conn, "drill_session", branch["session_id"], "upsert", {"session_id": branch["session_id"]})
        return self._drill_payload(branch["segment_id"], branch["keyword"] or "核心判断")
