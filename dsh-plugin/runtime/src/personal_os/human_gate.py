from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
import uuid
from datetime import datetime, timezone
from typing import Any

from .config import home, load_config
from .db import Database
from .observability import log_event


class HumanGateError(PermissionError):
    """A Human-Only action was attempted without the local human token (HTTP 403)."""


class KillSwitchEngaged(RuntimeError):
    """An operation was suspended by the global emergency stop."""


def _write_config(config: dict) -> None:
    path = home() / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(path, 0o600)


def human_token() -> str:
    """Return (lazily creating) the local human token. It lives only in config.json (0600) and is never served over HTTP."""
    config = load_config()
    token = config.get("human_token")
    if not token:
        token = secrets.token_urlsafe(32)
        config["human_token"] = token
        _write_config(config)
    return token


def verify_human_token(token: str | None) -> bool:
    if not token:
        return False
    return hmac.compare_digest(str(token), human_token())


def require_human(token: str | None, action: str) -> dict[str, Any]:
    """Gate for the Human-Only red lines. Returns an audit record or raises HumanGateError."""
    if not verify_human_token(token):
        log_event("human_gate_denied", action=action)
        raise HumanGateError(f"人工红线：{action} 必须由你亲自操作（缺少或错误的人工令牌），AI 不得代办")
    return {"actor": "human_token", "at": datetime.now(timezone.utc).isoformat()}


def resolve_cli_human(yes: bool) -> str:
    """CLI `--yes` is honoured only from an interactive terminal, or with POS_HUMAN_TOKEN set explicitly.

    An AI employee shelling out to `pos node create --yes` has no TTY and therefore cannot mint a human action.
    """
    if not yes:
        return ""
    explicit = os.environ.get("POS_HUMAN_TOKEN", "")
    if explicit:
        return explicit
    try:
        if sys.stdin.isatty():
            return human_token()
    except Exception as exc:
        # A broken terminal must never mint authority implicitly. Keep the
        # failure visible in the local audit log and fail closed.
        log_event("human_gate_tty_probe_failed", action="cli_human_token", error_type=type(exc).__name__)
    return ""


def audit(conn, action: str, entity_type: str, entity_id: str, actor: dict[str, Any], meta: dict | None = None) -> None:
    conn.execute(
        "INSERT INTO human_actions(id,action,entity_type,entity_id,actor,acted_at,meta_json) VALUES (?,?,?,?,?,?,?)",
        (str(uuid.uuid4()), action, entity_type, entity_id, actor["actor"], actor["at"], json.dumps(meta or {}, ensure_ascii=False)),
    )
    log_event("human_action", action=action, entity_type=entity_type, entity_id=entity_id, actor=actor["actor"], meta=meta or {})


# ---------- kill switch (global emergency stop: providers, task leases, RSI, sentinel all suspend) ----------

def kill_switch_state(db: Database) -> dict[str, Any]:
    row = db.one("SELECT engaged, reason, engaged_at, engaged_by FROM kill_switch WHERE id=1")
    return dict(row) if row else {"engaged": 0, "reason": None, "engaged_at": None, "engaged_by": None}


def assert_not_engaged(db: Database, action: str) -> None:
    state = kill_switch_state(db)
    if state.get("engaged"):
        raise KillSwitchEngaged(f"kill_switch 已启用（{state.get('reason') or '人工急停'}），{action} 已挂起")


def set_kill_switch(db: Database, engaged: bool, token: str | None, reason: str = "") -> dict[str, Any]:
    actor = require_human(token, "kill_switch 全局急停" if engaged else "解除 kill_switch")
    now = datetime.now(timezone.utc).isoformat()
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO kill_switch(id,engaged,reason,engaged_at,engaged_by) VALUES (1,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET engaged=excluded.engaged,reason=excluded.reason,engaged_at=excluded.engaged_at,engaged_by=excluded.engaged_by""",
            (int(engaged), reason.strip() if engaged else None, now, actor["actor"]),
        )
        audit(conn, "kill_switch_on" if engaged else "kill_switch_off", "system", "kill_switch", actor, {"reason": reason})
    return kill_switch_state(db)
