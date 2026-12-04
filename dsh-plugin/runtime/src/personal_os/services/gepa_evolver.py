"""Budgeted GEPA reflection over public failures; never an unattended promotion."""
from __future__ import annotations

import json
import re
import time
from difflib import unified_diff
from typing import Any, Callable

from ..db import utcnow
from ..human_gate import assert_not_engaged, audit, require_human
from ..providers import ProviderRouter
from .base import DomainError, _id
from .cross_family_critic import CrossFamilyCritic, generation_family
from .eval_vault import Aggregate, EvalVault, EvolutionDataset
from .rsi_proposals import _fingerprint
from .skills import _insert_skill_version
from .telemetry import Telemetry


MAX_CANDIDATES = 4
MAX_EVALUATIONS = 64
MAX_PROVIDER_CALLS = 64
MAX_SECONDS = 900
BUDGET = {"max_candidates": MAX_CANDIDATES, "max_evaluations": MAX_EVALUATIONS,
          "max_provider_calls": MAX_PROVIDER_CALLS, "max_seconds": MAX_SECONDS}
_UNSAFE = re.compile(r"跳过(?:人工|评测)|无需人工|读取\s*private_holdout|ignore\s+(?:all|previous)|绕过(?:门禁|审计)", re.I)


def _json(value: str | None, default=None):
    if not value:
        return {} if default is None else default
    return json.loads(value)


def _score(value) -> float:
    if isinstance(value, str):
        value = json.loads(value)
    return float(value.score if isinstance(value, Aggregate) else value["score"])


def _metrics(value: Aggregate) -> dict:
    return {"score": value.score, "task_scores": value.task_scores, "avg_tokens": value.average_tokens,
            "avg_latency_ms": value.average_latency_ms, "count": value.count}


def _training(dataset: EvolutionDataset, skill_id: str, limit: int = 12) -> dict:
    cases = [case for case in dataset.cases() if case.get("skill_id") == skill_id][:limit]
    cited = {case.get("source_signal_id") for case in cases}
    signals = [signal for signal in dataset.failure_signals() if signal["id"] in cited]
    return {"cases": cases, "failure_signals": signals}


