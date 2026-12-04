"""Runtime-owned product boundaries for the two Personal OS editions.

The browser may display this contract, but it cannot select it. Packaged launchers
choose PERSONAL_OS_EDITION before any API, workflow, or background worker starts.
"""
from __future__ import annotations

import os

PLUGIN = "plugin"
STANDALONE = "standalone"
DIRECT_PROVIDERS = ("codex_cli", "gemini", "doubao")


def product_edition() -> str:
    edition = os.environ.get("PERSONAL_OS_EDITION", PLUGIN).strip().lower()
    if edition not in {PLUGIN, STANDALONE}:
        raise RuntimeError("PERSONAL_OS_EDITION 只支持 plugin 或 standalone")
    return edition


def is_standalone() -> bool:
    return product_edition() == STANDALONE


def product_contract() -> dict:
    standalone = is_standalone()
    return {
        "edition": STANDALONE if standalone else PLUGIN,
        "name": "Personal OS 独立应用版" if standalone else "Personal OS 插件版",
        "model_policy": "direct_only" if standalone else "dsh_only",
        "allowed_providers": list(DIRECT_PROVIDERS) if standalone else ["dsh"],
        "window_mode": "standalone_window" if standalone else "dsh_plugin",
        "native_dynamic_capsule": standalone,
        "model_fallback": False if standalone else True,
    }
