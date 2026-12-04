"""Non-sensitive discovery and persistence for DSH subscription model routes.

The subscriptions plugin owns authentication. This module never opens auth.json and
only reads public model catalogs, route aliases, profile model entries and usage totals.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yaml

from .config import load_config, save_config
from .dsh_setup import EMPLOYEES, subscription_entrypoint
from .products import DIRECT_PROVIDERS, is_standalone, product_contract
from .services import DomainError

_ALIAS = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_USAGE_KEYS = ("requests", "input_tokens", "output_tokens", "total_tokens", "cost_usd")


def _dsh_home(value: str | Path | None = None) -> Path:
    if value is not None:
        return Path(value).expanduser().resolve()
    settings = load_config().get("providers", {}).get("dsh", {})
    return Path(settings.get("home") or "~/.dsh").expanduser().resolve()


def _usage_totals(root: Path) -> dict[str, Any]:
    totals: dict[str, Any] = {key: 0 for key in _USAGE_KEYS}
    files = 0

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in _USAGE_KEYS and isinstance(item, (int, float)) and not isinstance(item, bool):
                    totals[key] += item
                elif key not in {"auth", "token", "secret", "api_key"}:
                    visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    if root.is_dir():
        for path in sorted(root.rglob("*.json")):
            if path.name == "auth.json" or not path.is_file():
                continue
            try:
                visit(json.loads(path.read_text(encoding="utf-8")))
                files += 1
            except (OSError, ValueError):
                continue
    return {**totals, "files": files}


def _default_route(home: Path, profile: str) -> dict[str, str] | None:
    path = home / "profiles" / profile / "cordis.patch.yml"
    if not path.exists():
        return None
    try:
        entries = yaml.safe_load(path.read_text(encoding="utf-8")) or []
        for entry in entries:
            if isinstance(entry, dict) and entry.get("id") == "agent-default-model":
                config = entry.get("config") or {}
                provider, model = str(config.get("provider", "")), str(config.get("model", ""))
                if provider and model:
                    return {"dsh_provider": provider, "dsh_model": model}
    except (OSError, ValueError, yaml.YAMLError):
        return None
    return None


def _independent_account_routes(catalog: Path, base_routes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Expose opted-in single-account model IDs and display aliases, never credentials."""
    path = catalog.parent / "provider-settings.json"
    if not path.is_file():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        providers = data.get("providers", {}) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return [], []
    routes, aliases = [], []
    for provider, preferences in providers.items():
        if not isinstance(preferences, dict) or not isinstance(preferences.get("accounts"), dict):
            continue
        for account_key, account in preferences["accounts"].items():
            if not isinstance(account, dict) or account.get("independentEntry") is not True:
                continue
            alias = str(account.get("alias") or "独立账号")[:80]
            aliases.append(alias)
            for base in base_routes:
                if base["dsh_provider"] != provider:
                    continue
                model_id = f"~account:{quote(str(account_key), safe='')}:{quote(base['dsh_model'], safe='')}"
                routes.append({**base, "dsh_model": model_id, "name": f"{alias} · {base['name']}", "account_alias": alias})
    return routes, aliases


