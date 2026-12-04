#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "website"
REPOSITORY = "https://github.com/liuanye9-lab/personal-os-download"
_COMMIT = re.compile(r"^[0-9a-f]{40}$")


def commit_timestamp(commit: str) -> int:
    value = subprocess.check_output(
        ["git", "-C", str(ROOT), "show", "-s", "--format=%ct", commit], text=True
    ).strip()
    return int(value)


def plugin_index(commit: str, timestamp: int) -> dict:
    package = json.loads((SITE.parent / "dsh-plugin" / "package.json").read_text(encoding="utf-8"))
    return {
        "format": 1,
        "title": {"en": "Personal OS plugins", "zh": "Personal OS 插件"},
        "description": {"en": "Verified Personal OS releases", "zh": "Personal OS 固定提交发布"},
        "plugins": [{
            "name": package["name"],
            "title": {"en": "Personal OS for DSH", "zh": "Personal OS · DeepSeek 插件"},
            "description": {"en": "Local Personal OS workbench, thought capture and read-only session bridge for DSH", "zh": "把本地 Personal OS 工作台、念头暂存与只读引用接入 DeepSeek Harness"},
            "author": "Personal OS",
            "homepage": "https://liuanye9-lab.github.io/personal-os-download/",
            "repository": {"url": REPOSITORY, "directory": "dsh-plugin"},
            "versions": [{
                "version": package["version"],
                "publishTimestamp": timestamp,
                "source": {"type": "git", "url": REPOSITORY, "commit": commit, "path": "dsh-plugin"},
                "engines": {"dsh": package["engines"]["dsh"]},
            }],
        }],
    }


def build_site(output: Path, commit: str, timestamp: int) -> dict:
    if not _COMMIT.fullmatch(commit):
        raise ValueError("commit must be one full lowercase Git SHA")
    output.mkdir(parents=True, exist_ok=True)
    for name in ("index.html", "styles.css", "site.mjs", "release.mjs"):
        shutil.copy2(SITE / name, output / name)
    shutil.copytree(SITE / "assets", output / "assets", dirs_exist_ok=True)
    (output / ".nojekyll").write_text("", encoding="utf-8")
    index = plugin_index(commit, timestamp)
    target = output / "dsh" / "index.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return index


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the static download site and pinned DSH plugin index")
    parser.add_argument("--commit", required=True, help="Full commit served by the DSH plugin index")
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "website")
    args = parser.parse_args()
    commit = args.commit.lower()
    index = build_site(args.output.resolve(), commit, commit_timestamp(commit))
    version = index["plugins"][0]["versions"][0]
    print(f"Built Personal OS download site with DSH {version['version']} at {commit}")
    print(f"Index generated at {datetime.fromtimestamp(version['publishTimestamp'], timezone.utc).isoformat()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
