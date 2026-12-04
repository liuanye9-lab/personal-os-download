from __future__ import annotations

import os
import shutil
from pathlib import Path

from ..config import home


def ffmpeg_executable() -> str | None:
    """Locate system FFmpeg or the bundled binary without reading user configuration."""
    system = shutil.which("ffmpeg")
    if system:
        return system
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError, OSError):
        return None


def activate_ffmpeg() -> str | None:
    """Expose the resolved binary to libraries that spawn `ffmpeg` by name."""
    executable = ffmpeg_executable()
    if not executable:
        return None
    resolved = Path(executable).resolve()
    if resolved.name == "ffmpeg":
        directory = resolved.parent
    else:
        directory = home() / "runtime" / "media-bin"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        shim = directory / "ffmpeg"
        if shim.is_symlink():
            shim.unlink()
        elif shim.exists():
            raise RuntimeError(f"拒绝覆盖非项目创建的 FFmpeg 入口：{shim}")
        shim.symlink_to(resolved)
    entries = os.environ.get("PATH", "").split(os.pathsep)
    if str(directory) not in entries:
        os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")
    return str(directory / "ffmpeg") if resolved.name != "ffmpeg" else str(resolved)
