from __future__ import annotations

import json
from typing import Any

from ..db import utcnow
from .base import _id


def add_entry(conn, run_id: str, kind: str, content: dict[str, Any], step_id: str | None = None) -> str:
    entry_id = _id()
    conn.execute(
        "INSERT INTO workflow_blackboard(id,run_id,step_id,kind,content_json,created_at) VALUES (?,?,?,?,?,?)",
        (entry_id, run_id, step_id, kind, json.dumps(content, ensure_ascii=False), utcnow()),
    )
    return entry_id


def entries_for(conn, run_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM workflow_blackboard WHERE run_id=? ORDER BY created_at,id", (run_id,),
    ).fetchall()
    return [view(row) for row in rows]


def view(row) -> dict:
    return {
        "id": row["id"], "run_id": row["run_id"], "step_id": row["step_id"], "kind": row["kind"],
        "content": json.loads(row["content_json"]), "created_at": row["created_at"],
    }


def step_artifacts(conn, run_id: str, step: dict) -> list[dict]:
    """Inject only the goal, direct dependencies, tool evidence and relevant reviews."""
    dependencies = set(json.loads(step["depends_on_json"] or "[]"))
    selected = []
    rows = conn.execute(
        "SELECT * FROM workflow_blackboard WHERE run_id=? ORDER BY created_at DESC,id DESC LIMIT 80", (run_id,),
    ).fetchall()
    owners = {row["id"]: row["template_step_id"] for row in conn.execute(
        "SELECT id,template_step_id FROM workflow_run_steps WHERE run_id=?", (run_id,),
    ).fetchall()}
    for row in rows:
        if row["kind"] == "goal" or row["step_id"] == step["id"]:
            selected.append(view(row))
            continue
        if row["step_id"] and row["kind"] in {"artifact", "tool", "review"} and owners.get(row["step_id"]) in dependencies:
            selected.append(view(row))
        if len(selected) >= 24:
            break
    return list(reversed(selected))


def downstream_ids(steps: list[dict], target: str) -> set[str]:
    """Return a rework target and every transitive dependent whose output is now stale."""
    affected = {target}
    changed = True
    while changed:
        changed = False
        for step in steps:
            if step["template_step_id"] in affected:
                continue
            if affected.intersection(json.loads(step["depends_on_json"] or "[]")):
                affected.add(step["template_step_id"])
                changed = True
    return affected