def discover_subscriptions(dsh_home: str | Path | None = None) -> dict[str, Any]:
    settings = load_config().get("providers", {}).get("dsh", {})
    home = _dsh_home(dsh_home)
    catalog = home / "plugins" / "subscriptions" / "models.json"
    result: dict[str, Any] = {
        "plugin": "dsh-plugin-subscriptions",
        "state": "not_configured",
        "routes": [],
        "aliases": [],
        "account_aliases": [],
        "adapter_available": subscription_entrypoint(home, settings.get("profile", "headless")) != "dsh-plugin-subscriptions",
        "usage": _usage_totals(catalog.parent / "usage"),
        "default_route": _default_route(home, settings.get("profile", "headless")),
        "catalog_present": catalog.is_file(),
    }
    if not catalog.is_file():
        return result
    try:
        data = json.loads(catalog.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        result.update(state="error", error=f"订阅模型目录无法解析：{type(exc).__name__}")
        return result
    if not isinstance(data, dict):
        result.update(state="error", error="订阅模型目录必须是对象")
        return result
    routes = []
    for alias, raw in data.items():
        if not _alias_safe(alias) or not isinstance(raw, dict) or raw.get("enabled") is False:
            continue
        result["aliases"].append(alias)
        models = raw.get("models", [])
        if isinstance(models, dict):
            models = [{"id": key, **(value if isinstance(value, dict) else {})} for key, value in models.items()]
        if not isinstance(models, list):
            continue
        for model in models:
            if not isinstance(model, dict) or model.get("enabled") is False:
                continue
            model_id = str(model.get("id") or model.get("model") or "").strip()
            if not model_id or any(ord(char) < 32 for char in model_id):
                continue
            routes.append({
                "dsh_provider": alias,
                "dsh_model": model_id[:200],
                "name": str(model.get("name") or model_id)[:200],
                "upstream_provider": str(raw.get("provider") or "")[:80] or None,
            })
    account_routes, account_aliases = _independent_account_routes(catalog, routes)
    result["routes"] = routes + account_routes
    result["account_aliases"] = account_aliases
    result["state"] = "ok" if result["routes"] else "empty"
    return result


def _alias_safe(value: Any) -> bool:
    return isinstance(value, str) and bool(_ALIAS.fullmatch(value))


def configured_dsh_route(dsh_provider: str, dsh_model: str) -> bool:
    """Accept an enabled subscription model or the installed headless profile default."""
    if not _alias_safe(dsh_provider) or not dsh_model or len(dsh_model) > 200:
        return False
    catalog = discover_subscriptions()
    routes = [*catalog["routes"], catalog["default_route"] or {}]
    return any((route.get("dsh_provider"), route.get("dsh_model")) == (dsh_provider, dsh_model) for route in routes)


def _model_id(value: Any) -> str:
    model = str(value or "").strip()
    if not model or len(model) > 200 or any(ord(char) < 32 for char in model):
        return ""
    return model


def discover_direct_models() -> dict[str, Any]:
    """List only direct Provider/Model IDs; credentials stay in their existing owners."""
    providers = load_config().get("providers", {})
    routes: list[dict[str, Any]] = []
    aliases: list[str] = []
    for provider in DIRECT_PROVIDERS:
        settings = providers.get(provider, {})
        configured = settings.get("models")
        if configured is None:
            configured = [{"id": settings.get("model", ""), "name": settings.get("model", "")}]
        if not isinstance(configured, list):
            continue
        provider_routes = []
        for item in configured:
            if isinstance(item, str):
                item = {"id": item}
            if not isinstance(item, dict) or item.get("enabled") is False:
                continue
            model = _model_id(item.get("id") or item.get("model"))
            if not model:
                continue
            provider_routes.append({
                "provider": provider,
                "model": model,
                "name": str(item.get("name") or model)[:200],
                "upstream_provider": provider,
            })
        if provider_routes:
            aliases.append(provider)
            routes.extend(provider_routes)
    return {
        "plugin": "personal-os-direct-providers",
        "state": "ok" if routes else "not_configured",
        "routes": routes,
        "aliases": aliases,
        "account_aliases": [],
        "adapter_available": True,
        "usage": {**{key: 0 for key in _USAGE_KEYS}, "files": 0},
        "default_route": None,
        "catalog_present": bool(routes),
    }


def configured_direct_route(provider: str, model: str) -> bool:
    if provider not in DIRECT_PROVIDERS or not _model_id(model):
        return False
    return any((route["provider"], route["model"]) == (provider, model)
               for route in discover_direct_models()["routes"])


def discover_model_catalog() -> dict[str, Any]:
    if is_standalone():
        catalog = discover_direct_models()
    else:
        catalog = discover_subscriptions()
        catalog["routes"] = [{
            **route, "provider": "dsh", "model": route["dsh_model"],
        } for route in catalog["routes"]]
    return {**catalog, **product_contract()}


def employee_bindings(db) -> list[dict[str, Any]]:
    from .providers import ProviderRouter

    router = ProviderRouter(db)
    configured = load_config().get("standalone_routes", {}) if is_standalone() else {}
    bindings = []
    for employee_id, (name, _role) in EMPLOYEES.items():
        if is_standalone() and employee_id not in configured:
            bindings.append({
                "employee": employee_id, "name": name, "provider": None, "model": None,
                "dsh_provider": None, "dsh_model": None, "configured": False,
            })
            continue
        binding = router.binding(employee_id)
        bindings.append({
            "employee": employee_id,
            "name": name,
            "provider": binding["provider"],
            "model": binding["model"],
            "dsh_provider": binding.get("dsh_provider"),
            "dsh_model": binding.get("dsh_model"),
            "configured": True,
        })
    return bindings


def set_employee_route(employee: str, dsh_provider: str, dsh_model: str) -> dict[str, Any]:
    if is_standalone():
        raise DomainError("Personal OS 独立应用版禁止使用 DSH 订阅路由，请绑定非 DSH Provider 与模型")
    if employee not in EMPLOYEES:
        raise DomainError("数字员工不存在")
    if not _alias_safe(dsh_provider) or not dsh_model.strip() or len(dsh_model) > 200:
        raise DomainError("DSH 订阅账号或模型格式无效")
    if any(ord(char) < 32 for char in dsh_model):
        raise DomainError("模型名称不能包含控制字符")
    matches = [route for route in discover_subscriptions()["routes"]
               if route["dsh_provider"] == dsh_provider and route["dsh_model"] == dsh_model]
    if not matches:
        raise DomainError("该订阅账号与模型未在 DSH 插件目录中启用")
    config = load_config()
    binding = {"provider": "dsh", "model": dsh_model, "dsh_provider": dsh_provider, "dsh_model": dsh_model}
    config.setdefault("ai_routes", {})[employee] = binding
    save_config(config)
    return {"employee": employee, **binding}


def set_direct_employee_route(employee: str, provider: str, model: str) -> dict[str, Any]:
    if not is_standalone():
        raise DomainError("Personal OS 插件版仅支持 DSH 订阅账号与模型")
    if employee not in EMPLOYEES:
        raise DomainError("数字员工不存在")
    if provider == "dsh":
        raise DomainError("Personal OS 独立应用版禁止使用 DSH，请选择非 DSH Provider")
    model = _model_id(model)
    if provider not in DIRECT_PROVIDERS or not model:
        raise DomainError("非 DSH Provider 或模型格式无效")
    if not configured_direct_route(provider, model):
        raise DomainError("该 Provider 与模型未在当前独立应用版模型目录中启用")
    config = load_config()
    binding = {"provider": provider, "model": model}
    config.setdefault("standalone_routes", {})[employee] = binding
    save_config(config)
    return {"employee": employee, **binding}


def set_employee_model_route(employee: str, *, provider: str = "", model: str = "",
                             dsh_provider: str = "", dsh_model: str = "") -> dict[str, Any]:
    if is_standalone():
        if dsh_provider or dsh_model or provider == "dsh":
            raise DomainError("Personal OS 独立应用版禁止使用 DSH 订阅路由，请绑定非 DSH Provider 与模型")
        return set_direct_employee_route(employee, provider, model)
    if (provider and provider != "dsh") or (model and not (dsh_provider and dsh_model)):
        raise DomainError("Personal OS 插件版仅支持 DSH 订阅账号与模型")
    return set_employee_route(employee, dsh_provider, dsh_model)
