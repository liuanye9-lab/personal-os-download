"""Local-only FTS5 relevance: rank items, never delete or auto-distill them."""
from __future__ import annotations

import json
import re
import unicodedata
from sqlite3 import Connection

_WORD = re.compile(r"[a-z][a-z0-9+._-]{2,}|[\u3400-\u9fff]+", re.I)
_STOP = {"如何", "一个", "我们", "可以", "通过", "进行", "以及", "这个", "需要", "应该", "因为", "所以", "the", "and", "for", "with"}


def _profile_terms(conn: Connection) -> list[str]:
    rows = conn.execute("""SELECT n.label,n.axiom,n.category_id,c.name AS category_name
        FROM cognitive_nodes n LEFT JOIN categories c ON c.id=n.category_id
        WHERE n.kind='verified' AND COALESCE(n.revoked,0)=0 AND n.deleted_at IS NULL
        ORDER BY n.last_verified_at DESC,n.created_at DESC LIMIT 40""").fetchall()
    terms: list[str] = []
    for row in rows:
        text = unicodedata.normalize("NFKC", f"{row['label']} {row['axiom']} {row['category_name'] or ''}").casefold()
        for token in _WORD.findall(text):
            candidates = [token]
            if re.fullmatch(r"[\u3400-\u9fff]+", token) and len(token) > 4:
                candidates += [token[index:index + 4] for index in range(len(token) - 3)]
                candidates += [token[index:index + 2] for index in range(len(token) - 1)]
            for candidate in candidates:
                if candidate not in _STOP and candidate not in terms:
                    terms.append(candidate)
    return terms[:48]


def score_items(conn: Connection, item_ids: list[str]) -> None:
    """Persist explainable local relevance using active human-confirmed axioms."""
    if not item_ids:
        return
    terms = _profile_terms(conn)
    for item_id in item_ids:
        row = conn.execute("SELECT title,summary,content FROM feed_items WHERE id=?", (item_id,)).fetchone()
        if not row:
            continue
        text = unicodedata.normalize("NFKC", f"{row['title']}\n{row['summary']}\n{row['content']}").casefold()
        hits = [term for term in terms if term in text]
        rank = 0.0
        if hits:
            query = " OR ".join('"' + term.replace('"', '""') + '"' for term in hits[:20])
            matched = conn.execute(
                "SELECT bm25(feed_items_fts,0,5,2,1) AS rank FROM feed_items_fts WHERE feed_items_fts MATCH ? AND id=?",
                (query, item_id),
            ).fetchone()
            rank = abs(float(matched["rank"])) if matched else 0.0
        score = min(1.0, 0.35 * len(hits) + min(0.1, rank / 100)) if hits else 0.0
        conn.execute("UPDATE feed_items SET relevance_score=?,relevance_keywords=?,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
                     (round(score, 4), json.dumps(hits[:12], ensure_ascii=False), item_id))
