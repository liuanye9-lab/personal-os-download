from __future__ import annotations

import ast
import difflib
import json
import os
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ..config import PROJECT_ROOT
from .base import DomainError

MAX_STEPS = 12
MAX_SECONDS = 60
EVAL_TIMEOUT = 5
_PARAMETERS = ("TITLE_WEIGHT", "COVERAGE_WEIGHT", "RETRIEVAL_WEIGHT", "FUSION_WEIGHT")


def _limits() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    if sys.platform != "darwin":
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))


def evaluate_frozen(root: Path) -> dict:
    """Run only the frozen public evaluator in an isolated, resource-bounded subprocess."""
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(root / "eval_frozen.py")], cwd=root,
        env={"PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONHASHSEED": "0"},
        capture_output=True, text=True, timeout=EVAL_TIMEOUT, preexec_fn=_limits, check=False,
    )
    if result.returncode != 0:
        raise DomainError(f"棘轮冻结评测失败：{result.stderr.strip()[:400]}")
    try:
        payload = json.loads(result.stdout.strip())
    except json.JSONDecodeError as exc:
        raise DomainError("棘轮评测没有返回合法 JSON") from exc
    if not isinstance(payload.get("score"), (int, float)) or not isinstance(payload.get("regressions"), list):
        raise DomainError("棘轮评测缺少分数或零退化结果")
    payload["wall_ms"] = round((time.monotonic() - started) * 1000, 2)
    return payload


class RatchetOptimizer:
    """Propose a strict-improvement diff without ever writing the repository."""

    def __init__(self, root: Path | None = None):
        self.root = root or PROJECT_ROOT / "evals" / "ratchet"

    @staticmethod
    def _constants(source: str) -> dict[str, float]:
        values = {}
        for node in ast.parse(source).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                if name in _PARAMETERS:
                    values[name] = float(ast.literal_eval(node.value))
        if set(values) != set(_PARAMETERS):
            raise DomainError("优化目标缺少受控评分常量")
        return values

    @staticmethod
    def _candidate(source: str, name: str, value: float) -> str:
        updated, count = re.subn(rf"(?m)^{name} = [0-9.]+$", f"{name} = {value:.4f}", source)
        if count != 1:
            raise DomainError(f"无法唯一定位优化参数 {name}")
        return updated

    def optimize(self, max_steps: int = MAX_STEPS) -> dict:
        budget = max(1, min(MAX_STEPS, int(max_steps)))
        original = (self.root / "target_ranker.py").read_text(encoding="utf-8")
        constants = self._constants(original)
        baseline = evaluate_frozen(self.root)
        best_score, best_source = float(baseline["score"]), original
        best_metrics = baseline
        started = time.monotonic()
        steps = 0
        with tempfile.TemporaryDirectory(prefix="pos-ratchet-") as directory:
            sandbox = Path(directory) / "ratchet"
            shutil.copytree(self.root, sandbox, ignore=shutil.ignore_patterns("__pycache__"))
            grid = [(factor, coverage) for factor in (0.75, 0.5, 0.25, 1.25) for coverage in (1.0, 2.0)]
            for factor, coverage_factor in grid:
                if steps >= budget or time.monotonic() - started >= MAX_SECONDS:
                    break
                title = max(0.1, min(10.0, constants["TITLE_WEIGHT"] * factor))
                coverage = max(0.1, min(10.0, constants["COVERAGE_WEIGHT"] * coverage_factor))
                candidate = self._candidate(self._candidate(original, "TITLE_WEIGHT", title),
                                            "COVERAGE_WEIGHT", coverage)
                (sandbox / "target_ranker.py").write_text(candidate, encoding="utf-8")
                metrics = evaluate_frozen(sandbox)
                steps += 1
                if not metrics["regressions"] and float(metrics["score"]) > best_score:
                    best_score, best_source, best_metrics = float(metrics["score"]), candidate, metrics
        diff = "".join(difflib.unified_diff(
            original.splitlines(keepends=True), best_source.splitlines(keepends=True),
            fromfile="a/evals/ratchet/target_ranker.py", tofile="b/evals/ratchet/target_ranker.py",
        )) if best_source != original else ""
        return {"baseline": baseline, "candidate": best_metrics, "steps": steps,
                "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
                "budget": {"max_steps": MAX_STEPS, "max_seconds": MAX_SECONDS, "eval_timeout": EVAL_TIMEOUT},
                "improved": bool(diff), "diff": diff, "applied": False,
                "human_pr_required": True, "repository_unchanged": True}
