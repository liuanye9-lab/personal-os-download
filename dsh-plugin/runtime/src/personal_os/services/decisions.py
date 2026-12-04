from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from ..db import utcnow
from ..human_gate import audit, kill_switch_state, require_human
from .base import DomainError, _id


_CLASSIC_CITATION = re.compile(r"《([^《》\r\n]+)》\s*[:：]\s*(.+)", re.DOTALL)
_CITATION_PLACEHOLDERS = {"经典", "典籍", "古籍", "国学", "原句", "待补", "未填写", "不详", "未知"}


def _citation_text(value: object) -> str:
    text = value.strip() if isinstance(value, str) else ""
    return text if text not in _CITATION_PLACEHOLDERS and any(char.isalpha() for char in text) else ""


def _parse_classic_citation(summary: object) -> tuple[str, str]:
    match = _CLASSIC_CITATION.fullmatch(summary.strip()) if isinstance(summary, str) else None
    if match:
        classic, quote = map(_citation_text, match.groups())
        if classic and quote:
            return classic, quote
    raise DomainError("guoxue 锚点必须填写经典出处与原句，格式为《典籍》：原句")


def _classic_evidence(conn, node_id: object, summary: object) -> str:
    if node_id is None:
        classic, quote = _parse_classic_citation(summary)
    else:
        if not isinstance(node_id, str) or not node_id.strip():
            raise DomainError("guoxue 锚点的 node_id 无效")
        node = conn.execute(
            """SELECT guoxue_classic,guoxue_quote FROM cognitive_nodes
               WHERE id=? AND revoked=0 AND deleted_at IS NULL""",
            (node_id,),
        ).fetchone()
        if not node:
            raise DomainError("guoxue 锚点引用的节点不存在或已撤回")
        classic = (node["guoxue_classic"] or "").strip()
        if classic.startswith("《") and classic.endswith("》"):
            classic = classic[1:-1].strip()
        quote = _citation_text(node["guoxue_quote"])
        if not _citation_text(classic) or any(mark in classic for mark in "《》\r\n") or not quote:
            raise DomainError("guoxue 锚点引用的节点缺少经典出处或原句")
        if summary is not None and _parse_classic_citation(summary) != (classic, quote):
            raise DomainError("guoxue 锚点的出处或原句与节点记录不一致")
    return f"《{classic}》：{quote}"


def _validate_evidences(conn, evidences: object, tier: str = "major") -> list[dict]:
    """Validate each evidence against the active records used to create a decision."""
    if not isinstance(evidences, list):
        raise DomainError("evidences 必须是数组")
    seen: set[str] = set()
    valid = []
    for evidence in evidences:
        if not isinstance(evidence, dict):
            raise DomainError("每条决策证据必须是对象")
        kind = evidence.get("evidence_type")
        summary = evidence.get("summary")
        if summary is not None and not isinstance(summary, str):
            raise DomainError("锚点的 summary 必须是文本")
        if kind == "fact":
            source_id, segment_id = evidence.get("source_id"), evidence.get("segment_id")
            if not all(isinstance(value, str) and value.strip() for value in (source_id, segment_id)):
                raise DomainError("fact 锚点必须引用真实素材切片：source_id 与 segment_id 缺一不可")
            row = conn.execute("""SELECT g.id FROM current_segments g JOIN sources s ON s.id=g.source_id
                WHERE g.id=? AND g.source_id=? AND s.deleted_at IS NULL""", (segment_id, source_id)).fetchone()
            if not row:
                raise DomainError("fact 锚点引用的当前切片不存在或不属于该素材")
            valid.append({"evidence_type": kind, "source_id": source_id, "segment_id": segment_id, "summary": summary or ""})
        elif kind == "axiom":
            node_id = evidence.get("node_id")
            if not isinstance(node_id, str) or not node_id.strip():
                raise DomainError("axiom 锚点必须引用认知节点 node_id")
            node = conn.execute(
                "SELECT kind FROM cognitive_nodes WHERE id=? AND revoked=0 AND deleted_at IS NULL", (node_id,),
            ).fetchone()
            if not node:
                raise DomainError("axiom 锚点引用的公理不存在或已撤回")
            if node["kind"] != "verified":
                raise DomainError("axiom 锚点必须引用已验证的公理")
            valid.append({"evidence_type": kind, "node_id": node_id, "summary": summary or ""})
        elif kind == "guoxue":
            node_id = evidence.get("node_id")
            valid.append({"evidence_type": kind, "node_id": node_id, "summary": _classic_evidence(conn, node_id, summary)})
        else:
            raise DomainError("evidence_type 仅支持 fact / axiom / guoxue")
        seen.add(kind)
    missing = {"fact", "axiom", "guoxue"} - seen
    if tier == "light" and not valid:
        raise DomainError("轻量决策至少需要 1 条真实素材、公理或国学证据")
    if tier == "major" and missing:
        raise DomainError(f"决策三锚点缺失：{'、'.join(sorted(missing))}")
    return valid


