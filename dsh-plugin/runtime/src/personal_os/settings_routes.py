from __future__ import annotations

import shlex
import shutil

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse

from .config import PROJECT_ROOT, home, load_config, save_config
from .ingestors.markdown_proxy import DEFAULT_CHANNELS, normalize_channels
from .lay_bridge import connection_status, lay_settings, public_lay_settings
from .maintenance import export_diagnostic_pack
from .operations import backup_now, doctor_report

ALLOWED_FONT_SIZES = (14, 16, 18, 20)


def mcp_connection() -> dict:
    name = "personal-os-brain"
    command = shutil.which("uv") or "uv"
    arguments = ["--directory", str(PROJECT_ROOT), "run", "pos", "mcp-serve", "--transport"]
    data_home = str(home())
    host, port = "127.0.0.1", "8766"
    return {
        "stdio": {"mcpServers": {name: {
            "command": command, "args": [*arguments, "stdio"], "env": {"PERSONAL_OS_HOME": data_home},
        }}},
        "streamable_http": {"mcpServers": {name: {"type": "http", "url": f"http://{host}:{port}/mcp"}}},
        "http_start": shlex.join(["env", f"PERSONAL_OS_HOME={data_home}", command, *arguments,
                                  "http", "--host", host, "--port", port]),
    }


def public_settings() -> dict:
    saved = load_config().get("settings", {})
    font_size = saved.get("font_size", 16)
    if font_size not in ALLOWED_FONT_SIZES:
        font_size = 16
    try:
        channels = normalize_channels(saved.get("markdown_proxy_channels", list(DEFAULT_CHANNELS)))
    except ValueError:
        channels = list(DEFAULT_CHANNELS)
    return {
        "font_size": font_size, "allowed_font_sizes": list(ALLOWED_FONT_SIZES),
        "markdown_proxy_enabled": saved.get("markdown_proxy_enabled", True) is True,
        "markdown_proxy_channels": channels,
    }


def create_settings_routes() -> APIRouter:
    router = APIRouter(prefix="/api", tags=["settings-operations"])

    @router.get("/settings")
    def get_settings():
        return public_settings()

    @router.get("/settings/mcp-connection")
    def get_mcp_connection():
        return mcp_connection()

    @router.patch("/settings")
    def patch_settings(payload: dict = Body(...)):
        allowed = {"font_size", "markdown_proxy_enabled", "markdown_proxy_channels"}
        if not payload or not set(payload) <= allowed:
            raise HTTPException(400, "包含不支持的设置字段")
        config = load_config()
        settings = dict(config.get("settings", {}))
        if "font_size" in payload:
            font_size = payload["font_size"]
            if isinstance(font_size, bool) or font_size not in ALLOWED_FONT_SIZES:
                raise HTTPException(400, "正文字号仅支持 14 / 16 / 18 / 20px")
            settings["font_size"] = font_size
        if "markdown_proxy_enabled" in payload:
            if not isinstance(payload["markdown_proxy_enabled"], bool):
                raise HTTPException(400, "Markdown 代理开关必须是布尔值")
            settings["markdown_proxy_enabled"] = payload["markdown_proxy_enabled"]
        if "markdown_proxy_channels" in payload:
            try:
                settings["markdown_proxy_channels"] = normalize_channels(payload["markdown_proxy_channels"])
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        config["settings"] = settings
        save_config(config)
        return public_settings()

    @router.get("/settings/lay")
    def get_lay_settings():
        return public_lay_settings()

    @router.patch("/settings/lay")
    def patch_lay_settings(payload: dict = Body(...)):
        if not payload or set(payload) - {"enabled", "root", "vault"}:
            raise HTTPException(400, "Lay 设置仅支持 enabled / root / vault")
        updated = lay_settings()
        if "enabled" in payload:
            if not isinstance(payload["enabled"], bool):
                raise HTTPException(400, "Lay enabled 必须是布尔值")
            updated["enabled"] = payload["enabled"]
        for field in ("root", "vault"):
            if field in payload:
                value = payload[field]
                if not isinstance(value, str) or len(value) > 1000 or "\x00" in value:
                    raise HTTPException(400, f"Lay {field} 路径无效")
                updated[field] = value.strip()
        config = load_config()
        config["lay_os"] = updated
        save_config(config)
        return updated

    @router.post("/settings/lay/test")
    def test_lay_settings():
        return connection_status(check=True)

    @router.get("/ops/doctor")
    def get_doctor():
        return doctor_report()

    @router.post("/ops/backup")
    def post_backup():
        return backup_now()

    @router.post("/ops/diagnostic-pack")
    def post_diagnostic_pack():
        receipt = export_diagnostic_pack()
        return FileResponse(receipt["path"], media_type="application/zip", filename=receipt["filename"])

    return router
