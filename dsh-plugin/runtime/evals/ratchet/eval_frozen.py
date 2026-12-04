from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROGRAM_SOURCE_SHA256 = "d3d5873cb86a39b1fa23fef230fc9583d62082dd518c40f679e781015d0c3f73"
BASELINE_RANKS = {"coverage": 2, "stable": 1, "single": 1}
FROZEN_CASES = [
    {"query_id": "coverage", "terms": ["alpha", "beta", "gamma"], "relevant": ["A"], "candidates": [
        {"id": "A", "title": "alpha", "excerpt": "beta gamma", "match_excerpt": ""},
        {"id": "B", "title": "alpha beta", "excerpt": "", "match_excerpt": ""},
    ]},
    {"query_id": "stable", "terms": ["gamma", "delta"], "relevant": ["C"], "candidates": [
        {"id": "C", "title": "gamma delta", "excerpt": "", "match_excerpt": ""},
        {"id": "D", "title": "gamma", "excerpt": "delta", "match_excerpt": ""},
    ]},
    {"query_id": "single", "terms": ["omega"], "relevant": ["E"], "candidates": [
        {"id": "E", "title": "omega", "excerpt": "evidence", "match_excerpt": ""},
        {"id": "F", "title": "other", "excerpt": "omega", "match_excerpt": ""},
    ]},
]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_eval(text: str) -> str:
    return re.sub(r'PROGRAM_SOURCE_SHA256 = ".*"', 'PROGRAM_SOURCE_SHA256 = "<canonical>"', text)


def _canonical_program(text: str) -> str:
    return re.sub(r"(?m)^EVAL_FROZEN_SHA256:.*$", "EVAL_FROZEN_SHA256: <canonical>", text)


def verify_boundaries() -> None:
    eval_text = (ROOT / "eval_frozen.py").read_text(encoding="utf-8")
    program_text = (ROOT / "program.md").read_text(encoding="utf-8")
    match = re.search(r"(?m)^EVAL_FROZEN_SHA256:\s*([0-9a-f]{64})\s*$", program_text)
    if not match or _sha(_canonical_eval(eval_text)) != match.group(1):
        raise RuntimeError("冻结评测 eval_frozen.py 哈希校验失败")
    if _sha(_canonical_program(program_text)) != PROGRAM_SOURCE_SHA256:
        raise RuntimeError("优化边界 program.md 哈希校验失败")
    tree = ast.parse((ROOT / "target_ranker.py").read_text(encoding="utf-8"))
    if any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in ast.walk(tree)):
        raise RuntimeError("target_ranker.py 禁止导入与 I/O")
    forbidden = {"eval", "exec", "open", "compile", "__import__", "input"}
    if any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in forbidden
           for node in ast.walk(tree)):
        raise RuntimeError("target_ranker.py 含禁止调用")


def _load_target():
    verify_boundaries()
    spec = importlib.util.spec_from_file_location("ratchet_target", ROOT / "target_ranker.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载唯一优化目标")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def evaluate() -> dict:
    target = _load_target()
    per_query, reciprocal = {}, []
    for case in FROZEN_CASES:
        ranked = target.rank_candidates(case["candidates"], case["terms"])
        ids = [item["id"] for item in ranked]
        rank = min(ids.index(item) + 1 for item in case["relevant"] if item in ids)
        per_query[case["query_id"]] = rank
        reciprocal.append(1.0 / rank)
    regressions = [key for key, rank in per_query.items() if rank > BASELINE_RANKS[key]]
    return {"score": sum(reciprocal) / len(reciprocal), "metric": "mean_reciprocal_rank",
            "per_query": per_query, "baseline_ranks": BASELINE_RANKS,
            "regressions": regressions, "case_count": len(FROZEN_CASES)}


if __name__ == "__main__":
    try:
        print(json.dumps(evaluate(), ensure_ascii=False, sort_keys=True))
    except (RuntimeError, ValueError, SyntaxError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2) from exc
