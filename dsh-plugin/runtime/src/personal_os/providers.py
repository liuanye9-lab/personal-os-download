from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import yaml

from .config import PROJECT_ROOT, load_config
from .db import Database
from .dsh_setup import dsh_model_overlay, subscription_entrypoint
from .human_gate import assert_not_engaged
from .observability import log_event
from .products import DIRECT_PROVIDERS, is_standalone


class ProviderError(RuntimeError):
    pass


class ProviderRouter:
    """Local DSH first, with explicit Codex CLI / Gemini / Doubao fallback slots."""

    def __init__(self, db: Database | None = None):
        self.db = db or Database()

    @staticmethod
    def _hot() -> dict:
        directory = PROJECT_ROOT / "config"
        try:
            contents = (directory / "providers.json").read_text(encoding="utf-8")
        except FileNotFoundError:
            contents = (directory / "providers.default.json").read_text(encoding="utf-8")
        try:
            config = json.loads(contents)
        except ValueError as exc:
            raise ProviderError("模型路由配置不是有效的 JSON") from exc
        if not isinstance(config, dict):
            raise ProviderError("模型路由配置必须是对象")
        return config

    def binding(self, employee_id: str) -> dict:
        employee = self.db.one("SELECT provider,model,monthly_budget_usd,spent_usd,auto_downgrade FROM employees WHERE id=?", (employee_id,))
        if not employee:
            raise ProviderError("数字员工不存在")
        if is_standalone():
            route = load_config().get("standalone_routes", {}).get(employee_id)
            if not isinstance(route, dict) or not route.get("provider") or not route.get("model"):
                raise ProviderError("Personal OS 独立应用版尚未绑定非 DSH 模型，请先在模型设置中完成绑定")
            provider, model = str(route["provider"]), str(route["model"])
            if provider not in DIRECT_PROVIDERS:
                raise ProviderError("Personal OS 独立应用版禁止使用 DSH 或未知 Provider，请重新绑定")
            from .subscriptions import configured_direct_route
            if not configured_direct_route(provider, model):
                raise ProviderError("独立应用版绑定的模型已不在当前目录中，请重新绑定")
            employee.update(provider=provider, model=model, downgraded=False)
            employee.pop("dsh_provider", None)
            employee.pop("dsh_model", None)
            return employee
        hot = self._hot()
        employee.update(hot.get("employees", {}).get(employee_id, {}))
        employee.update(load_config().get("ai_routes", {}).get(employee_id, {}))
        employee["downgraded"] = False
        budget_model = hot.get("budget_downgrade_model", {}).get(employee["provider"])
        if employee["spent_usd"] >= employee["monthly_budget_usd"] and employee["auto_downgrade"] and budget_model:
            employee["model"] = budget_model
            employee["downgraded"] = True
            log_event("provider_budget_downgrade", employee_id=employee_id, provider=employee["provider"], model=employee["model"])
        return employee

    def generate(self, employee_id: str, prompt: str, timeout: int = 120) -> dict:
        assert_not_engaged(self.db, "Provider 调用")
        binding = self.binding(employee_id)
        hot = self._hot()
        providers = ([binding["provider"]] if is_standalone() else
                     [binding["provider"]] + [p for p in hot.get("fallback_order", []) if p != binding["provider"]])
        if not is_standalone() and binding["provider"] == "dsh" and (binding.get("dsh_provider") or binding.get("dsh_model")):
            providers.insert(1, "dsh_default")
        errors = []
        for provider in providers:
            started = time.perf_counter()
            try:
                model = binding["model"] if provider == binding["provider"] else load_config()["providers"].get(provider, {}).get("model", binding["model"])
                route = None
                if provider in {"dsh", "dsh_default"}:
                    if provider == binding["provider"]:
                        text, route, model = self._dsh(prompt, timeout, binding.get("dsh_provider"), binding.get("dsh_model"))
                    else:
                        text, route, model = self._dsh(prompt, timeout)
                elif provider == "codex_cli":
                    text = self._codex(prompt, model, timeout)
                elif provider == "gemini":
                    text = self._gemini(prompt, model, timeout)
                elif provider == "doubao":
                    text = self._doubao(prompt, model, timeout)
                else:
                    raise ProviderError(f"未知 Provider: {provider}")
                if not text.strip():
                    raise ProviderError("模型返回空内容")
                actual_provider = "dsh" if provider == "dsh_default" else provider
                result = {"provider": actual_provider, "model": model, "text": text.strip(), "fallback": provider != binding["provider"], "downgraded": binding["downgraded"], "latency_ms": round((time.perf_counter() - started) * 1000)}
                if route:
                    result["route"] = route
                if result["fallback"]:
                    log_event("provider_fallback_succeeded", employee_id=employee_id, provider=provider, model=model)
                return result
            except Exception as exc:
                errors.append(f"{provider}: {exc}")
                log_event("provider_attempt_failed", employee_id=employee_id, provider=provider, model=binding["model"], error_type=type(exc).__name__)
        log_event("provider_all_failed", employee_id=employee_id, providers=providers)
        raise ProviderError("所有 Provider 均不可用；" + " | ".join(errors))

    def generate_for_route(self, employee_id: str, prompt: str, *, dsh_provider: str | None = None,
                           dsh_model: str | None = None, provider: str | None = None,
                           model: str | None = None, timeout: int = 120) -> dict:
        """Run one explicit route without changing a binding or trying another Provider."""
        assert_not_engaged(self.db, "工作流模型调用")
        if not self.db.one("SELECT 1 FROM employees WHERE id=?", (employee_id,)):
            raise ProviderError("数字员工不存在")
        started = time.perf_counter()
        if is_standalone():
            from .subscriptions import configured_direct_route
            if dsh_provider or dsh_model or provider == "dsh":
                raise ProviderError("Personal OS 独立应用版禁止在工作流中使用 DSH")
            if not provider or not model or not configured_direct_route(provider, model):
                raise ProviderError("指定的 Provider 与模型未在当前独立应用版模型目录中启用")
            if provider == "codex_cli":
                text = self._codex(prompt, model, timeout)
            elif provider == "gemini":
                text = self._gemini(prompt, model, timeout)
            elif provider == "doubao":
                text = self._doubao(prompt, model, timeout)
            else:
                raise ProviderError(f"未知 Provider: {provider}")
            if not text.strip():
                raise ProviderError("指定模型返回空内容")
            return {"provider": provider, "model": model, "text": text.strip(),
                    "fallback": False, "downgraded": False,
                    "latency_ms": round((time.perf_counter() - started) * 1000)}

        from .subscriptions import configured_dsh_route
        if provider and provider != "dsh":
            raise ProviderError("Personal OS 插件版工作流仅支持 DSH 路由")
        if not dsh_provider or not dsh_model:
            raise ProviderError("插件版工作流缺少明确的 DSH 账号与模型")
        if not configured_dsh_route(dsh_provider, dsh_model):
            raise ProviderError("指定的 DSH 路由已不可用，请在模板中重新选择模型")
        text, route, actual_model = self._dsh(prompt, timeout, dsh_provider, dsh_model)
        if not text.strip() or (route, actual_model) != (dsh_provider, dsh_model):
            raise ProviderError("DSH 未返回指定路由的有效结果")
        return {"provider": "dsh", "route": route, "model": actual_model, "text": text.strip(),
                "fallback": False, "downgraded": False,
                "latency_ms": round((time.perf_counter() - started) * 1000)}

    @staticmethod
    def _dsh_route(settings: dict) -> tuple[str, str]:
        """Read the model route that the local DSH headless profile will actually use."""
        dsh_home = Path(settings.get("home") or os.environ.get("DSH_HOME", "~/.dsh")).expanduser()
        patch = dsh_home / "profiles" / settings.get("profile", "headless") / "cordis.patch.yml"
        try:
            entries = yaml.safe_load(patch.read_text(encoding="utf-8")) or []
        except Exception as exc:
            raise ProviderError(f"无法读取 DSH 实际模型路由：{patch}；{exc}") from exc
        for entry in entries:
            if entry.get("id") == "agent-default-model":
                config = entry.get("config") or {}
                route, model = str(config.get("provider", "")).strip(), str(config.get("model", "")).strip()
                if route and model:
                    return route, model
        raise ProviderError(f"DSH 配置缺少 agent-default-model：{patch}")

    @classmethod
    def _dsh(cls, prompt: str, timeout: int, dsh_provider: str | None = None, dsh_model: str | None = None) -> tuple[str, str, str]:
        settings = load_config().get("providers", {}).get("dsh", {})
        default = "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
        configured = settings.get("command") or default
        executable = configured if Path(configured).is_absolute() else shutil.which(configured)
        if not executable or not Path(executable).exists():
            raise ProviderError(f"未找到 DSH CLI：{configured}")
        default_route, default_model = cls._dsh_route(settings)
        route, model = dsh_provider or default_route, dsh_model or default_model
        dsh_home = str(Path(settings.get("home") or os.environ.get("DSH_HOME", "~/.dsh")).expanduser())
        env = os.environ.copy()
        env["DSH_HOME"] = dsh_home
        # The desktop app injects HTTP and SOCKS proxies, while the verified local DSH
        # route works directly. Default this child process to direct networking; an
        # explicit proxy_mode="inherit" keeps HTTP proxies but still drops unsupported SOCKS.
        proxy_mode = settings.get("proxy_mode", "direct")
        for key in ("all_proxy", "ALL_PROXY", "http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY"):
            value = env.get(key, "").strip().lower()
            if proxy_mode == "direct" or value.startswith(("socks://", "socks4://", "socks4a://", "socks5://", "socks5h://")):
                env.pop(key, None)
        custom_route = (route, model) != (default_route, default_model)
        try:
            plugin = subscription_entrypoint(Path(dsh_home), settings.get("profile", "headless")) if custom_route else None
            with dsh_model_overlay(route if custom_route else None, model if custom_route else None, plugin) as overlay:
                command = [str(executable), settings.get("profile", "headless")]
                if overlay:
                    command.extend(["--patch", overlay])
                command.extend(["--permission-mode", "read-only", "--approval-policy", "never", "-"])
                # Credentials stay inside DSH's own credentials service; Personal OS never reads or forwards API keys.
                result = subprocess.run(command, input=prompt, text=True, capture_output=True, timeout=timeout, check=False, env=env)
        except subprocess.TimeoutExpired as exc:
            raise ProviderError(f"DSH 模型调用超过 {timeout} 秒") from exc
        if result.returncode:
            diagnostic = result.stderr.strip() or result.stdout.strip() or "DSH headless 执行失败"
            lines = [line for line in diagnostic.splitlines() if "SecCodeCopyGuestWithAttributes" not in line and "Node.js environment variables are disabled" not in line]
            raise ProviderError("\n".join(lines[-8:])[-1800:])
        text = result.stdout.strip()
        if not text:
            raise ProviderError(result.stderr.strip()[-800:] or "DSH 模型返回空内容")
        return text, route, model

    @staticmethod
    def _codex(prompt: str, model: str, timeout: int) -> str:
        executable = shutil.which("codex")
        if not executable:
            raise ProviderError("未安装 codex CLI")
        result = subprocess.run([executable, "exec", "--model", model, "-"], input=prompt, text=True, capture_output=True, timeout=timeout, check=False)
        if result.returncode:
            raise ProviderError(result.stderr.strip() or "codex 执行失败")
        return result.stdout.strip()

    @staticmethod
    def _gemini(prompt: str, model: str, timeout: int) -> str:
        config = load_config()["providers"]["gemini"]
        key = os.environ.get(config.get("api_key_env", "GEMINI_API_KEY"), "")
        if not key:
            raise ProviderError("未配置 GEMINI_API_KEY")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        response = httpx.post(url, headers={"x-goog-api-key": key}, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=timeout)
        response.raise_for_status()
        data = response.json()
        return "".join(part.get("text", "") for candidate in data.get("candidates", []) for part in candidate.get("content", {}).get("parts", []))

    @staticmethod
    def _doubao(prompt: str, model: str, timeout: int) -> str:
        config = load_config()["providers"]["doubao"]
        key = os.environ.get(config.get("api_key_env", "ARK_API_KEY"), "")
        if not key:
            raise ProviderError("豆包工作封闭额度不能导出时属于正常降级；未配置 ARK_API_KEY")
        response = httpx.post(config["base_url"].rstrip("/") + "/chat/completions", headers={"Authorization": f"Bearer {key}"}, json={"model": model, "messages": [{"role": "user", "content": prompt}]}, timeout=timeout)
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]

    def run_luban_isolated(self, repository: str, prompt: str) -> dict:
        """Create a real Git worktree before delegating coding to codex-acp/Codex CLI."""
        repo = Path(repository).expanduser().resolve()
        if not (repo / ".git").exists():
            raise ProviderError("鲁班需要已有 Git 仓库，拒绝在非隔离目录改代码")
        branch = f"luban/{uuid.uuid4().hex[:10]}"
        worktree = repo.parent / f"{repo.name}-{branch.split('/')[1]}"
        result = subprocess.run(["git", "-C", str(repo), "worktree", "add", "-b", branch, str(worktree)], text=True, capture_output=True, check=False)
        if result.returncode:
            raise ProviderError(result.stderr)
        generated = self.generate("luban", prompt + f"\n仅在此隔离工作区施工：{worktree}")
        return {"branch": branch, "worktree": str(worktree), **generated}
