from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from .products import is_standalone

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def home() -> Path:
    # Keep the API, capsule, and generated DSH MCP configuration on the same
    # dedicated HumanOS home. The legacy ~/.personal-os directory may belong
    # to another local application and must never be migrated implicitly.
    default = "~/.personal-os-standalone" if is_standalone() else "~/.personal-os-dsh"
    return Path(os.environ.get("PERSONAL_OS_HOME", default)).expanduser().resolve()


def _write_config(config: dict) -> None:
    (home() / "config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(home() / "config.json", 0o600)


def save_config(config: dict) -> None:
    """Persist local non-secret runtime settings with the existing 0600 contract."""
    ensure_home()
    _write_config(config)


def ensure_home() -> Path:
    root = home()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(root, 0o700)
    for name in ("archive", "exports", "skills", "evals", "git"):
        path = root / name
        path.mkdir(exist_ok=True)
        os.chmod(path, 0o700)
    config = root / "config.json"
    if not config.exists():
        config.write_text(json.dumps({
            "node_token": secrets.token_urlsafe(32),
            "human_token": secrets.token_urlsafe(32),
            "settings": {
                "font_size": 16, "markdown_proxy_enabled": True,
                "markdown_proxy_channels": ["https://r.jina.ai/", "https://defuddle.md/"],
            },
            "feishu_cli": os.environ.get("POS_FEISHU_CLI", ""),
            "feishu": {"app_id": "", "verification_token": "", "receive_id": "", "bitable_token": "", "bitable_url": "", "wiki_space_id": "", "wiki_url": "", "bot_url": ""},
            "lay_os": {"enabled": False, "root": "", "vault": ""},
            "providers": {
                "dsh": {"command": "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh", "profile": "headless", "home": "~/.dsh", "model": "deepseek-v4.1-flash"},
                "codex_cli": {"command": "codex", "model": "gpt-5"},
                "gemini": {"model": "gemini-2.5-pro", "api_key_env": "GEMINI_API_KEY"},
                "doubao": {"model": "doubao-seed-1-6", "api_key_env": "ARK_API_KEY", "base_url": "https://ark.cn-beijing.volces.com/api/v3"}
            }
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(config, 0o600)
    else:
        # Upgrade configs written before the human gate existed (the token itself is created lazily on first red-line use).
        current = json.loads(config.read_text(encoding="utf-8"))
        changed = False
        if "verification_token" not in current.setdefault("feishu", {}):
            current["feishu"]["verification_token"] = ""
            changed = True
        if "lay_os" not in current:
            current["lay_os"] = {"enabled": False, "root": "", "vault": ""}
            changed = True
        if changed:
            _write_config(current)
        os.chmod(config, 0o600)
    return root


def load_config() -> dict:
    ensure_home()
    return json.loads((home() / "config.json").read_text(encoding="utf-8"))
