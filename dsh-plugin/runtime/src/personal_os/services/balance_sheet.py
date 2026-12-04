from __future__ import annotations

from ..db import utcnow


class BalanceSheetService:
    """Evidence counts and auditable numerators/denominators, never a vanity score."""

    def get_balance_sheet(self) -> dict:
        categories = {row["id"]: row["path"] for row in self.list_categories()}
        dimensions = {
            "commercial_cognition": self._commercial_cognition(),
            "professional_capability": self._professional_capability(categories),
            "practical_experience": self._practical_experience(categories),
            "trust_relationships": self._trust_relationships(),
            "verified_outcomes": self._verified_outcomes(categories),
        }
        populated = any(any(value for key, value in dimension.items() if key.endswith("_count") and isinstance(value, int)) for dimension in dimensions.values())
        return {
            "generated_at": utcnow(), "status": "ok" if populated else "empty",
            "dimensions": dimensions, "time_roi": {str(days): self._time_roi(days, categories) for days in (30, 90, 365)},
            "scoring": "none；仅呈现真实凭证计数、引用次数和可复算工时比例",
        }

    def _commercial_cognition(self) -> dict:
        axioms = self.db.fetch(
            """SELECT n.id,n.label,n.axiom,n.category_id,n.project_asset_id,n.created_at,
               (SELECT COUNT(*) FROM decision_evidences e JOIN decisions d ON d.id=e.decision_id AND d.deleted_at IS NULL
                WHERE e.node_id=n.id AND e.evidence_type='axiom') AS reuse_count
               FROM cognitive_nodes n WHERE n.kind='verified' AND n.revoked=0 AND n.deleted_at IS NULL
               ORDER BY reuse_count DESC,n.created_at DESC,n.id"""
        )
        projects = self.db.fetch(
            """SELECT id,title,industry,why_paid,real_pain,created_at FROM project_assets
               WHERE deleted_at IS NULL AND (trim(why_paid)<>'' OR trim(real_pain)<>'') ORDER BY created_at DESC,id"""
        )
        return {
            "axiom_count": len(axioms), "business_insight_count": len(projects),
            "axiom_reuse_count": sum(int(row["reuse_count"]) for row in axioms),
            "evidence": {"axioms": axioms, "projects": projects},
        }

    def _professional_capability(self, categories: dict[str, str]) -> dict:
        knowhow = self.db.fetch(
            """SELECT id,title,industry,category_id,transferable_knowhow,created_at FROM project_assets
               WHERE deleted_at IS NULL AND trim(transferable_knowhow)<>'' ORDER BY created_at DESC,id"""
        )
        for row in knowhow:
            row["category_path"] = categories.get(row["category_id"], "未分类")
        skills = self.db.fetch(
            """SELECT s.id,s.display_name,s.name,s.version,COUNT(r.id) AS successful_runs
               FROM skills_registry s JOIN skill_runs r ON r.skill_id=s.id AND r.status='completed'
               WHERE s.deleted_at IS NULL AND s.enabled=1 AND s.is_current=1
               GROUP BY s.id,s.display_name,s.name,s.version ORDER BY successful_runs DESC,s.id"""
        )
        by_category = self._project_categories(categories)
        return {
            "knowhow_count": len(knowhow), "verified_skill_count": len(skills),
            "categorized_project_count": sum(row["project_count"] for row in by_category),
            "evidence": {"knowhow": knowhow, "skills": skills, "categories": by_category},
        }

    def _project_categories(self, categories: dict[str, str]) -> list[dict]:
        rows = self.db.fetch(
            """SELECT category_id,COUNT(*) AS project_count,COUNT(DISTINCT NULLIF(industry,'')) AS industry_count
               FROM project_assets WHERE deleted_at IS NULL GROUP BY category_id ORDER BY project_count DESC,category_id"""
        )
        return [{**row, "category_path": categories.get(row["category_id"], "未分类")} for row in rows]

    def _practical_experience(self, categories: dict[str, str]) -> dict:
        projects = self.db.fetch(
            """SELECT id,title,industry,category_id,created_at FROM project_assets
               WHERE deleted_at IS NULL ORDER BY created_at DESC,id"""
        )
        for row in projects:
            row["category_path"] = categories.get(row["category_id"], "未分类")
        recent = self.db.one(
            """SELECT COUNT(*) AS project_count,COUNT(DISTINCT NULLIF(industry,'')) AS industry_count,
               SUM(CASE WHEN datetime(created_at)>=datetime('now','-30 days') THEN 1 ELSE 0 END) AS projects_30d,
               SUM(CASE WHEN datetime(created_at)>=datetime('now','-90 days') THEN 1 ELSE 0 END) AS projects_90d
               FROM project_assets WHERE deleted_at IS NULL"""
        ) or {}
        return {
            "project_count": len(projects), "industry_count": int(recent.get("industry_count") or 0),
            "projects_30d": int(recent.get("projects_30d") or 0), "projects_90d": int(recent.get("projects_90d") or 0),
            "evidence": {"projects": projects},
        }

    def _trust_relationships(self) -> dict:
        ledger = self.list_trust_ledger()
        domains: dict[str, int] = {}
        for row in ledger:
            domain = row["recognized_domain"].strip() or "未标能力域"
            domains[domain] = domains.get(domain, 0) + 1
        distribution = [{"recognized_domain": key, "promise_count": value} for key, value in sorted(domains.items(), key=lambda item: (-item[1], item[0]))]
        return {
            "promise_count": sum(1 for row in ledger if row["promise_kept"].strip()),
            "recognized_domain_count": len([row for row in distribution if row["recognized_domain"] != "未标能力域"]),
            "evidence": {"domain_distribution": distribution, "ledger": ledger},
        }

    def _verified_outcomes(self, categories: dict[str, str]) -> dict:
        projects = self.db.fetch(
            """SELECT id,title,industry,category_id,value_band,verified_value,created_at FROM project_assets
               WHERE deleted_at IS NULL AND trim(verified_value)<>'' ORDER BY created_at DESC,id"""
        )
        for row in projects:
            row["category_path"] = categories.get(row["category_id"], "未分类")
        decisions = [{key: row.get(key) for key in ("id", "question", "conclusion", "status", "reviewed_at", "evidences")}
                     for row in self.list_decisions() if row["status"] == "verified"]
        return {
            "verified_project_count": len(projects), "verified_decision_count": len(decisions),
            "evidence": {"projects": projects, "decisions": decisions},
        }

    def _time_roi(self, days: int, categories: dict[str, str]) -> dict:
        modifier = f"-{days} days"
        totals = self.db.one(
            """SELECT COUNT(*) AS project_count,COALESCE(SUM(total_hours),0) AS total_hours,
               COALESCE(SUM(compounding_hours),0) AS compounding_hours,COALESCE(SUM(consumptive_hours),0) AS consumptive_hours
               FROM project_assets WHERE deleted_at IS NULL AND datetime(created_at)>=datetime('now',?)""", (modifier,),
        ) or {}
        total = float(totals.get("total_hours") or 0)
        compounding = float(totals.get("compounding_hours") or 0)
        consumptive = float(totals.get("consumptive_hours") or 0)
        rows = self.db.fetch(
            """SELECT p.category_id,COUNT(*) AS project_count,COALESCE(SUM(p.total_hours),0) AS total_hours,
               SUM(CASE WHEN trim(p.transferable_knowhow)<>'' THEN 1 ELSE 0 END) AS knowhow_units,
               SUM(CASE WHEN trim(p.verified_value)<>'' THEN 1 ELSE 0 END) AS outcome_units,
               (SELECT COUNT(*) FROM trust_ledger t JOIN project_assets p2 ON p2.id=t.project_asset_id AND p2.deleted_at IS NULL
                WHERE t.deleted_at IS NULL AND datetime(p2.created_at)>=datetime('now',?)
                  AND COALESCE(p2.category_id,'')=COALESCE(p.category_id,'')) AS promise_units
               FROM project_assets p WHERE p.deleted_at IS NULL AND datetime(p.created_at)>=datetime('now',?)
               GROUP BY p.category_id ORDER BY p.category_id""", (modifier, modifier),
        )
        productivity = []
        for row in rows:
            units = int(row["knowhow_units"] or 0) + int(row["outcome_units"] or 0) + int(row["promise_units"] or 0)
            hours = float(row["total_hours"] or 0)
            productivity.append({
                "category_id": row["category_id"], "category_path": categories.get(row["category_id"], "未分类"),
                "project_count": int(row["project_count"]), "knowhow_units": int(row["knowhow_units"] or 0),
                "outcome_units": int(row["outcome_units"] or 0), "promise_units": int(row["promise_units"] or 0),
                "evidence_units": units, "total_hours": round(hours, 2),
                "units_per_hour": round(units / hours, 4) if hours > 0 else None,
            })
        return {
            "window_days": days, "project_count": int(totals.get("project_count") or 0),
            "total_hours": round(total, 2), "compounding_hours": round(compounding, 2),
            "consumptive_hours": round(consumptive, 2), "unclassified_hours": round(max(total - compounding - consumptive, 0), 2),
            "compounding_ratio": round(compounding / total, 4) if total > 0 else 0.0,
            "consumptive_ratio": round(consumptive / total, 4) if total > 0 else 0.0,
            "ratio_computable": total > 0, "category_productivity": productivity,
        }
