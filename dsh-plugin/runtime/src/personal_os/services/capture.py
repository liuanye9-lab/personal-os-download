from __future__ import annotations

import hashlib
import json
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from sqlite3 import Connection
from typing import Callable

from ..db import LOCAL_DOCUMENT_PATH_PREFIX, utcnow
from .base import DomainError, _id

_ACTIVE_ATTEMPT = """source_id=? AND processing_state='processing' AND updated_at=?
    AND EXISTS(SELECT 1 FROM sources s WHERE s.id=source_payloads.source_id AND s.deleted_at IS NULL)"""


class CaptureService:
    """Capture, real Qingcheng distillation, source reads, and cold archival."""

    def default_dispatch(self) -> dict:
        row = self.db.one("SELECT skill_id,prefix_instruction FROM capsule_capture_defaults WHERE singleton=1")
        if not row or not (row["skill_id"] or row["prefix_instruction"].strip()):
            return {"skill_id": None, "prefix_instruction": ""}
        dispatch = self._resolve_skill("qingcheng", row["skill_id"], row["prefix_instruction"])
        return {"skill_id": dispatch["id"], "prefix_instruction": dispatch["prefix_instruction"]}

    def capture_source(self, title: str, domain: str, channel: str = "local", content: str = "", defer_segmentation: bool = False,
                       skill_id: str | None = None, prefix_instruction: str = "", *, source_id: str | None = None,
                       source_url: str | None = None) -> dict:
        if len(prefix_instruction) > 4000:
            raise DomainError("本次前缀最多 4000 字符")
        dispatch = self._resolve_skill("qingcheng", skill_id, prefix_instruction) if skill_id or prefix_instruction.strip() else {"id": None, "prefix_instruction": ""}
        if not title.strip() or not domain.strip():
            raise DomainError("title 与 domain 不能为空")
        if channel not in {"feishu", "web", "local", "capsule"}:
            raise DomainError("channel 仅支持 feishu / web / local / capsule")
        if not defer_segmentation:
            failed = self.db.one(
                """SELECT s.id,s.state FROM sources s JOIN source_payloads p ON p.source_id=s.id
                   WHERE s.title=? AND s.domain=? AND s.channel=? AND p.raw_content=? AND p.processing_state='failed'
                     AND s.deleted_at IS NULL
                   ORDER BY s.created_at DESC LIMIT 1""",
                (title.strip(), domain.strip(), channel, content),
            )
            if failed:
                source_id, state = failed["id"], failed["state"]
                try:
                    processed = self.process_capture(source_id, skill_id, prefix_instruction)
                    processing_error = ""
                except (RuntimeError, ValueError, TypeError, KeyError) as exc:
                    processing_error = str(exc)
                    processed = {"source_id": source_id, "state": "failed", "model_used": False, "error": processing_error}
                self._mirror_source(source_id, "retry failed capture")
                quota = self.db.one("SELECT COUNT(*) n FROM sources WHERE daily_quota_date=? AND state='todo'", (datetime.now(timezone.utc).date().isoformat(),))["n"]
                result = {
                    "id": source_id, "state": state, "processing_state": processed.get("state"),
                    "receipt": "清澄真实模型处理失败，原文已保留：" + processing_error if processing_error else "已重试原失败记录，由清澄真实模型提炼",
                    "processing": "failed" if processing_error else "completed", "quota": min(quota, 2), "daily_limit": 2,
                    "retried_failed_capture": True,
                }
                result.update({"suggested_domain": processed.get("suggested_domain"), "insight": processed.get("insight"), "model_used": processed.get("model_used", False), "model_provider": processed.get("model_provider"), "model_name": processed.get("model_name"), "trace_id": processed.get("trace_id"), "ai_reference_count": processed.get("ai_references")})
                return result
        source_id = source_id or _id()
        today = datetime.now(timezone.utc).date().isoformat()
        with self.db.transaction() as conn:
            quota = conn.execute("SELECT COUNT(*) FROM sources WHERE daily_quota_date=? AND state='todo'", (today,)).fetchone()[0]
            state = "todo" if quota < 2 else "cold"
            conn.execute(
                "INSERT INTO sources(id,title,domain,channel,state,daily_quota_date,cold_archived_at) VALUES (?,?,?,?,?,?,?)",
                (source_id, title.strip(), domain.strip(), channel, state, today, utcnow() if state == "cold" else None),
            )
            conn.execute("""INSERT INTO source_payloads(source_id,raw_content,processing_state,selected_skill_id,prefix_instruction,source_url)
                VALUES (?,?,'pending',?,?,?)""", (source_id, content, dispatch["id"], dispatch["prefix_instruction"], source_url))
            self.db.outbox(conn, "source", source_id, "upsert", {"id": source_id, "title": title, "domain": domain, "state": state})
        processed = None
        processing_error = ""
        if not defer_segmentation:
            try:
                processed = self.process_capture(source_id, skill_id, prefix_instruction)
            except (RuntimeError, ValueError, TypeError, KeyError) as exc:
                processing_error = str(exc)
                processed = {"source_id": source_id, "state": "failed", "model_used": False, "error": processing_error}
        self._mirror_source(source_id, "capture source")
        receipt = "原文已保存，等待运行清澄" if defer_segmentation else f"清澄真实模型处理失败，原文已保留：{processing_error}" if processing_error else "已由清澄真实模型提炼" if content.strip() else "无原文，仅完成入库"
        result = {"id": source_id, "state": state, "processing_state": processed.get("state") if processed else "pending", "receipt": receipt, "processing": "qingcheng_async" if defer_segmentation else "failed" if processing_error else "completed", "quota": min(quota + 1, 2), "daily_limit": 2}
        if processed:
            result.update({"suggested_domain": processed.get("suggested_domain"), "insight": processed.get("insight"), "model_used": processed.get("model_used", False), "model_provider": processed.get("model_provider"), "model_name": processed.get("model_name"), "trace_id": processed.get("trace_id"), "ai_reference_count": processed.get("ai_references")})
        return result

    @staticmethod
    def _retire_unmarked_segments(conn, source_id: str) -> None:
        conn.execute(
            """UPDATE segments SET retired_at=?
               WHERE source_id=? AND retired_at IS NULL AND COALESCE(marked_by_human,0)=0
                 AND (EXISTS(SELECT 1 FROM decision_evidences WHERE segment_id=segments.id)
                      OR EXISTS(SELECT 1 FROM cognitive_nodes WHERE segment_id=segments.id)
                      OR EXISTS(SELECT 1 FROM drill_sessions WHERE segment_id=segments.id))""",
            (utcnow(), source_id),
        )
        conn.execute(
            "DELETE FROM segments WHERE source_id=? AND retired_at IS NULL AND COALESCE(marked_by_human,0)=0",
            (source_id,),
        )

    def update_source(self, source_id: str, title: str, domain: str, content: str) -> dict:
        """Edit a source without invalidating human-marked L3 evidence."""
        if not title.strip() or not domain.strip():
            raise DomainError("title 与 domain 不能为空")
        with self.db.transaction() as conn:
            source = conn.execute("SELECT * FROM sources WHERE id=? AND deleted_at IS NULL", (source_id,)).fetchone()
            payload = conn.execute("SELECT * FROM source_payloads WHERE source_id=?", (source_id,)).fetchone()
            if not source or not payload:
                raise DomainError("素材原文不存在")
            content_changed = content != payload["raw_content"]
            private_document = (payload["source_url"] or "").startswith(LOCAL_DOCUMENT_PATH_PREFIX)
            if content_changed and private_document:
                raise DomainError("本地文档原文保持不变，请在独立笔记中编辑或上传新版本")
            if content_changed and conn.execute("SELECT 1 FROM current_segments WHERE source_id=? AND marked_by_human=1 LIMIT 1", (source_id,)).fetchone():
                raise DomainError("该笔记已有人工标红证据，不能覆盖原文；请新建笔记保留新的表述")
            conn.execute("UPDATE sources SET title=?,domain=?,suggested_category_id=NULL WHERE id=?", (title.strip(), domain.strip(), source_id))
            if content_changed:
                self._retire_unmarked_segments(conn, source_id)
                conn.execute(
                    """UPDATE source_payloads SET raw_content=?,processing_state='pending',skill_version=NULL,
                       suggested_domain=NULL,insight=NULL,distillation_json=NULL,model_provider=NULL,model_name=NULL,error=NULL,updated_at=? WHERE source_id=?""",
                    (content, utcnow(), source_id),
                )
            if not private_document:
                self.db.outbox(conn, "source", source_id, "upsert", {"id": source_id, "title": title.strip(), "domain": domain.strip(), "state": source["state"]})
        self._mirror_source(source_id, "update source note")
        return {"id": source_id, "state": source["state"], "content_changed": content_changed, "processing_state": "pending" if content_changed else payload["processing_state"]}

    def process_capture(self, source_id: str, skill_id: str | None = None,
                        prefix_instruction: str = "", force: bool = False,
                        *, on_claim: Callable[[Connection, str], None] | None = None) -> dict:
        allowed_states = "('pending','failed','ready')" if force else "('pending','failed')"
        with self.db.transaction() as conn:
            payload = conn.execute("""SELECT p.*,s.title,s.domain FROM source_payloads p
                JOIN sources s ON s.id=p.source_id WHERE p.source_id=? AND s.deleted_at IS NULL""", (source_id,)).fetchone()
            if not payload:
                raise DomainError("素材原文不存在")
            if payload["processing_state"] == "ready" and not force:
                count = conn.execute("SELECT COUNT(*) FROM current_segments WHERE source_id=?", (source_id,)).fetchone()[0]
                return {"source_id": source_id, "state": "ready", "segments": count, "suggested_domain": payload["suggested_domain"], "model_provider": payload["model_provider"], "model_name": payload["model_name"]}
            started_at = utcnow()
            claimed = conn.execute(
                f"UPDATE source_payloads SET processing_state='processing',error=NULL,updated_at=? WHERE source_id=? AND processing_state IN {allowed_states}",
                (started_at, source_id),
            ).rowcount
            if claimed and on_claim:
                on_claim(conn, started_at)
            if claimed and not payload["raw_content"].strip():
                conn.execute("UPDATE source_payloads SET processing_state='ready',updated_at=? WHERE source_id=?", (utcnow(), source_id))
        if claimed != 1:
            return {"source_id": source_id, "state": payload["processing_state"]}
        if not payload["raw_content"].strip():
            self._mirror_source(source_id, "capture empty source")
            return {"source_id": source_id, "state": "ready", "segments": 0, "ai_references": 0, "model_used": False, "processor": "none_empty"}
        try:
            if skill_id is None and not prefix_instruction.strip():
                skill_id = payload["selected_skill_id"]
                prefix_instruction = payload["prefix_instruction"] or ""
            dispatch = self._resolve_skill("qingcheng", skill_id, prefix_instruction)
            version = dispatch["version"]
            prompt = self._capture_prompt(dispatch["prompt"], payload, payload["raw_content"])
            from ..providers import ProviderRouter
            from .telemetry import Telemetry
            generated = Telemetry(self.db).llm_call(operation="capture.distill", prompt=prompt,
                prompt_version=f"capture.distill.{version}", skill_id=dispatch["id"], skill_version=version,
                object_type="source", object_id=source_id,
                invoke=lambda: ProviderRouter(self.db).generate(dispatch["employee_id"], prompt, timeout=240))
            plan = self._parse_qingcheng_output(generated["text"], payload["raw_content"])
            segments = plan["segments"]
            suggested_category_id = self._suggest_category_id(plan["suggested_domain"])
            with self.db.transaction() as conn:
                if not conn.execute(f"SELECT 1 FROM source_payloads WHERE {_ACTIVE_ATTEMPT}", (source_id, started_at)).fetchone():
                    raise DomainError("原文已修改或移入回收箱，本次提炼未写入")
                self._retire_unmarked_segments(conn, source_id)
                for item in segments:
                    conn.execute("INSERT INTO segments(id,source_id,timecode,content,marked_by_human,ai_highlight,ai_highlight_score,ai_highlight_reason) VALUES (?,?,?,?,0,?,?,?)", (_id(), source_id, item["timecode"], item["content"], int(item["ai_highlight"]), item["score"], item["reason"]))
                conn.execute("UPDATE sources SET suggested_category_id=? WHERE id=?", (suggested_category_id, source_id))
                conn.execute("""UPDATE source_payloads SET processing_state='ready',skill_version=?,suggested_domain=?,insight=?,
                    model_provider=?,model_name=?,selected_skill_id=?,prefix_instruction=?,error=NULL,updated_at=? WHERE source_id=?""",
                    (version, plan["suggested_domain"], plan["insight"], generated["provider"], generated["model"],
                     dispatch["id"], dispatch["prefix_instruction"], utcnow(), source_id))
                conn.execute("""INSERT INTO skill_runs(id,skill_name,employee_id,entity_id,mode,provider,model,status,
                    prompt_sha256,output_json,skill_id,skill_version,prefix_instruction)
                    VALUES (?,?,?,?,'model',?,?,'completed',?,?,?,?,?)""",
                    (_id(), dispatch["name"], dispatch["employee_id"], source_id, generated["provider"], generated["model"],
                     hashlib.sha256(prompt.encode()).hexdigest(), json.dumps(plan, ensure_ascii=False),
                     dispatch["id"], version, dispatch["prefix_instruction"]))
            self._mirror_source(source_id, "qingcheng denoise and segment")
            return {"source_id": source_id, "state": "ready", "segments": len(segments), "ai_references": sum(item["ai_highlight"] for item in segments), "suggested_domain": plan["suggested_domain"], "insight": plan["insight"], "processor": "qingcheng", "model_used": True, "model_provider": generated["provider"], "model_name": generated["model"], "latency_ms": generated.get("latency_ms"), "trace_id": generated["trace_id"], "skill_id": dispatch["id"], "skill_version": version, "prefix_instruction": dispatch["prefix_instruction"], "suggested_category_id": suggested_category_id}
        except Exception as exc:
            self.db.execute(f"UPDATE source_payloads SET processing_state='failed',error=?,updated_at=? WHERE {_ACTIVE_ATTEMPT}",
                            (str(exc)[:1800], utcnow(), source_id, started_at))
            raise

    @staticmethod
    def _capture_prompt(skill: str, source: dict, raw_content: str) -> str:
        return f"""{skill}

任务：清澄真实 AI 全文提炼。你是阅读者，不是正则切句器。完整阅读原文，输出有上下文、有机制、有证据价值的片段。
只输出一个 JSON 对象，不要 Markdown，不要解释：
{{"suggested_domain":"建议领域分类","insight":"一句话说明这些金句共同揭示的机制","segments":[{{"timecode":"00:00","content":"原文中逐字连续的片段","ai_highlight":true,"score":0.95,"reason":"为什么重要的一句话"}}]}}
要求：
1. segments 4–10 段；原文很短时可少于 4 段。每段必须逐字来自原文且可独立阅读，不得改写、拼接或虚构。
2. 其中 3–5 段设为 ai_highlight=true，作为真正有洞察的核心金句卡；其余设为 false。极短原文按实际段数。
3. 每张高亮卡必须给 0–1 的 score、具体且非套话的 reason，以及顺序合理的 mm:ss timecode。
4. AI 高亮只是参考，不是人工标红；不要替用户写公理或决策。
5. suggested_domain 要依据全文，而不是重复标题。insight 必须是唯一一句整体洞察，解释这些金句共同揭示的机制，不重复标题或单张卡片理由。
原始标题：{source['title']}
用户原始领域：{source['domain']}
<原文>
{raw_content}
</原文>"""

    @classmethod
    def _parse_qingcheng_output(cls, text: str, raw_content: str) -> dict:
        data = cls._model_json(text, "清澄")
        domain = str(data.get("suggested_domain", "")).strip()
        insight = str(data.get("insight", "")).strip()
        if not insight or len(insight) > 180 or "\n" in insight or any(mark in insight[:-1] for mark in "。！？!?"):
            raise DomainError("清澄必须提供唯一一句不超过 180 字的整体洞察")
        raw_segments = data.get("segments")
        if not domain or not isinstance(raw_segments, list) or not raw_segments:
            raise DomainError("清澄模型缺少建议领域或原文切片")
        if len(raw_segments) > 10:
            raise DomainError("清澄模型切片过多，最多 10 段")
        segments, seen = [], set()
        for item in raw_segments:
            if not isinstance(item, dict):
                raise DomainError("清澄切片必须是 JSON 对象")
            content = str(item.get("content", "")).strip()
            timecode = str(item.get("timecode", "")).strip()
            highlighted = item.get("ai_highlight")
            if not content or content not in raw_content:
                raise DomainError(f"清澄金句不是原文逐字片段：{content[:80]}")
            if content in seen:
                raise DomainError("清澄模型返回了重复切片")
            if len(timecode) != 5 or timecode[2] != ":" or not (timecode[:2] + timecode[3:]).isdigit():
                raise DomainError("清澄切片缺少有效的 mm:ss 定位")
            if not isinstance(highlighted, bool):
                raise DomainError("清澄切片 ai_highlight 必须是布尔值")
            score, reason = 0.0, None
            if highlighted:
                try:
                    score = float(item.get("score"))
                except (TypeError, ValueError) as exc:
                    raise DomainError("清澄高亮卡缺少真实评分") from exc
                reason = str(item.get("reason", "")).strip()
                if not 0 <= score <= 1 or not reason:
                    raise DomainError("清澄高亮卡缺少重要性理由或评分越界")
            seen.add(content)
            segments.append({"timecode": timecode, "content": content, "ai_highlight": highlighted, "score": score, "reason": reason})
        highlight_count = sum(item["ai_highlight"] for item in segments)
        minimum = 3 if len(raw_content) >= 200 and len(segments) >= 3 else 1
        if not minimum <= highlight_count <= min(5, len(segments)):
            raise DomainError(f"清澄必须给出 {minimum}–{min(5, len(segments))} 张真实高亮卡，实际 {highlight_count} 张")
        return {"suggested_domain": domain, "insight": insight, "segments": segments}

    def capture_ingested_document(self, document, *, source_id: str | None = None, conn=None) -> dict:
        """Persist the complete extracted original before asking the model for a summary."""
        units = document.units()
        if not document.full_text.strip() or not units:
            raise DomainError("链接解析结果为空，无法入库")
        source_id = source_id or _id()
        private_document = (document.url or "").startswith(LOCAL_DOCUMENT_PATH_PREFIX)
        today = datetime.now(timezone.utc).date().isoformat()
        with (self.db.transaction() if conn is None else nullcontext(conn)) as tx:
            quota = tx.execute(
                "SELECT COUNT(*) FROM sources WHERE daily_quota_date=? AND state='todo' AND deleted_at IS NULL", (today,)
            ).fetchone()[0]
            state = "todo" if quota < 2 else "cold"
            tx.execute(
                "INSERT INTO sources(id,title,domain,channel,state,daily_quota_date,cold_archived_at) VALUES (?,?,?,?,?,?,?)",
                (source_id, document.title.strip()[:500], "文档解析" if private_document else "链接解析",
                 "local" if private_document else "web", state, today, utcnow() if state == "cold" else None),
            )
            tx.execute(
                """INSERT INTO source_payloads(source_id,raw_content,raw_sha256,processing_state,processor,
                   source_url,media_kind,extractor,extraction_warning,media_url) VALUES (?,?,?,'processing','three-layer-distillation',?,?,?,?,?)""",
                (source_id, document.full_text, hashlib.sha256(document.full_text.encode()).hexdigest(), document.url,
                 document.platform, document.extractor, json.dumps(document.warnings, ensure_ascii=False),
                 None if private_document else document.media_url),
            )
            for unit in units:
                tx.execute(
                    "INSERT INTO segments(id,source_id,timecode,content,marked_by_human) VALUES (?,?,?,?,0)",
                    (_id(), source_id, unit.anchor, unit.text),
                )
            if not private_document:
                self.db.outbox(tx, "source", source_id, "upsert", {"id": source_id, "title": document.title, "source_url": document.url, "state": state})
        if conn is None:
            self._mirror_source(source_id, "url ingestion complete original and anchors")
        return {"id": source_id, "state": state, "processing_state": "processing", "segments": len(units)}

    def save_ingested_distillation(self, source_id: str, distillation: dict, receipt: dict) -> dict:
        insights = distillation["insights"]
        with self.db.transaction() as conn:
            source = conn.execute(
                """SELECT p.source_url FROM sources s JOIN source_payloads p ON p.source_id=s.id
                   WHERE s.id=? AND s.deleted_at IS NULL""",
                (source_id,),
            ).fetchone()
            if source is None:
                raise DomainError("待保存总结的素材不存在")
            private_document = (source["source_url"] or "").startswith(LOCAL_DOCUMENT_PATH_PREFIX)
            conn.execute(
                """UPDATE source_payloads SET processing_state='ready',distillation_json=?,insight=?,
                   model_provider=?,model_name=?,selected_skill_id=?,prefix_instruction=?,error=NULL,updated_at=? WHERE source_id=?""",
                (json.dumps(distillation, ensure_ascii=False), "\n".join(item["statement"] for item in insights),
                 receipt.get("provider"), receipt.get("model"), receipt.get("skill_id"),
                 receipt.get("prefix_instruction", ""), utcnow(), source_id),
            )
            if private_document:
                conn.execute(
                    "UPDATE segments SET ai_highlight=0,ai_highlight_score=0,ai_highlight_reason=NULL WHERE source_id=? AND retired_at IS NULL",
                    (source_id,),
                )
            for insight in insights:
                anchor = insight["anchor"]
                last_anchor = insight.get("evidence_range", {}).get("end_anchor", anchor)
                conn.execute(
                    """UPDATE segments SET ai_highlight=1,ai_highlight_score=1,ai_highlight_reason=?
                       WHERE source_id=? AND timecode IN (?,?) AND retired_at IS NULL""",
                    (insight["statement"][:800], source_id, anchor, last_anchor),
                )
            conn.execute(
                """INSERT INTO skill_runs(id,skill_name,employee_id,entity_id,mode,provider,model,status,
                   prompt_sha256,output_json,skill_id,skill_version,prefix_instruction)
                   VALUES (?,?,?,?,'model',?,?,'completed',?,?,?,?,?)""",
                (_id(), distillation["lens"]["name"], receipt.get("employee_id", "qingcheng"), source_id, receipt.get("provider"), receipt.get("model"),
                 receipt["prompt_sha256"], json.dumps(distillation, ensure_ascii=False), receipt.get("skill_id"),
                 receipt.get("skill_version"), receipt.get("prefix_instruction", "")),
            )
            if not private_document:
                self.db.outbox(conn, "source", source_id, "distilled", {"id": source_id, "three_layers_ready": True})
        self._mirror_source(source_id, "lossless three-layer distillation")
        return {"source_id": source_id, "state": "ready", "insights": len(insights), "model_used": True}

    def get_source_segment(self, source_id: str, segment_id: str) -> dict | None:
        return self.db.one(
            """SELECT g.* FROM segments g JOIN sources s ON s.id=g.source_id
               WHERE s.id=? AND g.id=? AND s.deleted_at IS NULL""",
            (source_id, segment_id),
        )

    def list_sources(self, *, source_id: str | None = None, limit: int | None = None, offset: int = 0) -> list[dict]:
        from .source_listing import list_source_page
        return list_source_page(self.db, source_id=source_id, limit=limit, offset=offset)

    def archive_cold(self, days: int = 14) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self.db.transaction() as conn:
            cursor = conn.execute("UPDATE sources SET state='cold',cold_archived_at=? WHERE state='todo' AND created_at<=?", (utcnow(), cutoff))
            return cursor.rowcount
