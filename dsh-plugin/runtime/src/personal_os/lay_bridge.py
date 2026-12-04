from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from .config import load_config

PROTOCOL_VERSION = "2025-03-26"
MAX_MCP_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_PROPOSAL_BYTES = 2 * 1024 * 1024
MAX_PROPOSAL_FILES = 20_000


class LayBridgeError(RuntimeError):
    """A bounded, machine-classified Lay integration failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _detail(value: Any, limit: int = 400) -> str:
    text = " ".join(str(value or "").replace("\x00", "").splitlines()).strip()
    return text[:limit]


def lay_settings(config: dict | None = None) -> dict:
    saved = (config if config is not None else load_config()).get("lay_os", {})
    if not isinstance(saved, dict):
        saved = {}
    return {
        "enabled": saved.get("enabled") is True,
        "root": str(saved.get("root") or "").strip(),
        "vault": str(saved.get("vault") or "").strip(),
    }


def public_lay_settings() -> dict:
    return lay_settings()


def _path(raw: str, label: str) -> Path:
    value = Path(raw).expanduser()
    if not value.is_absolute():
        raise LayBridgeError("invalid_installation", f"Lay {label} 必须使用绝对路径")
    return value.resolve()


class LayBridge:
    """Small stdio MCP/CLI adapter; Canonical writes remain owned by Lay itself."""

    def __init__(self, root: str, vault: str, *, timeout: float = 30):
        if not root or not vault:
            raise LayBridgeError("not_configured", "请先在设置中配置 Lay OS 项目路径与 Vault")
        self.root = _path(root, "项目路径")
        self.vault = _path(vault, "Vault 路径")
        self.mcp = self.root / "bin" / "lay-mcp"
        self.cli = self.root / "bin" / "lay"
        self.timeout = max(1.0, min(float(timeout), 120.0))
        if not self.root.is_dir() or not self.vault.is_dir():
            raise LayBridgeError("invalid_installation", "Lay OS 项目目录或 Vault 目录不存在")
        for executable in (self.mcp, self.cli):
            if not executable.is_file() or not os.access(executable, os.X_OK):
                raise LayBridgeError("invalid_installation", f"Lay 启动器不存在或不可执行：{executable.name}")

    @classmethod
    def from_config(cls, *, timeout: float = 30) -> "LayBridge":
        settings = lay_settings()
        if not settings["enabled"]:
            raise LayBridgeError("disabled", "Lay OS 融合入口尚未启用")
        return cls(settings["root"], settings["vault"], timeout=timeout)

    def _mcp_call(self, name: str, arguments: dict, *, writes_proposal: bool = False) -> dict:
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "personal-os-lay-bridge", "version": "1"},
            }},
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        ]
        payload = "".join(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n" for item in messages)
        try:
            completed = subprocess.run(
                [str(self.mcp), "--vault", str(self.vault)], input=payload, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=self.timeout, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            code = "result_unknown" if writes_proposal else "timeout"
            raise LayBridgeError(code, "Lay MCP 响应超时；写入结果必须先对账，不能直接重试") from exc
        except OSError as exc:
            raise LayBridgeError("invalid_installation", "无法启动 Lay MCP，请检查本地安装") from exc
        if completed.returncode != 0:
            code = "result_unknown" if writes_proposal else "protocol_error"
            raise LayBridgeError(code, f"Lay MCP 异常退出（{completed.returncode}）；请检查连接或对账")
        if len(completed.stdout.encode("utf-8")) > MAX_MCP_RESPONSE_BYTES:
            raise LayBridgeError("protocol_error", "Lay MCP 响应超过本地安全上限")
        response = None
        try:
            for line in completed.stdout.splitlines():
                candidate = json.loads(line)
                if candidate.get("id") == 2:
                    response = candidate
                    break
        except (ValueError, AttributeError) as exc:
            raise LayBridgeError("protocol_error", "Lay MCP 返回了无法解析的消息") from exc
        if response is None:
            code = "result_unknown" if writes_proposal else "protocol_error"
            raise LayBridgeError(code, "Lay MCP 未返回本次工具结果；写入场景需要先对账")
        if response.get("error"):
            raise LayBridgeError("rejected", _detail(response["error"].get("message") or "Lay MCP 拒绝了请求"))
        result = response.get("result") or {}
        if result.get("isError"):
            content = result.get("content") or []
            message = next((str(item.get("text") or "") for item in content if isinstance(item, dict) and item.get("text")), "Lay 拒绝了请求")
            raise LayBridgeError("rejected", _detail(message))
        structured = result.get("structuredContent")
        if not isinstance(structured, dict):
            code = "result_unknown" if writes_proposal else "protocol_error"
            raise LayBridgeError(code, "Lay MCP 返回契约不完整")
        return structured

    def health(self) -> dict:
        return self._mcp_call("lay_health", {})

    def stage_capture(self, *, title: str, body: str, source_ref: str, revision: str) -> dict:
        result = self._mcp_call("propose_capture", {
            "title": title,
            "body": body,
            "privacy": "personal",
            "source_kind": "personal-os",
            "source_ref": source_ref,
            "provenance_author": "human",
            "context_hash": revision,
        }, writes_proposal=True)
        if not result.get("proposal_id") or not result.get("expected_hash") or result.get("committed") is not False:
            raise LayBridgeError("result_unknown", "Lay 暂存回执不完整；请先对账")
        return result

    def _cli(self, arguments: list[str], *, approving: bool = False) -> dict:
        try:
            completed = subprocess.run(
                [str(self.cli), *arguments], text=True, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, timeout=self.timeout, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            code = "result_unknown" if approving else "timeout"
            raise LayBridgeError(code, "Lay CLI 响应超时；批准结果必须先对账") from exc
        except OSError as exc:
            raise LayBridgeError("invalid_installation", "无法启动 Lay CLI，请检查本地安装") from exc
        if completed.returncode != 0:
            detail = _detail(completed.stderr or completed.stdout or "Lay CLI 拒绝了请求")
            code = "stale_hash" if "已变化" in detail or "已过期" in detail else "rejected"
            raise LayBridgeError(code, detail)
        try:
            value = json.loads(completed.stdout)
        except ValueError as exc:
            code = "result_unknown" if approving else "protocol_error"
            raise LayBridgeError(code, "Lay CLI 返回了无法解析的结果") from exc
        if not isinstance(value, dict):
            raise LayBridgeError("protocol_error", "Lay CLI 返回契约不是对象")
        return value

    def show_proposal(self, proposal_id: str) -> dict:
        if not proposal_id.startswith("prop_") or len(proposal_id) > 64:
            raise LayBridgeError("rejected", "Proposal ID 格式无效")
        return self._cli(["proposal", "--vault", str(self.vault), "--id", proposal_id, "--format", "json"])

    def approve_proposal(self, proposal_id: str, expected_hash: str) -> dict:
        if not proposal_id.startswith("prop_") or not expected_hash.startswith("sha256:"):
            raise LayBridgeError("rejected", "Proposal 批准参数格式无效")
        result = self._cli([
            "proposal", "--vault", str(self.vault), "--id", proposal_id,
            "--expected-hash", expected_hash, "--confirm", "--format", "json",
        ], approving=True)
        path = str(result.get("path") or "").strip()
        if not path or (result.get("approved") is not True and result.get("already_approved") is not True):
            raise LayBridgeError("result_unknown", "Lay 批准回执不完整；请先对账")
        return {"proposal_id": proposal_id, "path": path, "already_approved": result.get("already_approved") is True}

    def find_proposals(self, *, source_ref: str, revision: str) -> list[dict]:
        directory = self.vault / "90_系统" / "proposals"
        if not directory.exists():
            return []
        if not directory.is_dir() or directory.is_symlink():
            raise LayBridgeError("protocol_error", "Lay Proposal 目录无效")
        matches = []
        files = sorted(directory.glob("*.json"))
        if len(files) > MAX_PROPOSAL_FILES:
            raise LayBridgeError("protocol_error", "Lay Proposal 数量超过对账上限")
        for path in files:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_PROPOSAL_BYTES:
                continue
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(value, dict):
                continue
            if (value.get("source") or {}).get("ref") != source_ref:
                continue
            if (value.get("binding") or {}).get("context_hash") != revision:
                continue
            if value.get("proposal_id") and value.get("expected_hash"):
                matches.append({
                    "proposal_id": value["proposal_id"], "expected_hash": value["expected_hash"],
                    "status": value.get("status"), "canonical_path": value.get("canonical_path"),
                })
        return matches


def connection_status(*, check: bool = True) -> dict:
    settings = lay_settings()
    result = {**settings, "state": "disabled" if not settings["enabled"] else "not_configured",
              "connected": False, "ready": False}
    if not settings["enabled"] or not settings["root"] or not settings["vault"]:
        return result
    try:
        bridge = LayBridge.from_config()
        result["state"] = "configured"
        if check:
            health = bridge.health()
            result.update({
                "state": "ready" if health.get("ok") else "degraded",
                "connected": True, "ready": health.get("ok") is True,
                "health": {"ok": health.get("ok") is True, "counts": health.get("counts") or {}},
            })
        return result
    except LayBridgeError as exc:
        result.update({"state": exc.code, "error": _detail(exc)})
        return result
