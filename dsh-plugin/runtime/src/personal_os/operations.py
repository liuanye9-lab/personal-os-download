from __future__ import annotations

import importlib.util
import os
import shutil
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .config import PROJECT_ROOT, home, load_config


def _mode(path: Path) -> str:
    return oct(path.stat().st_mode & 0o777) if path.exists() else "missing"


def _asr_status() -> dict:
    from .ingestors.media import ffmpeg_executable
    engines = [name for name in ("funasr", "mlx_whisper", "faster_whisper") if importlib.util.find_spec(name)]
    ffmpeg = ffmpeg_executable()
    return {"ffmpeg": bool(ffmpeg), "engines": engines, "ready": bool(engines and ffmpeg)}


def _command_ready(command: str) -> bool:
    return bool(shutil.which(command) or Path(command).expanduser().is_file())


def _provider_command(provider: str, settings: dict) -> str:
    if settings.get("command"):
        return str(settings["command"])
    if provider == "dsh":
        return "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
    return {"codex_cli": "codex", "gemini": "httpx", "doubao": "httpx"}.get(provider, "")


def doctor_report(db=None) -> dict:
    if db is None:
        from .db import Database
        db = Database()
    from .feishu_credentials import feishu_credentials
    from .lay_bridge import connection_status
    from .providers import ProviderRouter

    integrity = db.one("PRAGMA quick_check")
    database = db.check_permissions()
    database["quick_check"] = integrity["quick_check"]
    config_path = home() / "config.json"
    binding = ProviderRouter(db).binding("qingcheng")
    provider_settings = load_config().get("providers", {}).get(binding["provider"], {})
    provider_command = _provider_command(binding["provider"], provider_settings)
    command_ready = _command_ready(provider_command) if provider_command else binding["provider"] in {"gemini", "doubao"}
    credentials = feishu_credentials()
    lay = connection_status(check=True)
    checks = {
        "database": {**database, "ready": database["valid"] and integrity["quick_check"] == "ok"},
        "config_permissions": {"mode": _mode(config_path), "ready": _mode(config_path) == "0o600"},
        "web_build": {"ready": (PROJECT_ROOT / "web" / "dist" / "index.html").is_file()},
        "ai_route": {"provider": binding["provider"], "model": binding["model"], "command_ready": command_ready},
        "feishu": {"state": "configured" if credentials["app_id"] and credentials["app_secret"] else "not_configured"},
        "local_asr": _asr_status(),
        "lay_os": {"state": lay["state"], "connected": lay["connected"], "ready": lay["ready"]},
    }
    core_ready = checks["database"]["ready"] and checks["config_permissions"]["ready"] and checks["web_build"]["ready"] and command_ready
    return {"state": "ok" if core_ready else "degraded", "checks": checks}


def backup_now(db=None) -> dict:
    if db is None:
        from .db import Database
        db = Database()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = home() / "backups" / stamp
    target.mkdir(parents=True, exist_ok=False, mode=0o700)
    os.chmod(target, 0o700)
    database_path = target / "core.db"
    source = db.connect()
    destination = sqlite3.connect(database_path)
    try:
        source.backup(destination)
        result = destination.execute("PRAGMA quick_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"备份数据库校验失败：{result}")
    finally:
        destination.close()
        source.close()
    os.chmod(database_path, 0o600)

    markdown_path = target / "markdown-assets.zip"
    files = [path for path in home().rglob("*.md") if "backups" not in path.parts and ".git" not in path.parts]
    with zipfile.ZipFile(markdown_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(files):
            archive.write(path, path.relative_to(home()))
    os.chmod(markdown_path, 0o600)
    return {
        "state": "ok", "directory": str(target), "database": str(database_path),
        "markdown_archive": str(markdown_path), "markdown_files": len(files),
        "bytes": database_path.stat().st_size + markdown_path.stat().st_size,
        "quick_check": "ok",
    }