class DecisionService:
    """Three-anchor decisions, 30-day calibration, and Sentinel receipts."""

    def record_decision(self, data: dict, human_token: str = "") -> dict:
        actor = require_human(human_token, "关键决策拍板")
        for key in ("question", "conclusion"):
            if not data.get(key, "").strip():
                raise DomainError(f"{key} 不能为空")
        tier = data.get("tier", "major")
        if tier not in {"light", "major"}:
            raise DomainError("tier 仅支持 light / major")
        if tier == "major" and not str(data.get("premortem", "")).strip():
            raise DomainError("事前验尸（premortem）不能为空：决策前必须写下最可能的失败原因")
        confidence = int(data.get("confidence", 50))
        decision_id = _id()
        review_due = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        with self.db.transaction() as conn:
            evidences = _validate_evidences(conn, data.get("evidences", []), tier)
            conn.execute(
                "INSERT INTO decisions(id,tier,question,mood_state,blind_guess,conclusion,premortem,status,confidence,review_due_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (decision_id, tier, data["question"], data.get("mood_state", "平稳"), data.get("blind_guess", ""), data["conclusion"], data.get("premortem", ""), "tracking", confidence, review_due),
            )
            for evidence in evidences:
                conn.execute(
                    "INSERT INTO decision_evidences(id,decision_id,evidence_type,node_id,source_id,segment_id,summary) VALUES (?,?,?,?,?,?,?)",
                    (_id(), decision_id, evidence["evidence_type"], evidence.get("node_id"), evidence.get("source_id"), evidence.get("segment_id"), evidence.get("summary", "")),
                )
            self.db.outbox(conn, "decision", decision_id, "upsert", {"id": decision_id, "question": data["question"], "confidence": confidence, "review_due_at": review_due})
            audit(conn, "record_decision", "decision", decision_id, actor, {"tier": tier, "anchors": sorted({e["evidence_type"] for e in evidences})})
        self.sentinel.register_review(decision_id, data["question"], review_due)
        self._mirror_decision(decision_id, "human record decision")
        return self.get_decision(decision_id)

    def _load_decisions(self, decision_id: str | None = None, limit: int | None = None, offset: int = 0) -> list[dict]:
        scope = "d.id=?" if decision_id else "1=1"
        params: list[object] = [decision_id] if decision_id else []
        pagination = " LIMIT ? OFFSET ?" if limit is not None else ""
        if limit is not None:
            params.extend([limit, offset])
        decisions = self.db.fetch(f"""SELECT d.*, (
               SELECT h.acted_at FROM human_actions h
               WHERE h.entity_type='decision' AND h.entity_id=d.id AND h.actor='human_token'
                 AND h.action=CASE d.status WHEN 'verified' THEN 'review_verify' WHEN 'falsified' THEN 'review_falsify' END
                 AND julianday(h.acted_at) IS NOT NULL
               ORDER BY julianday(h.acted_at) DESC,h.acted_at DESC LIMIT 1
           ) AS reviewed_at FROM decisions d WHERE {scope} AND d.deleted_at IS NULL
           ORDER BY d.created_at DESC,d.id DESC{pagination}""", tuple(params))
        ids = [row["id"] for row in decisions]
        if not ids:
            return []
        evidence_by: dict[str, list[dict]] = {item: [] for item in ids}
        watches: dict[str, dict] = {}
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            marks = ",".join("?" for _ in batch)
            for evidence in self.db.fetch(f"""SELECT e.id,e.decision_id,e.evidence_type,e.summary,n.id AS node_id,
                s.id AS source_id,g.id AS segment_id,g.content AS segment_content,g.retired_at AS segment_retired_at
                FROM decision_evidences e
                LEFT JOIN sources s ON s.id=e.source_id AND s.deleted_at IS NULL
                LEFT JOIN segments g ON g.id=e.segment_id AND g.source_id=s.id
                LEFT JOIN cognitive_nodes n ON n.id=e.node_id AND n.deleted_at IS NULL AND n.revoked=0
                WHERE e.decision_id IN ({marks}) ORDER BY e.rowid""", tuple(batch)):
                evidence_by[evidence.pop("decision_id")].append(evidence)
            for watch in self.db.fetch(f"SELECT * FROM sentinel_watches WHERE decision_id IN ({marks})", tuple(batch)):
                watches[watch["decision_id"]] = watch
        engaged = kill_switch_state(self.db).get("engaged")
        for decision in decisions:
            decision["evidences"] = evidence_by[decision["id"]]
            watch = watches.get(decision["id"])
            if watch and watch["state"] != "error":
                decision["sentinel"] = self.sentinel._receipt(watch)
            elif watch:
                decision["sentinel"] = {"state": "degraded", "engine": "dsh-sentinel", "error": watch["last_error"]}
            elif engaged:
                decision["sentinel"] = {"state": "suppressed", "engine": "dsh-sentinel", "reason": "kill_switch"}
            else:
                decision["sentinel"] = None
        return decisions

    def get_decision(self, decision_id: str) -> dict:
        decisions = self._load_decisions(decision_id)
        if not decisions:
            raise DomainError("决策不存在")
        return decisions[0]

    def list_decisions(self, limit: int | None = None, offset: int = 0) -> list[dict]:
        return self._load_decisions(limit=limit, offset=max(0, offset))

    def review_decision(self, decision_id: str, action: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "30 天复盘定性")
        if action not in ("verify", "falsify", "defer"):
            raise DomainError("action 仅支持 verify / falsify / defer")
        with self.db.transaction() as conn:
            decision = conn.execute("SELECT * FROM decisions WHERE id=? AND deleted_at IS NULL", (decision_id,)).fetchone()
            if not decision:
                raise DomainError("决策不存在")
            if decision["status"] != "tracking":
                raise DomainError(f"决策已定性为 {decision['status']}，不可重复改写置信度")
            due_at = datetime.fromisoformat(decision["review_due_at"])
            if due_at.tzinfo is None:
                due_at = due_at.replace(tzinfo=timezone.utc)
            now = datetime.now(timezone.utc)
            if action == "defer":
                status, due = "tracking", (max(now, due_at) + timedelta(days=15)).isoformat()
            else:
                if now < due_at:
                    raise DomainError(f"复盘未到期（{due_at.date()}），提前定性会污染校准；可先选择延期")
                status, due = ("verified" if action == "verify" else "falsified"), decision["review_due_at"]
                self._adjust_decision_axioms(conn, decision_id, 5 if action == "verify" else -15)
            conn.execute("UPDATE decisions SET status=?,review_due_at=? WHERE id=?", (status, due, decision_id))
            self.db.outbox(conn, "decision", decision_id, "human_review", {"id": decision_id, "status": status, "review_due_at": due})
            audit(conn, f"review_{action}", "decision", decision_id, actor, {"status": status})
        if action == "defer":
            self.sentinel.register_review(decision_id, decision["question"], due)
        else:
            self.sentinel.cancel(decision_id, f"human review: {action}")
        self._mirror_decision(decision_id, f"human review decision: {action}")
        return self.get_decision(decision_id)

    @staticmethod
    def _adjust_decision_axioms(conn, decision_id: str, delta: int) -> None:
        conn.execute("""UPDATE cognitive_nodes SET confidence=MAX(0,MIN(100,confidence+?)),last_verified_at=?,cited_count=cited_count+1
            WHERE revoked=0 AND deleted_at IS NULL AND id IN (
                SELECT node_id FROM decision_evidences WHERE decision_id=? AND evidence_type='axiom'
            )""", (delta, utcnow(), decision_id))
