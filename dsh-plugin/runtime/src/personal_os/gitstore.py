from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from .config import home

# Never versioned: live database (and its WAL/SHM), secrets, lock files, promptfoo raw outputs.
IGNORE_LINES = (
    "config.json",
    "core.db",
    "core.db-*",
    "*.db",
    "*.db-*",
    ".personal-os-sentinel.lock",
    ".dsh/",
    ".document-originals/",
    "archive/*/promptfoo.json",
)
UNTRACK_ON_INIT = ("core.db", "core.db-wal", "core.db-shm", "config.json")


class GitStore:
    """Human-readable Markdown mirror with local, identity-scoped Git snapshots.

    The SQLite database and every secret stay out of the index. Earlier builds committed core.db;
    `_init` untracks it (history itself is never rewritten here — see `pos git-audit`).
    """

    def __init__(self):
        self.root = home()
        self._ready = False

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True)

    def _init(self) -> None:
        if self._ready:
            return
        ignore = self.root / ".gitignore"
        existing = [line for line in ignore.read_text(encoding="utf-8").splitlines() if line.strip()] if ignore.exists() else []
        merged = existing + [line for line in IGNORE_LINES if line not in existing]
        ignore.write_text("\n".join(merged) + "\n", encoding="utf-8")
        self._git("init", "-q")
        for name in UNTRACK_ON_INIT:
            self._git("rm", "-q", "--cached", "--", name)  # no-op when never tracked
        self._ready = True

    def audit(self) -> dict[str, Any]:
        """Report whether any secret is currently tracked or present in history (read-only)."""
        self._init()
        tracked = [p for p in self._git("ls-files").stdout.split() if p.endswith((".db", ".db-wal", ".db-shm")) or p == "config.json"]
        history_hits = self._git("log", "--all", "--oneline", "--", "core.db", "config.json").stdout.strip().splitlines()
        return {"root": str(self.root), "tracked_secrets": tracked, "history_commits_touching_secrets": history_hits, "clean": not tracked and not history_hits}

    def write(self, collection: str, entity_id: str, frontmatter: dict[str, Any], body: str) -> Path:
        self._init()
        folder = self.root / collection
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{entity_id}.md"
        metadata = json.dumps(frontmatter, ensure_ascii=False, indent=2, default=str)
        path.write_text(f"---\n{metadata}\n---\n\n{body.strip()}\n", encoding="utf-8")
        return path

    def remove(self, collection: str, entity_id: str) -> None:
        """Remove one Markdown mirror without touching its archived copy."""
        self._init()
        (self.root / collection / f"{entity_id}.md").unlink(missing_ok=True)

    def snapshot(self, message: str) -> str:
        self._init()
        self._git("add", "-A")
        diff = self._git("diff", "--cached", "--quiet")
        if diff.returncode == 0:
            return "unchanged"
        result = subprocess.run(
            ["git", "-C", str(self.root), "-c", "user.name=Personal OS", "-c", "user.email=pos@localhost", "commit", "-q", "-m", message],
            capture_output=True, text=True,
        )
        if result.returncode:
            raise RuntimeError(result.stderr)
        return subprocess.check_output(["git", "-C", str(self.root), "rev-parse", "--short", "HEAD"], text=True).strip()
