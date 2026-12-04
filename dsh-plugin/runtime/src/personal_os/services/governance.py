from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import Database, utcnow


def _stage(key: str, label: str, entity: str, rows: list[dict], previous: int | None) -> dict:
    count = len(rows)
    return {
        "key": key, "label": label, "entity": entity, "count": count,
        "ids": [row["id"] for row in rows],
        "conversion": None if previous is None else (round(count / previous, 4) if previous else None),
    }


def _funnel(db: Database) -> list[dict]:
    active_sources = "deleted_at IS NULL"
    ingested = db.fetch(f"SELECT id FROM sources WHERE {active_sources} ORDER BY created_at,id")
    marked = db.fetch("""SELECT g.id FROM current_segments g JOIN sources s ON s.id=g.source_id
        WHERE g.marked_by_human=1 AND s.deleted_at IS NULL ORDER BY g.marked_at,g.id""")
    drilled = db.fetch("""SELECT d.id FROM drill_sessions d JOIN current_segments g ON g.id=d.segment_id
        JOIN sources s ON s.id=g.source_id WHERE s.deleted_at IS NULL ORDER BY d.created_at,d.id""")
    axioms = db.fetch("""SELECT id FROM cognitive_nodes
        WHERE kind='verified' AND revoked=0 AND deleted_at IS NULL ORDER BY created_at,id""")
    cited = db.fetch("""SELECT DISTINCT n.id FROM cognitive_nodes n
        JOIN decision_evidences e ON e.node_id=n.id AND e.evidence_type='axiom'
        JOIN decisions d ON d.id=e.decision_id AND d.deleted_at IS NULL
        WHERE n.kind='verified' AND n.revoked=0 AND n.deleted_at IS NULL ORDER BY n.id""")
    groups = [
        ("ingested", "原始摄入", "source", ingested),
        ("marked", "人工标红", "segment", marked),
        ("drilled", "剥离思维树", "drill", drilled),
        ("axioms", "结晶公理", "node", axioms),
        ("cited", "决策实战引用", "node", cited),
    ]
    result = []
    previous = None
    for key, label, entity, rows in groups:
        result.append(_stage(key, label, entity, rows, previous))
        previous = len(rows)
    return result


def _health(db: Database, now: str) -> dict:
    stale = db.fetch("""SELECT g.id,s.id AS source_id,s.title,g.keyword,
        COALESCE(g.marked_at,s.created_at) AS marked_at,
        CAST(julianday(?) - julianday(COALESCE(g.marked_at,s.created_at)) AS INTEGER) AS age_days
        FROM current_segments g JOIN sources s ON s.id=g.source_id
        WHERE g.marked_by_human=1 AND s.deleted_at IS NULL
          AND julianday(?) - julianday(COALESCE(g.marked_at,s.created_at)) > 7
        ORDER BY marked_at,g.id""", (now, now))
    zombies = db.fetch("""SELECT n.id,n.label,n.axiom,n.created_at FROM cognitive_nodes n
        WHERE n.kind='verified' AND n.revoked=0 AND n.deleted_at IS NULL
          AND NOT EXISTS (SELECT 1 FROM decision_evidences e
                          WHERE e.node_id=n.id AND e.evidence_type='axiom')
        ORDER BY n.created_at,n.id""")
    due = db.fetch("""SELECT id,question,conclusion,tier,review_due_at FROM decisions
        WHERE status='tracking' AND deleted_at IS NULL AND julianday(review_due_at)<=julianday(?)
        ORDER BY review_due_at,id""", (now,))
    return {
        "stale_marks": {"count": len(stale), "items": stale},
        "zombie_axioms": {"count": len(zombies), "items": zombies},
        "due_decisions": {"count": len(due), "items": due},
    }


def _categories(db: Database) -> list[dict]:
    names = {row["id"]: row["name"] for row in db.fetch("SELECT id,name FROM categories")}
    counts: dict[str, dict[str, int]] = defaultdict(lambda: {"source_count": 0, "node_count": 0})
    for table, column in (("sources", "source_count"), ("cognitive_nodes", "node_count")):
        revoked = " AND revoked=0" if table == "cognitive_nodes" else ""
        rows = db.fetch(f"""SELECT COALESCE(category_id,'') AS category_id,COUNT(*) AS count
            FROM {table} WHERE deleted_at IS NULL{revoked} GROUP BY category_id""")
        for row in rows:
            counts[row["category_id"]][column] = row["count"]
    return [
        {"category_id": key or None, "name": names.get(key, "未分类"), **values,
         "total": values["source_count"] + values["node_count"]}
        for key, values in sorted(counts.items(), key=lambda item: (-sum(item[1].values()), names.get(item[0], "未分类")))
    ]


def _calibration(db: Database, now: datetime) -> dict:
    since = (now - timedelta(days=30)).isoformat()
    rows = db.fetch("""SELECT h.action,h.acted_at,d.mood_state FROM human_actions h
        JOIN decisions d ON d.id=h.entity_id AND d.deleted_at IS NULL
        WHERE h.entity_type='decision' AND h.actor='human_token'
          AND h.action IN ('review_verify','review_falsify')
          AND julianday(h.acted_at)>=julianday(?) AND julianday(h.acted_at)<=julianday(?)
        ORDER BY h.acted_at,h.id""", (since, now.isoformat()))
    days: dict[str, dict[str, int]] = defaultdict(lambda: {"verified": 0, "falsified": 0})
    moods: dict[str, dict[str, int]] = defaultdict(lambda: {"verified": 0, "falsified": 0})
    for row in rows:
        verdict = "verified" if row["action"] == "review_verify" else "falsified"
        day = row["acted_at"][:10]
        mood = row["mood_state"] or "未记录情绪"
        days[day][verdict] += 1
        moods[mood][verdict] += 1

    def view(key: str, values: dict[str, int]) -> dict[str, Any]:
        total = values["verified"] + values["falsified"]
        return {**values, "total": total, "win_rate": round(values["verified"] / total, 4) if total else None}

    return {
        "sample_count": len(rows),
        "trend": [{"day": day, **view(day, values)} for day, values in sorted(days.items())],
        "moods": [{"mood": mood, **view(mood, values)} for mood, values in sorted(
            moods.items(), key=lambda item: (-sum(item[1].values()), item[0]))],
    }


def governance_snapshot(db: Database) -> dict:
    """Read-only BI projection. Every count and drill-down ID comes from active local records."""
    now = datetime.now(timezone.utc)
    return {
        "generated_at": utcnow(), "funnel": _funnel(db), "health": _health(db, now.isoformat()),
        "categories": _categories(db), "calibration": _calibration(db, now),
    }
