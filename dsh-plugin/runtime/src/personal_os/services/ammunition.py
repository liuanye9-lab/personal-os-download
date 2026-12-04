from __future__ import annotations

import re

from .base import DomainError


def _terms(text: str) -> list[str]:
    lowered = text.casefold()
    words = re.findall(r"[a-z0-9]+", lowered)
    chinese = "".join(re.findall(r"[\u4e00-\u9fff]", lowered))
    return words + [chinese[index:index + 2] for index in range(max(0, len(chinese) - 1))]


def _relevance(query: str, *values: object) -> int:
    haystack = " ".join(str(value or "") for value in values).casefold()
    return sum(1 for term in _terms(query) if term in haystack) + (4 if query.casefold() in haystack else 0)


def _best(rows: list[dict], query: str, *fields: str) -> dict | None:
    return max(rows, key=lambda row: _relevance(query, *(row.get(field) for field in fields)), default=None)


class AmmunitionService:
    """Read-only, locally grounded cards for a human decision; never records the decision."""

    def decision_ammunition(self, question: str) -> dict:
        if not question.strip():
            raise DomainError("请先输入当前需要拍板的问题")
        nodes = self.db.fetch("SELECT * FROM cognitive_nodes WHERE revoked=0 AND deleted_at IS NULL")
        verified = _best([row for row in nodes if row["kind"] == "verified"], question, "label", "axiom")
        classic = _best([row for row in nodes if row["guoxue_quote"]], question, "guoxue_classic", "guoxue_quote", "axiom")
        decisions = self.db.fetch("SELECT * FROM decisions WHERE status='falsified' AND deleted_at IS NULL")
        pit = _best(decisions, question, "question", "conclusion", "premortem")
        pit_fact = self.db.one("""SELECT source_id,segment_id FROM decision_evidences
            WHERE decision_id=? AND evidence_type='fact' AND source_id IS NOT NULL AND segment_id IS NOT NULL
            ORDER BY id LIMIT 1""", (pit["id"],)) if pit else None
        cards = [
            {"type": "verified_play", "title": "验证打法", "available": bool(verified),
             "content": verified["axiom"] if verified else "本地尚无已验证公理，不编造打法。",
             "reference": {"node_id": verified["id"], "label": verified["label"], "confidence": verified["confidence"],
                           "source_id": verified["source_id"], "segment_id": verified["segment_id"]} if verified else None},
            {"type": "falsified_pit", "title": "踩坑反例", "available": bool(pit),
             "content": (pit["premortem"] or pit["conclusion"]) if pit else "本地尚无已证伪决策，不编造坑。",
             "reference": {"decision_id": pit["id"], "question": pit["question"], "status": pit["status"],
                           "source_id": pit_fact["source_id"] if pit_fact else None,
                           "segment_id": pit_fact["segment_id"] if pit_fact else None} if pit else None},
            {"type": "guoxue_reminder", "title": "国学提醒", "available": bool(classic),
             "content": classic["guoxue_quote"] if classic else "本地尚无国学印证，不编造原句。",
             "reference": {"node_id": classic["id"], "classic": classic["guoxue_classic"], "axiom": classic["axiom"],
                           "source_id": classic["source_id"], "segment_id": classic["segment_id"]} if classic else None},
        ]
        return {"question": question.strip(), "cards": cards, "all_available": all(card["available"] for card in cards),
                "notice": "弹药卡只读检索真实本地记录；最终拍板与 30 天复盘仍由人工通过 Human-Only Gate 完成。"}
