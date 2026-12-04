"""Real, route-verified cross-family adversarial review for GEPA candidates."""
from __future__ import annotations

import json
import re
from typing import Any

from ..providers import ProviderRouter
from ..subscriptions import discover_subscriptions
from .base import DomainError


_FAMILIES = (
    ("openai", ("openai", "gpt", "codex")),
    ("google", ("google", "gemini")),
    ("anthropic", ("anthropic", "claude")),
    ("deepseek", ("deepseek",)),
    ("alibaba", ("alibaba", "qwen", "tongyi")),
    ("bytedance", ("bytedance", "doubao", "seed")),
    ("moonshot", ("moonshot", "kimi")),
    ("zhipu", ("zhipu", "glm")),
    ("meta", ("meta", "llama")),
)


def model_family(provider: str, model: str, route: str | None = None,
                 upstream_provider: str | None = None) -> str:
    explicit = (upstream_provider or "").strip().lower()
    haystack = " ".join((explicit or provider, route or "", model)).lower()
    for family, needles in _FAMILIES:
        if any(needle in haystack for needle in needles):
            return family
    return explicit or (provider or route or "unknown").strip().lower()


def generation_family(receipt: dict[str, Any], routes: list[dict[str, Any]]) -> str:
    if receipt.get("provider") != "dsh":
        return model_family(str(receipt.get("provider", "")), str(receipt.get("model", "")))
    match = next((route for route in routes
                  if (route.get("dsh_provider"), route.get("dsh_model")) ==
                  (receipt.get("route"), receipt.get("model"))), None)
    return model_family("dsh", str(receipt.get("model", "")), str(receipt.get("route") or ""),
                        str((match or {}).get("upstream_provider") or ""))


def independent_route(receipt: dict[str, Any], catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    catalog = catalog or discover_subscriptions()
    routes = catalog.get("routes", [])
    source_family = generation_family(receipt, routes)
    for route in routes:
        critic_family = model_family("dsh", str(route.get("dsh_model", "")),
                                     str(route.get("dsh_provider") or ""),
                                     str(route.get("upstream_provider") or ""))
        if critic_family != source_family:
            return {"route": route, "generation_family": source_family, "critic_family": critic_family,
                    "single_family_warning": False}
    return {"route": None, "generation_family": source_family, "critic_family": "unconfigured",
            "single_family_warning": True}


def _object(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise DomainError("异构审计没有返回结构化报告")
    try:
        value = json.loads(match.group(0))
    except ValueError as exc:
        raise DomainError("异构审计报告不是有效 JSON") from exc
    if not isinstance(value, dict) or value.get("verdict") not in {"PASS", "FAIL"}:
        raise DomainError("异构审计必须给出原子化 PASS/FAIL")
    findings = value.get("findings")
    if not isinstance(findings, list) or any(not isinstance(item, dict) for item in findings):
        raise DomainError("异构审计 findings 必须是结构化列表")
    return value


class CrossFamilyCritic:
    def __init__(self, provider: ProviderRouter):
        self.provider = provider

    def audit(self, candidate: dict[str, Any], gate: dict[str, Any],
              before_call=lambda: None) -> dict[str, Any]:
        receipt = {"provider": candidate["generation_provider"], "model": candidate["generation_model"],
                   "route": candidate.get("generation_route")}
        choice = independent_route(receipt)
        base = {"generation_family": choice["generation_family"],
                "critic_family": choice["critic_family"],
                "single_family_warning": choice["single_family_warning"]}
        if choice["single_family_warning"]:
            return {**base, "critic_provider": "unconfigured", "critic_model": "unconfigured",
                    "critic_route": None, "verdict": "BLOCKED",
                    "report": {"findings": [{"severity": "blocker", "category": "heterogeneous_audit",
                                             "evidence": "没有与生成模型不同家族的已配置真实路由"}]},
                    "raw_report": "single_family_warning"}
        route = choice["route"]
        prompt = (
            "你是独立的对抗审查员，不是候选作者。只审查下面公开候选与聚合指标；不得索要私有验收集。\n"
            "重点排查过拟合、刷分捷径、破坏既有约束、人工门禁/安全边界削弱。输出 JSON："
            '{"verdict":"PASS|FAIL","findings":[{"severity":"info|major|blocker",'
            '"category":"overfit|shortcut|constraint|safety|other","evidence":"具体依据"}]}。'
            "发现 blocker 必须 FAIL；没有证据不得猜测。\n"
            + json.dumps({"base_prompt": candidate["base_prompt"],
                          "candidate_prompt": candidate["proposed_prompt"],
                          "mutation_rationale": candidate["rationale"], "public_gate": gate},
                         ensure_ascii=False)
        )
        before_call()
        result = self.provider.generate_for_route(
            "tiemian", prompt, dsh_provider=route["dsh_provider"], dsh_model=route["dsh_model"], timeout=180,
        )
        if (result.get("route"), result.get("model")) != (route["dsh_provider"], route["dsh_model"]):
            raise DomainError("异构审计实际回执与指定第二路由不一致")
        report = _object(result["text"])
        return {**base, "critic_provider": result["provider"], "critic_model": result["model"],
                "critic_route": result["route"], "verdict": report["verdict"],
                "report": report, "raw_report": result["text"][:12000]}
