from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from threading import RLock
from typing import Callable

from .config import PROJECT_ROOT, home
from .feishu_credentials import feishu_configured, safe_error
from .feishu_ws import feishu_ws_set_state, feishu_ws_status


def _launch_process():
    return subprocess.Popen(
        [sys.executable, "-m", "personal_os.cli", "feishu-listen"],
        cwd=str(PROJECT_ROOT), env=os.environ.copy(),
    )


class FeishuRuntime:
    """Own exactly one Feishu listener child; never signal an external CLI process."""

    def __init__(self, process_factory: Callable[[], object] | None = None, home_factory: Callable[[], Path] = home):
        self.process_factory = process_factory or _launch_process
        self.home_factory = home_factory
        self.process = None
        self.stopping = False
        self.lock = RLock()

    def start(self) -> dict:
        with self.lock:
            current = feishu_ws_status(self.home_factory())
            if (self.process and self.process.poll() is None) or current["process_running"]:
                return self.snapshot()
            if not feishu_configured():
                feishu_ws_set_state(self.home_factory(), "not_configured", pid=0)
                return self.snapshot()
            self.stopping = False
            try:
                self.process = self.process_factory()
                feishu_ws_set_state(self.home_factory(), "connecting", pid=self.process.pid)
            except Exception as exc:
                self.process = None
                feishu_ws_set_state(self.home_factory(), "error", error=safe_error(exc), pid=0)
            return self.snapshot()

    def stop(self) -> dict:
        with self.lock:
            process, self.process = self.process, None
            if process is None:
                return self.snapshot()
            self.stopping = True
            try:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)
                feishu_ws_set_state(self.home_factory(), "stopped", pid=0)
            except Exception as exc:
                feishu_ws_set_state(self.home_factory(), "error", error=safe_error(exc), pid=0)
            finally:
                self.stopping = False
            return self.snapshot()

    def reload(self) -> dict:
        with self.lock:
            if self.process is None and feishu_ws_status(self.home_factory())["process_running"]:
                return {**self.snapshot(), "reload_state": "external_manual_restart_required"}
        self.stop()
        return self.start()

    def snapshot(self) -> dict:
        with self.lock:
            status = feishu_ws_status(self.home_factory())
            managed = self.process is not None
            running = bool(managed and self.process.poll() is None)
            if managed and not running and not self.stopping:
                code = self.process.returncode
                error = status.get("last_error") or (f"飞书长连接已退出（code={code}）" if code else "")
                feishu_ws_set_state(self.home_factory(), "error" if error else "stopped", error=error, pid=0)
                status = feishu_ws_status(self.home_factory())
                self.process = None
                managed = False
            return {**status, "managed_by_service": managed, "running": running or (not managed and status["process_running"])}
