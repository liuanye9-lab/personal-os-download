from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from itertools import combinations
from types import ModuleType

from ..config import PROJECT_ROOT
from ..db import Database


def _load_ranker():
    path = PROJECT_ROOT / "evals" / "ratchet" / "target_ranker.py"
    module = ModuleType("personal_os_ratchet_target")
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), module.__dict__)
    return module.rank_candidates


_rank_candidates = _load_ranker()


_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_HAN = re.compile(r"[\u3400-\u9fff]+")
_COMMON_WORDS = {"and", "for", "the", "with", "一个", "怎么", "如何", "我的"}


CATEGORY_SUBTREE = """
WITH RECURSIVE category_subtree(id) AS (
    SELECT id FROM categories WHERE id=?
    UNION
    SELECT child.id FROM categories child JOIN category_subtree parent ON child.parent_id=parent.id
)
"""

_CATEGORY_MATCH = """
(record.category_id IN (SELECT id FROM category_subtree)
 OR (record.kind='decision' AND EXISTS (
    SELECT 1 FROM decision_evidences e
    JOIN brain_active_records anchor ON (
        (e.evidence_type IN ('axiom','guoxue') AND anchor.kind='axiom' AND anchor.id=e.node_id)
        OR (e.evidence_type='fact' AND anchor.kind='source' AND anchor.id=e.source_id AND EXISTS (
            SELECT 1 FROM segments g WHERE g.id=e.segment_id AND g.source_id=anchor.id
        ))
    )
    WHERE e.decision_id=record.id AND anchor.category_id IN (SELECT id FROM category_subtree)
 )))
"""


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _terms(query: str) -> list[str]:
    meaningful = (word for word in _WORD.findall(_normalize(query)) if len(word) >= 2 and word not in _COMMON_WORDS)
    return list(dict.fromkeys(meaningful))[:12]


def _search_terms(query: str) -> list[str]:
    terms = _terms(query)
    fragments = list(dict.fromkeys(
        term[index:index + 3]
        for term in terms if len(term) >= 5 and _HAN.fullmatch(term)
        for index in range(len(term) - 2)
    ))
    if len(fragments) > 24:
        fragments = [fragments[index * (len(fragments) - 1) // 23] for index in range(24)]
    return list(dict.fromkeys(terms + fragments))


def _grounded_chinese_context(terms: list[str], candidate: dict) -> bool:
    title = _normalize(candidate["title"])
    content = _normalize(candidate["excerpt"] + " " + candidate["match_excerpt"])
    matches = []
    for term in terms:
        if len(term) < 4 or not _HAN.fullmatch(term):
            continue
        for text in (title, content):
            for match in SequenceMatcher(None, term, text, autojunk=False).get_matching_blocks():
                if match.size >= 4:
                    start, end = match.a, match.a + match.size
                    matches.append((term, start, end, term[start:end]))
    # A lone partial overlap should not interrupt a capture or focus session.
    for left, right in combinations(matches, 2):
        left_term, left_start, left_end, left_phrase = left
        right_term, right_start, right_end, right_phrase = right
        if left_phrase in right_phrase or right_phrase in left_phrase:
            continue
        if left_term != right_term or left_end <= right_start or right_end <= left_start:
            return True
    return False


class BrainSearch:
    def __init__(self, db: Database):
        self.db = db

    def find(self, query: str, *, kinds: tuple[str, ...] = ("source", "axiom", "decision"),
             statuses: tuple[str, ...] | None = None, limit: int = 12,
             category_id: str | None = None) -> list[dict]:
        terms = _search_terms(query)
        if not terms or not kinds:
            return []
        filters = [f"record.kind IN ({','.join('?' for _ in kinds)})"]
        values = kinds
        if statuses:
            filters.append(f"record.status IN ({','.join('?' for _ in statuses)})")
            values += statuses
        if category_id is not None:
            filters.append(_CATEGORY_MATCH)
        records = self._candidates(terms, " AND ".join(filters), values, max(1, min(50, limit)), category_id)
        for record in records:
            match = record.pop("match_excerpt")
            if match and ("…" in match or not record["excerpt"]):
                record["excerpt"] = match
        return records

    def recall(self, context: str) -> dict:
        terms = _terms(context)
        if not terms:
            return {"available": False, "item": None}
        filters = "((record.kind='axiom' AND record.status='verified') OR (record.kind='decision' AND record.status='falsified'))"
        candidates = self._candidates(terms, filters, (), 32)
        eligible = []
        for candidate in candidates:
            title = _normalize(candidate["title"])
            content = _normalize(candidate["excerpt"] + " " + candidate["match_excerpt"])
            hits = sum(word in title or word in content for word in terms)
            if hits * 4 >= len(terms) * 3:
                eligible.append({**candidate, "_rank_title": title, "_rank_content": content})
        ranked = _rank_candidates(eligible, terms)
        best = ranked[0] if ranked else None
        if best is not None:
            best.pop("_rank_title")
            best.pop("_rank_content")
        if best is None and (expanded := _search_terms(context)) != terms:
            best = next(
                (candidate for candidate in self._candidates(expanded, filters, (), 32)
                 if _grounded_chinese_context(terms, candidate)),
                None,
            )
        if best is None:
            return {"available": False, "item": None}
        return {"available": True, "item": {
            "id": best["id"],
            "kind": "axiom" if best["kind"] == "axiom" else "pitfall",
            "title": best["title"],
            "excerpt": best["excerpt"].strip() or best["title"],
            "created_at": best["created_at"],
        }}

    def _candidates(self, terms: list[str], filters: str, values: tuple[str, ...], limit: int,
                    category_id: str | None = None) -> list[dict]:
        indexed = [term for term in terms if len(term) >= 3]
        if indexed:
            # Terms are normalized plain words. Quoting also protects words that are FTS operators.
            query = " OR ".join(f'"{term}"' for term in indexed)
            match = "brain_search_index MATCH ?"
            params = (query,)
            rank = "bm25(brain_search_index, 0, 0, 5, 1),"
            excerpt = "snippet(brain_search_index, 3, '', '', '…', 26)"
        else:
            # FTS5 trigrams have no tokens for a two-character title such as “雅思”.
            match = "(" + " OR ".join("instr(lower(fts.title), ?) > 0 OR instr(lower(fts.body), ?) > 0" for _ in terms) + ")"
            params = tuple(value for term in terms for value in (term, term))
            rank = ""
            excerpt = "''"
        category_sql = CATEGORY_SUBTREE if category_id is not None else ""
        category_params = (category_id,) if category_id is not None else ()
        return self.db.fetch(
            category_sql + f"""SELECT record.id,record.kind,record.title,substr(record.body,1,420) AS excerpt,
                       record.status,record.category_id,record.created_at,{excerpt} AS match_excerpt
                FROM brain_search_index fts
                JOIN brain_active_records record ON record.kind=fts.kind AND record.id=fts.id
                WHERE {match} AND {filters}
                ORDER BY {rank} record.created_at DESC,record.id LIMIT ?""",
            (*category_params, *params, *values, limit),
        )
