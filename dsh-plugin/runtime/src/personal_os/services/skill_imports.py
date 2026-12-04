"""Read-only, bounded import of Prompt text from explicit user-selected sources."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx

from ..ingestors.models import IngestError
from ..ingestors.safe_http import Resolver, fetch_public_url
from .base import DomainError

MAX_PROMPT_CHARS = 30_000
MAX_MARKDOWN_BYTES = 120_000
MAX_FOLDER_FILES = 8
_REPOSITORY = "https://github.com/"


def _candidate(content: str, display_name: str, *, repository: str = "", path: str = "") -> dict:
    if not isinstance(display_name, str):
        raise DomainError("Skill 名称必须是文本")
    if not isinstance(content, str) or not content.strip():
        raise DomainError("Skill 文档不能为空")
    if "\x00" in content:
        raise DomainError("Skill 文档包含不允许的二进制字符")
    if len(content) > MAX_PROMPT_CHARS:
        raise DomainError(f"Skill 文档不能超过 {MAX_PROMPT_CHARS} 字符")
    if len(content.encode("utf-8")) > MAX_MARKDOWN_BYTES:
        raise DomainError(f"Skill 文档不能超过 {MAX_MARKDOWN_BYTES // 1000} KB")
    label = re.sub(r"[\r\n\t]+", " ", display_name).strip(" #")[:80] or "导入的 Skill"
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", label).strip("_").lower()
    if not slug:
        slug = f"imported_{hashlib.sha256(content.encode()).hexdigest()[:10]}"
    return {
        "name": slug[:80], "display_name": label, "bound_ui_action": "ingest.url",
        "bound_emp": "qingcheng", "version": "1.0.0", "prompt_body": content.strip(),
        "source_repository": repository, "source_path": path,
        "source_license": "unverified" if repository else "local",
    }


def import_markdown(content: str, name: str = "导入的 Skill") -> list[dict]:
    return [_candidate(content, name)]


def import_folder(raw_path: str) -> list[dict]:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise DomainError("请选择要读取的本地 Skill 文件夹")
    root = Path(raw_path).expanduser()
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise DomainError("仅支持用户明确选择的绝对路径普通文件夹")
    resolved_root = root.resolve()
    files = sorted((item for item in root.iterdir()
                    if item.suffix.lower() in {".md", ".markdown"}), key=lambda item: item.name.lower())
    if not files:
        raise DomainError("文件夹当前目录没有 .md 或 .markdown 文档；不会递归读取或执行脚本")
    if len(files) > MAX_FOLDER_FILES:
        raise DomainError(f"一次最多导入 {MAX_FOLDER_FILES} 个 Markdown 文档，请分批选择")
    candidates = []
    for item in files:
        if item.is_symlink() or not item.is_file() or item.resolve().parent != resolved_root:
            raise DomainError(f"拒绝读取符号链接或非普通文件：{item.name}")
        if item.stat().st_size > MAX_MARKDOWN_BYTES:
            raise DomainError(f"{item.name} 超过 {MAX_MARKDOWN_BYTES // 1000} KB 安全上限")
        try:
            text = item.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise DomainError(f"无法按 UTF-8 读取 {item.name}") from exc
        candidates.append(_candidate(text, item.stem, path=str(item)))
    return candidates


def github_raw_url(url: str) -> tuple[str, str, str]:
    if not isinstance(url, str) or not url.strip() or len(url) > 2048:
        raise DomainError("GitHub Skill URL 不能为空且不能超过 2048 字符")
    parsed = urlsplit(url.strip())
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise DomainError("仅支持无凭证、无查询参数的 HTTPS GitHub Markdown 链接")
    if (parsed.hostname or "").lower() == "github.com" and len(parts) >= 5 and parts[2] == "blob":
        owner, repo, ref = parts[0], parts[1], parts[3]
        path = unquote("/".join(parts[4:]))
        repository = f"{_REPOSITORY}{owner}/{repo}"
    elif (parsed.hostname or "").lower() == "raw.githubusercontent.com" and len(parts) >= 4:
        owner, repo, ref = parts[0], parts[1], parts[2]
        path = unquote("/".join(parts[3:]))
        repository = f"{_REPOSITORY}{owner}/{repo}"
    else:
        raise DomainError("仅支持 github.com/.../blob/... 或 raw.githubusercontent.com 的 Markdown 文件")
    if not path.lower().endswith((".md", ".markdown")) or any(part in {"", ".", ".."} for part in path.split("/")):
        raise DomainError("GitHub 导入只接受普通 Markdown 文件路径")
    raw = f"https://raw.githubusercontent.com/{quote(owner)}/{quote(repo)}/{quote(ref)}/" + "/".join(quote(part) for part in path.split("/"))
    return raw, repository, path


def import_github(url: str, *, transport: httpx.BaseTransport | None = None,
                  resolver: Resolver | None = None) -> list[dict]:
    raw, repository, path = github_raw_url(url)
    try:
        response = fetch_public_url(raw, transport=transport, resolver=resolver,
                                    max_bytes=MAX_MARKDOWN_BYTES + 1, accept="text/plain,text/markdown")
    except IngestError as exc:
        raise DomainError(str(exc)) from exc
    if "html" in response.content_type.lower() or re.match(r"\s*<!doctype\s+html", response.text, re.I):
        raise DomainError("GitHub 返回了网页而非 Markdown 原文，已停止导入")
    name = Path(path).stem
    return [_candidate(response.text, name, repository=repository, path=path)]
