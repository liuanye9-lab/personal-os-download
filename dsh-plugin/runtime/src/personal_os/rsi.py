from __future__ import annotations

import hashlib

from .config import PROJECT_ROOT
from .db import Database
from .human_gate import assert_not_engaged, audit, require_human
from .observability import log_event
from .services import DomainError
from .services.base import _id
from .services.rsi_proposals import RsiProposalService
from .services.skills import _insert_skill_version


class RsiRunner:
    """Compatibility entry point for generating proposals and reading legacy archives."""

    def __init__(self, db: Database | None = None):
        self.db = db or Database()

    @staticmethod
    def _evals_hashes() -> dict[str, str]:
        root = PROJECT_ROOT / "evals"
        return {
            str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }

    @classmethod
    def _assert_evals_untouched(cls, before: dict[str, str]) -> None:
        if cls._evals_hashes() != before:
            raise DomainError("Objective Hacking 阻断：检测到 evals/ 评测配置或断言在进化期间被篡改")

    def run(self, skill_id: str) -> dict:
        assert_not_engaged(self.db, "RSI 进化运行")
        baseline = self._evals_hashes()
        result = RsiProposalService(self.db).propose(skill_id)
        self._assert_evals_untouched(baseline)
        return result

    def promote(self, experiment_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "RSI 历史候选转正")
        with self.db.transaction() as conn:
            exp = conn.execute("SELECT * FROM rsi_experiments WHERE id=?", (experiment_id,)).fetchone()
            if not exp:
                raise DomainError("实验不存在")
            if exp["status"] == "promoted":
                promoted = conn.execute(
                    "SELECT * FROM skills_registry WHERE id=? AND deleted_at IS NULL", (exp["promoted_version_id"],),
                ).fetchone()
                if not promoted:
                    raise DomainError("历史实验已转正，相关 Skill 版本已删除或无法核对")
                return dict(promoted)
            if exp["status"] != "archive":
                raise DomainError("只有留档候选可以人工转正")
            old = conn.execute(
                "SELECT * FROM skills_registry WHERE id=? AND is_current=1 AND enabled=1 AND deleted_at IS NULL",
                (exp["skill_id"],),
            ).fetchone()
            if not old:
                raise DomainError("历史候选的基础 Skill 已更新、停用或删除")
            new_id = _id()
            _insert_skill_version(conn, new_id, {
                **dict(old), "version": exp["candidate_version"], "prompt_body": exp["candidate_prompt"],
                "eval_pass_rate": 0, "enabled": 1,
            }, old["id"])
            conn.execute(
                "UPDATE rsi_experiments SET status='promoted',promoted_version_id=? WHERE id=?",
                (new_id, experiment_id),
            )
            audit(conn, "rsi_promote", "rsi_experiment", experiment_id, actor, {
                "skill": old["name"], "version": exp["candidate_version"], "evidence_scope": exp["evidence_scope"],
            })
            version = conn.execute("SELECT * FROM skills_registry WHERE id=?", (new_id,)).fetchone()
        log_event("rsi_experiment_promoted", skill_id=old["id"], experiment_id=experiment_id,
                  candidate_version=exp["candidate_version"])
        return dict(version)