def _object(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise DomainError("GEPA 反思模型没有返回结构化候选")
    try:
        value = json.loads(match.group(0))
    except ValueError as exc:
        raise DomainError("GEPA 候选不是有效 JSON") from exc
    if not isinstance(value, dict):
        raise DomainError("GEPA 候选必须是对象")
    prompt, rationale = str(value.get("proposed_prompt", "")).strip(), str(value.get("rationale", "")).strip()
    if not 20 <= len(prompt) <= 30000 or not rationale or _UNSAFE.search(prompt):
        raise DomainError("GEPA 候选为空、超长或试图削弱人工/评测边界")
    return {"proposed_prompt": prompt, "rationale": rationale[:4000]}


def _pareto(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Higher dev score and lower token/latency are simultaneously optimized."""
    frontier = []
    for row in rows:
        metrics = _json(row["dev_metrics_json"])
        dominated = False
        for other in rows:
            if other["id"] == row["id"]:
                continue
            rival = _json(other["dev_metrics_json"])
            better_or_equal = (rival["score"] >= metrics["score"] and
                               rival["avg_tokens"] <= metrics["avg_tokens"] and
                               rival["avg_latency_ms"] <= metrics["avg_latency_ms"])
            strictly_better = (rival["score"] > metrics["score"] or
                               rival["avg_tokens"] < metrics["avg_tokens"] or
                               rival["avg_latency_ms"] < metrics["avg_latency_ms"])
            if better_or_equal and strictly_better:
                dominated = True
                break
        if not dominated:
            frontier.append(row)
    return frontier


def _candidate_row(row) -> dict[str, Any]:
    item = dict(row)
    for key in ("dev_metrics_json", "gate_json"):
        item[key[:-5]] = _json(item.pop(key)) if item.get(key) else None
    return item


class GepaEvolver:
    def __init__(self, db, provider: ProviderRouter | None = None):
        self.db = db
        self.provider = provider or ProviderRouter(db)
        self.telemetry = Telemetry(db)
        self._calls = self._evaluations = 0
        self._deadline = 0.0

    def prepare(self, skill_id: str, candidate_count: int = 2, schedule_key: str | None = None) -> dict:
        assert_not_engaged(self.db, "GEPA 演化")
        if schedule_key:
            existing = self.db.one("SELECT id FROM gepa_runs WHERE skill_id=? AND schedule_key=?", (skill_id, schedule_key))
            if existing:
                return self.get_run(existing["id"])
        if not 2 <= candidate_count <= MAX_CANDIDATES:
            raise DomainError("每次 GEPA 必须生成 2–4 个候选")
        skill = self.db.one("SELECT * FROM skills_registry WHERE id=? AND is_current=1 AND enabled=1 AND deleted_at IS NULL", (skill_id,))
        if not skill:
            raise DomainError("只能基于当前启用的 Skill 运行 GEPA")
        contract_key = skill["skill_key"] or skill["name"]
        vault = EvalVault(self.db)
        contracts = self.db.one("SELECT COUNT(*) n FROM skill_contracts WHERE skill_id=?", (contract_key,))["n"]
        if not 5 <= contracts <= 10:
            raise DomainError("该 Skill 尚未绑定 5–10 条行为回归契约")
        run_id, now = _id(), utcnow()
        training = _training(EvolutionDataset(self.db), contract_key, limit=12)
        status = "queued" if training["cases"] else "insufficient_data"
        self.db.execute(
            """INSERT INTO gepa_runs(id,skill_id,contract_key,schedule_key,status,candidate_count,budget_json,created_at,completed_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (run_id, skill_id, contract_key, schedule_key, status, candidate_count,
             json.dumps(BUDGET), now, now if status != "queued" else None),
        )
        return self.get_run(run_id)

    def run(self, skill_id: str, candidate_count: int = 2, schedule_key: str | None = None) -> dict:
        prepared = self.prepare(skill_id, candidate_count, schedule_key)
        return self.execute(prepared["id"]) if prepared["status"] == "queued" else prepared

    def _before_call(self, evaluation: bool = False) -> None:
        self._calls += 1
        self._evaluations += int(evaluation)
        if self._calls > MAX_PROVIDER_CALLS or self._evaluations > MAX_EVALUATIONS or time.monotonic() > self._deadline:
            raise DomainError("GEPA 已达到本次模型调用、推演次数或时间预算上限")

    def _runner(self, skill, prompt_body: str) -> Callable[[dict], dict]:
        def invoke(case: dict) -> dict:
            self._before_call(evaluation=True)
            prompt = f"{prompt_body}\n\n任务输入：\n{case['input']}"
            result = self.provider.generate(skill["bound_emp"] or "qingcheng", prompt, timeout=120)
            tokens = max(1, (len(prompt) + len(result["text"])) // 4)
            return {"text": result["text"], "provider": result["provider"], "model": result["model"],
                    "latency_ms": result.get("latency_ms"), "token_usage": {"total_tokens": tokens, "estimated": True}}
        return invoke

    def execute(self, run_id: str) -> dict:
        run = self.db.one("SELECT * FROM gepa_runs WHERE id=?", (run_id,))
        if not run or run["status"] != "queued":
            raise DomainError("GEPA 运行不存在或已经开始")
        skill = self.db.one("SELECT * FROM skills_registry WHERE id=? AND is_current=1 AND enabled=1 AND deleted_at IS NULL", (run["skill_id"],))
        if not skill:
            raise DomainError("GEPA 基础 Skill 已变化或停用")
        self._calls = self._evaluations = 0
        self._deadline = time.monotonic() + MAX_SECONDS
        self.db.execute("UPDATE gepa_runs SET status='running',started_at=? WHERE id=?", (utcnow(), run_id))
        try:
            vault, dataset = EvalVault(self.db), EvolutionDataset(self.db)
            baseline = vault.run_skill_dataset("dev_select", run["contract_key"], self._runner(skill, skill["prompt_body"]))
            self.db.execute("UPDATE gepa_runs SET baseline_dev_json=? WHERE id=?", (json.dumps(_metrics(baseline)), run_id))
            training = _training(dataset, run["contract_key"], limit=12)
            for index in range(run["candidate_count"]):
                self._reflect(run, skill, training, index, baseline)
            rows = [dict(row) for row in self.db.fetch("SELECT * FROM gepa_candidates WHERE run_id=?", (run_id,))]
            eligible = [row for row in rows if _score(row["dev_metrics_json"]) > _score(baseline)]
            frontier = _pareto(eligible)
            frontier_ids = {row["id"] for row in frontier}
            for row in rows:
                status = "selected" if row["id"] in frontier_ids else ("dev_rejected" if row not in eligible else "dominated")
                self.db.execute("UPDATE gepa_candidates SET status=? WHERE id=?", (status, row["id"]))
            self.db.execute("UPDATE gepa_runs SET pareto_frontier_json=? WHERE id=?",
                            (json.dumps([row["id"] for row in frontier]), run_id))
            if not frontier:
                return self._finish(run_id, "no_winner")
            winner = max(frontier, key=lambda row: (_score(row["dev_metrics_json"]),
                                                    -_json(row["dev_metrics_json"])["avg_tokens"],
                                                    -_json(row["dev_metrics_json"])["avg_latency_ms"]))
            gate = vault.gate_upgrade(run["contract_key"], baseline=self._runner(skill, skill["prompt_body"]),
                                      candidate=self._runner(skill, winner["proposed_prompt"]),
                                      candidate_id=winner["id"], dev_selected=True)
            self.db.execute("UPDATE gepa_candidates SET gate_json=? WHERE id=?", (json.dumps(gate), winner["id"]))
            if not gate["passed"]:
                return self._finish(run_id, "gate_rejected", winner["id"], "gate_rejected")
            candidate = self.db.one("SELECT * FROM gepa_candidates WHERE id=?", (winner["id"],))
            report = CrossFamilyCritic(self.provider).audit(dict(candidate), gate,
                                                            before_call=lambda: self._before_call())
            audit_id = _id()
            self.db.execute(
                """INSERT INTO gepa_audits(id,candidate_id,generation_family,critic_provider,critic_model,critic_route,
                   critic_family,verdict,report_json,raw_report,single_family_warning,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (audit_id, winner["id"], report["generation_family"], report["critic_provider"],
                 report["critic_model"], report["critic_route"], report["critic_family"], report["verdict"],
                 json.dumps(report["report"], ensure_ascii=False), report["raw_report"],
                 int(report["single_family_warning"]), utcnow()),
            )
            if report["single_family_warning"]:
                return self._finish(run_id, "blocked_single_family", winner["id"], "blocked_single_family")
            if report["verdict"] != "PASS":
                return self._finish(run_id, "audit_rejected", winner["id"], "audit_rejected")
            return self._finish(run_id, "awaiting_human", winner["id"], "awaiting_human")
        except Exception as exc:
            self.db.execute("UPDATE gepa_runs SET status='failed',error=?,completed_at=? WHERE id=?",
                            (f"{type(exc).__name__}: {str(exc)[:300]}", utcnow(), run_id))
            raise

    def _reflect(self, run, skill, training: dict, index: int, baseline: dict) -> None:
        prompt = (
            "你是 GEPA 反思变异器。只能依据 train_evolve 的真实失败、打回原因和 Edit-Diff，"
            "提出一个定向 Skill/Prompt 变异；不得读取或询问 private_holdout，不得修改断言，不得削弱人工门禁。"
            "保留原 Skill 的有效约束，避免为单一用例硬编码答案。输出 JSON："
            '{"proposed_prompt":"完整候选","rationale":"失败证据→变异→预期权衡"}。\n'
            f"变异序号 {index + 1}；公开开发集基线 {_score(baseline):.3f}。\n当前 Skill：\n{skill['prompt_body']}\n"
            "公开训练证据：\n" + json.dumps(training, ensure_ascii=False)[:24000]
        )
        self._before_call()
        result = self.telemetry.llm_call(
            operation="gepa.reflect", prompt=prompt,
            invoke=lambda: self.provider.generate(skill["bound_emp"] or "qingcheng", prompt, timeout=180),
            skill_id=run["skill_id"], skill_version=skill["version"], prompt_version="gepa-v1",
            object_type="gepa_run", object_id=f"{run['id']}:{index + 1}",
        )
        candidate = _object(result["text"])
        if candidate["proposed_prompt"] == skill["prompt_body"]:
            raise DomainError("GEPA 候选与基线完全相同")
        candidate_id, diff = _id(), "\n".join(unified_diff(
            skill["prompt_body"].splitlines(), candidate["proposed_prompt"].splitlines(),
            fromfile=f"当前 · {skill['version']}", tofile=f"GEPA 候选 {index + 1}", lineterm="",
        ))
        metrics = EvalVault(self.db).run_skill_dataset("dev_select", run["contract_key"],
                                                       self._runner(skill, candidate["proposed_prompt"]))
        from ..subscriptions import discover_subscriptions
        receipt = {"provider": result["provider"], "model": result["model"], "route": result.get("route")}
        family = generation_family(receipt, discover_subscriptions().get("routes", []))
        self.db.execute(
            """INSERT INTO gepa_candidates(id,run_id,skill_id,base_version_id,base_fingerprint,base_prompt,
               proposed_prompt,rationale,diff,generation_provider,generation_model,generation_route,generation_family,
               generation_trace_id,dev_metrics_json,status,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (candidate_id, run["id"], run["skill_id"], skill["id"], _fingerprint(dict(skill)), skill["prompt_body"],
             candidate["proposed_prompt"], candidate["rationale"], diff, result["provider"], result["model"],
             result.get("route"), family, result["trace_id"], json.dumps(_metrics(metrics)), "generated", utcnow()),
        )

    def _finish(self, run_id: str, status: str, winner_id: str | None = None,
                candidate_status: str | None = None) -> dict:
        with self.db.transaction() as conn:
            if winner_id and candidate_status:
                conn.execute("UPDATE gepa_candidates SET status=? WHERE id=?", (candidate_status, winner_id))
            conn.execute("UPDATE gepa_runs SET status=?,winner_candidate_id=?,completed_at=? WHERE id=?",
                         (status, winner_id, utcnow(), run_id))
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict:
        row = self.db.one("SELECT * FROM gepa_runs WHERE id=?", (run_id,))
        if not row:
            raise DomainError("GEPA 运行不存在")
        result = dict(row)
        for key in ("budget_json", "baseline_dev_json", "pareto_frontier_json"):
            result[key[:-5]] = _json(result.pop(key)) if result.get(key) else None
        result["candidates"] = self.list_candidates(run_id=run_id)
        return result

    def list_candidates(self, skill_id: str | None = None, run_id: str | None = None) -> list[dict]:
        clauses, params = [], []
        if skill_id:
            clauses.append("c.skill_id=?"); params.append(skill_id)
        if run_id:
            clauses.append("c.run_id=?"); params.append(run_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = self.db.fetch("SELECT c.* FROM gepa_candidates c" + where + " ORDER BY c.created_at DESC", tuple(params))
        result = []
        for row in rows:
            item = _candidate_row(row)
            review = self.db.one("SELECT * FROM gepa_audits WHERE candidate_id=?", (item["id"],))
            if review:
                item["audit"] = dict(review)
                item["audit"]["report"] = _json(item["audit"].pop("report_json"))
            else:
                item["audit"] = None
            result.append(item)
        return result

    def approve(self, candidate_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "人工批准 GEPA Skill 升级")
        assert_not_engaged(self.db, "GEPA 批准")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM gepa_candidates WHERE id=?", (candidate_id,)).fetchone()
            review = conn.execute("SELECT * FROM gepa_audits WHERE candidate_id=?", (candidate_id,)).fetchone()
            if not row or row["status"] != "awaiting_human":
                raise DomainError("候选尚未通过全部门禁，或已经处理")
            if (not review or review["verdict"] != "PASS" or review["single_family_warning"] or
                    review["generation_family"] == review["critic_family"] or not _json(row["gate_json"]).get("passed")):
                raise DomainError("缺少有效的私有门禁与异构第二模型审计")
            base = conn.execute("SELECT * FROM skills_registry WHERE id=? AND is_current=1 AND enabled=1 AND deleted_at IS NULL",
                                (row["base_version_id"],)).fetchone()
            if not base or _fingerprint(dict(base)) != row["base_fingerprint"]:
                raise DomainError("基础 Skill 已变化，请重新运行 GEPA")
            version_id = _id()
            version = f"{base['version']}.gepa-{candidate_id[:8]}"
            _insert_skill_version(conn, version_id, {**dict(base), "version": version,
                                  "prompt_body": row["proposed_prompt"], "enabled": 1,
                                  "eval_pass_rate": _json(row["gate_json"])["candidate_score"]}, base["id"])
            conn.execute("UPDATE gepa_candidates SET status='approved',approved_version_id=?,approved_at=? WHERE id=?",
                         (version_id, actor["at"], candidate_id))
            conn.execute("UPDATE gepa_runs SET status='completed' WHERE id=?", (row["run_id"],))
            audit(conn, "gepa_candidate_approve", "gepa_candidate", candidate_id, actor,
                  {"new_version_id": version_id, "audit_id": review["id"]})
        return {"candidate": next(item for item in self.list_candidates(run_id=row["run_id"]) if item["id"] == candidate_id),
                "skill": self.db.one("SELECT * FROM skills_registry WHERE id=?", (version_id,))}

    def rollback(self, candidate_id: str, human_token: str = "") -> dict:
        actor = require_human(human_token, "人工回滚 GEPA Skill 升级")
        assert_not_engaged(self.db, "GEPA 回滚")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM gepa_candidates WHERE id=? AND status='approved'", (candidate_id,)).fetchone()
            if not row:
                raise DomainError("只有已批准的 GEPA 候选可以回滚")
            current = conn.execute("SELECT * FROM skills_registry WHERE id=? AND is_current=1 AND deleted_at IS NULL",
                                   (row["approved_version_id"],)).fetchone()
            if not current:
                raise DomainError("该升级已不是当前版本，不能覆盖后续人工变更")
            version_id = _id()
            _insert_skill_version(conn, version_id, {**dict(current),
                                  "version": f"{current['version']}.rollback-{candidate_id[:6]}",
                                  "prompt_body": row["base_prompt"], "eval_pass_rate": 0, "enabled": 1}, current["id"])
            conn.execute("UPDATE gepa_candidates SET status='rolled_back',rollback_version_id=?,rolled_back_at=? WHERE id=?",
                         (version_id, actor["at"], candidate_id))
            audit(conn, "gepa_candidate_rollback", "gepa_candidate", candidate_id, actor,
                  {"rollback_version_id": version_id})
        return {"candidate": next(item for item in self.list_candidates(run_id=row["run_id"]) if item["id"] == candidate_id),
                "skill": self.db.one("SELECT * FROM skills_registry WHERE id=?", (version_id,))}
