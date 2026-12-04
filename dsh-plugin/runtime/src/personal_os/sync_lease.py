from __future__ import annotations

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .config import home


@contextmanager
def feishu_sync_lease() -> Iterator[bool]:
    """Non-blocking cross-process lease for all remote Feishu Outbox writes."""
    with file_lease(home() / "feishu-sync.lock") as acquired:
        yield acquired


@contextmanager
def file_lease(path: Path) -> Iterator[bool]:
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    acquired = False
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except BlockingIOError:
            acquired = False
        yield acquired
    finally:
        if acquired:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
