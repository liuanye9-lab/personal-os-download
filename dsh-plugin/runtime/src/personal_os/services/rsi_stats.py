from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing

from ..db import Database

MIN_REVIEWED_FOR_RATE = 3
ACTIVE_SKILL = "((s.skill_id IS NULL AND s.skill_version IS NULL) OR (k.id IS NOT NULL AND k.deleted_at IS NULL))"
VERIFIED_REVIEWS = """
    FROM workflow_step_reviews r
    JOIN workflow_runs w ON w.id=r.run_id
    JOIN workflow_run_steps s ON s.id=r.step_id AND s.run_id=w.id
    JOIN skill_runs e ON e.id=r.skill_run_id AND e.entity_id=s.id
        AND e.mode='model' AND e.status='completed' AND length(trim(coalesce(e.provider,''))) > 0
        AND length(trim(coalesce(e.model,''))) > 0
    LEFT JOIN skills_registry k ON k.id=s.skill_id
    WHERE s.human_gate=1 AND r.action IN ('approve','rework')
      AND r.employee_id=s.employee_id AND e.employee_id=r.employee_id
      AND r.skill_id IS s.skill_id AND e.skill_id IS r.skill_id
      AND r.skill_version IS s.skill_version AND e.skill_version IS r.skill_version
      AND (r.action='approve' OR length(trim(r.reason)) > 0)
      AND """ + ACTIVE_SKILL + """
      AND EXISTS (
        SELECT 1 FROM human_actions a
        WHERE a.entity_type='workflow_step_review' AND a.entity_id=r.id
          AND a.action='workflow_step_' || r.action AND a.actor='human_token'
          AND json_extract(a.meta_json,'$.run_id')=r.run_id
          AND json_extract(a.meta_json,'$.step_id')=s.id
          AND json_extract(a.meta_json,'$.skill_run_id')=e.id
          AND json_extract(a.meta_json,'$.attempt')=r.attempt
          AND json_extract(a.meta_json,'$.reason')=r.reason
    )
"""


def _summary(reviews: list[dict], total_runs: int) -> dict:
    approved = sum(row["count"] for row in reviews if row["action"] == "approve")
    rejected = sum(row["count"] for row in reviews if row["action"] == "rework")
    reasons: Counter[str] = Counter()
    for row in reviews:
        if row["action"] == "rework":
            reasons[" ".join(row["reason"].split())] += row["count"]
    reviewed = approved + rejected
    sufficient = reviewed >= MIN_REVIEWED_FOR_RATE
    frequent = sorted(reasons.items(), key=lambda item: (-item[1], item[0]))[:5]
    return {
        "skill_runs": total_runs, "reviewed": reviewed, "approved": approved,
        "rejected": rejected, "rework_count": rejected, "sufficient": sufficient,
        "approval_rate": approved / reviewed if sufficient else None,
        "rejection_reasons": [{"reason": reason, "count": count} for reason, count in frequent],
    }


class RsiPerformanceService:
    def __init__(self, db: Database):
        self.db = db

    def performance(self) -> dict:
        with closing(self.db.connect()) as conn:
            conn.execute("BEGIN")
            rows = conn.execute(
                "SELECT r.employee_id,r.skill_id,r.action,r.reason,count(*) AS count " + VERIFIED_REVIEWS
                + " GROUP BY r.employee_id,r.skill_id,r.action,r.reason"
            ).fetchall()
            runs = conn.execute(
                """SELECT s.employee_id,s.skill_id,count(*) AS count
                    FROM workflow_run_steps s JOIN workflow_runs w ON w.id=s.run_id
                    JOIN skill_runs e ON e.entity_id=s.id AND e.employee_id=s.employee_id
                        AND e.skill_id IS s.skill_id AND e.skill_version IS s.skill_version AND e.mode='model'
                    LEFT JOIN skills_registry k ON k.id=s.skill_id
                    WHERE """ + ACTIVE_SKILL + " GROUP BY s.employee_id,s.skill_id"
            ).fetchall()
            employees_current = conn.execute("SELECT id,name FROM employees ORDER BY rowid").fetchall()
            versions = {
                row["id"]: row for row in conn.execute(
                    """SELECT id,COALESCE(display_name,name) AS name,prev_version_id,is_current
                       FROM skills_registry WHERE deleted_at IS NULL ORDER BY name,id"""
                )
            }
        employee_reviews, skill_reviews = defaultdict(list), defaultdict(list)
        employee_runs, skill_runs = Counter(), Counter()
        for row in rows:
            employee_reviews[row["employee_id"]].append(row)
            skill_reviews[row["skill_id"]].append(row)
        for row in runs:
            employee_runs[row["employee_id"]] += row["count"]
            skill_runs[row["skill_id"]] += row["count"]
        employees = [
            {"employee_id": row["id"], "name": row["name"],
             **_summary(employee_reviews[row["id"]], employee_runs[row["id"]])}
            for row in employees_current
        ]
        skills = []
        for row in versions.values():
            if row["is_current"]:
                reviews, runs = [], 0
                seen = set()
                version_id = row["id"]
                while version_id in versions and version_id not in seen:
                    seen.add(version_id)
                    reviews.extend(skill_reviews[version_id])
                    runs += skill_runs[version_id]
                    version_id = versions[version_id]["prev_version_id"]
                skills.append({"skill_id": row["id"], "name": row["name"], **_summary(reviews, runs)})
        return {"employees": employees, "skills": skills}

    def rework_evidence(self, skill_id: str) -> list[dict]:
        return self.db.fetch(
            "SELECT r.id AS review_id,r.reason,r.created_at "
            + VERIFIED_REVIEWS
            + " AND r.action='rework' AND r.skill_id=? AND k.is_current=1 AND k.enabled=1"
            + " ORDER BY r.created_at DESC,r.id LIMIT 12",
            (skill_id,),
        )
