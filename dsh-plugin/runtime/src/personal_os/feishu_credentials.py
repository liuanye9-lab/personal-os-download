from __future__ import annotations

import os

from .config import load_config


def feishu_credentials() -> dict[str, str]:
    saved = load_config().get("feishu", {})
    return {
        key: os.environ.get(environment, "") or str(saved.get(key, ""))
        for key, environment in (
            ("app_id", "FEISHU_APP_ID"),
            ("app_secret", "FEISHU_APP_SECRET"),
            ("verification_token", "FEISHU_VERIFICATION_TOKEN"),
        )
    }


def feishu_configured() -> bool:
    credentials = feishu_credentials()
    return bool(credentials["app_id"] and credentials["app_secret"])


def safe_error(error: BaseException | str) -> str:
    text = str(error)
    secrets = list(feishu_credentials().values())
    for key in ("FEISHU_APP_ID", "FEISHU_APP_SECRET", "FEISHU_VERIFICATION_TOKEN"):
        secrets.append(os.environ.get(key, ""))
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text[:800]
