from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import zipfile
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import home
from .observability import log_event, log_path
from .operations import backup_now, doctor_report
from .sync_lease import file_lease

_BACKUP_DIRECTORY = re.compile(r"^\d{8}T\d{12}Z$")
_OMITTED_PARTS = ("secret", "token", "password", "authorization", "cookie", "content", "raw", "input", "question", "conclusion", "title", "path", "url", "auth")
_ERROR_FIELDS = ("ts", "event", "error_type", "state", "code", "provider", "model", "attempt", "duration_ms")


def _backup_directories() -> list[Path]:
    root = home() / "backups"
    return sorted((path for path in root.iterdir() if path.is_dir() and _BACKUP_DIRECTORY.fullmatch(path.name)), key=lambda path: path.name) if root.is_dir() else []


def prune_backups(keep: int = 14) -> list[str]:
    if keep < 1:
        raise ValueError("至少保留一份备份")
    removed = []
    for path in _backup_directories()[:-keep]:
        shutil.rmtree(path)
        removed.append(path.name)
    return removed


def _write_private_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def run_daily_backup(db=None) -> dict:
    """Run at most one checked backup per local day, across all API processes."""
    day = datetime.now().astimezone().date().isoformat()
    marker = home() / "backups" / "automatic.json"
    try:
        saved = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else {}
    except (OSError, json.JSONDecodeError):
        saved = {}
    if saved.get("day") == day and (Path(saved.get("directory", "")) / "core.db").is_file():
        return {"state": "skipped", "reason": "already_completed", "day": day, "quick_check": "ok"}
    with file_lease(home() / "backup-schedule.lock") as acquired:
        if not acquired:
            return {"state": "deferred", "reason": "another_process", "day": day}
        receipt = backup_now(db)
        removed = prune_backups(14)
        _write_private_json(marker, {"day": day, "directory": receipt["directory"], "quick_check": receipt["quick_check"]})
        log_event("scheduled_backup_completed", quick_check=receipt["quick_check"], pruned=len(removed))
        return {**receipt, "automatic": True, "retained": len(_backup_directories()), "pruned": len(removed)}


async def _backup_loop(db) -> None:
    while True:
        try:
            await asyncio.to_thread(run_daily_backup, db)
        except Exception as error:
            log_event("scheduled_backup_failed", error_type=type(error).__name__)
        await asyncio.sleep(3600)


def run_daily_dream(db=None) -> dict:
    """Consolidate memory off-peak, at most once per local day and never under kill switch."""
    if db is None:
        from .db import Database
        db = Database()
    from .human_gate import kill_switch_state
    if kill_switch_state(db)["engaged"]:
        return {"state": "suspended", "reason": "kill_switch"}
    now = datetime.now().astimezone()
    if now.hour not in {2, 3, 4, 5}:
        return {"state": "skipped", "reason": "off_peak"}
    last = db.one("SELECT started_at FROM memory_dream_runs WHERE automatic=1 AND status='completed' ORDER BY started_at DESC LIMIT 1")
    if last and datetime.fromisoformat(last["started_at"]).astimezone().date() == now.date():
        return {"state": "skipped", "reason": "already_completed"}
    with file_lease(home() / "memory-dream.lock") as acquired:
        if not acquired:
            return {"state": "deferred", "reason": "another_process"}
        from .services.memory_engine import MemoryEngine
        receipt = MemoryEngine(db).dream(automatic=True)
        log_event("scheduled_memory_dream", state=receipt["state"], deduped=receipt.get("deduped", 0),
                  decayed=receipt.get("decayed", 0), tombstoned=receipt.get("tombstoned", 0))
        return receipt


async def _dream_loop(db) -> None:
    while True:
        try:
            await asyncio.to_thread(run_daily_dream, db)
        except Exception as error:
            log_event("scheduled_memory_dream_failed", error_type=type(error).__name__)
        try:
            await asyncio.to_thread(run_weekly_gepa, db)
        except Exception as error:
            log_event("weekly_gepa_failed", error_type=type(error).__name__)
        await asyncio.sleep(3600)


@asynccontextmanager
async def maintenance_lifespan(db):
    workers = [asyncio.create_task(_backup_loop(db)), asyncio.create_task(_dream_loop(db))]
    try:
        yield
    finally:
        for worker in workers:
            worker.cancel()
        for worker in workers:
            with suppress(asyncio.CancelledError):
                await worker


def weekly_gepa_due(now: datetime | None = None) -> bool:
    current = now or datetime.now().astimezone()
    return current.weekday() == 6 and 3 <= current.hour < 4


def run_weekly_gepa(db, now: datetime | None = None) -> dict:
    """Sunday low-peak reflection only; promotion always remains a separate human act."""
    current = now or datetime.now().astimezone()
    if not weekly_gepa_due(current):
        return {"state": "off_schedule"}
    from .providers import ProviderError
    from .services.base import DomainError
    from .services.gepa_evolver import GepaEvolver

    week = current.isocalendar()
    schedule_key = f"{week.year}-W{week.week:02d}"
    skills = db.fetch("""SELECT s.id FROM skills_registry s
        WHERE s.is_current=1 AND s.enabled=1 AND s.deleted_at IS NULL
          AND (SELECT COUNT(*) FROM skill_contracts c WHERE c.skill_id=s.skill_key) BETWEEN 5 AND 10
        ORDER BY s.id""")
    results = []
    for skill in skills:
        try:
            result = GepaEvolver(db).run(skill["id"], candidate_count=2, schedule_key=schedule_key)
            results.append({"skill_id": skill["id"], "status": result["status"]})
        except (DomainError, ProviderError) as exc:
            log_event("weekly_gepa_skill_failed", skill_id=skill["id"], error=type(exc).__name__)
            results.append({"skill_id": skill["id"], "status": "failed", "error": type(exc).__name__})
    return {"state": "completed", "schedule_key": schedule_key, "results": results}


def _redacted(value: Any, key: str = "") -> Any:
    if any(part in key.lower() for part in _OMITTED_PARTS):
        return "[omitted]"
    if isinstance(value, dict):
        return {str(name): _redacted(item, str(name)) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redacted(item, key) for item in value]
    return value if value is None or isinstance(value, (str, int, float, bool)) else str(value)


def recent_error_events(limit: int = 100) -> list[dict]:
    path = log_path()
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-5000:]:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        event = str(record.get("event", ""))
        if not any(marker in event for marker in ("error", "failed", "exception", "degraded")):
            continue
        events.append({key: _redacted(record[key], key) for key in _ERROR_FIELDS if key in record})
    return events[-limit:]


def export_diagnostic_pack(db=None) -> dict:
    if db is None:
        from .db import Database
        db = Database()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    filename = f"personal-os-diagnostic-{stamp}.zip"
    directory = home() / "diagnostics"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    target = directory / filename
    migrations = db.fetch("SELECT version,applied_at FROM schema_migrations ORDER BY version")
    errors = recent_error_events(100)
    documents = {
        "manifest.json": {"format_version": 1, "generated_at": datetime.now(timezone.utc).isoformat(),
                          "includes": ["doctor", "migrations", "recent_error_metadata"],
                          "redaction": "metadata allowlist; no credentials, configuration, note text, URLs or error messages"},
        "doctor.json": _redacted(doctor_report(db)),
        "migrations.json": migrations,
        "recent-errors.json": errors,
    }
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in documents.items():
            archive.writestr(name, json.dumps(payload, ensure_ascii=False, indent=2))
    os.chmod(target, 0o600)
    return {"path": str(target), "filename": filename, "bytes": target.stat().st_size,
            "error_events": len(errors), "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}
