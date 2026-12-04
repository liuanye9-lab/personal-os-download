from __future__ import annotations

import json
import os
from urllib.parse import urlparse

from .feishu_sdk import workbench_button
from .services import DomainError


def single_http_url(text: str) -> str | None:
    value = text.strip()
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    if not value or any(char.isspace() for char in value) or parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return value


def find_source(service, source_id: str) -> dict:
    source = next((item for item in service.list_sources() if item["id"] == source_id), None)
    if not source:
        raise DomainError("飞书回复所需素材不存在")
    return source


def summary_card(source: dict, failed: bool = False, error: str = "") -> dict:
    distillation = source.get("distillation") or {}
    insights = distillation.get("insights") or []
    statements = [str(item.get("statement", "")).strip() for item in insights if item.get("statement")]
    if not statements and source.get("insight"):
        statements = [line.strip() for line in str(source["insight"]).splitlines() if line.strip()]
    title = "原文已保留 · 处理失败" if failed else ("三层总结已就绪" if distillation else "清澄已完成")
    lines = [f"**{source.get('title') or '飞书素材'}**", ""]
    lines += [f"{index}. {statement}" for index, statement in enumerate(statements[:3], 1)]
    if failed:
        lines += ["", f"失败原因：{error[:500] or '模型处理失败'}", "完整原文仍可在工作台查看。"]
    elif not statements:
        lines += ["已保存完整原文与切片，暂未生成整体洞察。"]
    elements = [{"tag": "markdown", "content": "\n".join(lines)[:5000]}]
    base = os.environ.get("POS_WORKBENCH_URL", "").strip().rstrip("/")
    if base and urlparse(base).scheme in ("http", "https"):
        elements.append({"tag": "action", "actions": [{"tag": "button", "text": {"tag": "plain_text", "content": "查看笔记与完整原文"}, "url": f"{base}/?tab=notes&item={source['id']}"}]})
    return {"schema": "2.0", "config": {"update_multi": True}, "header": {"title": {"tag": "plain_text", "content": title}}, "body": {"elements": elements}}


def audio_file_key(content: str) -> str:
    try:
        payload = json.loads(content or "{}")
        file_key = str(payload.get("file_key", "")).strip() if isinstance(payload, dict) else ""
    except json.JSONDecodeError as exc:
        raise DomainError("飞书语音消息内容无效") from exc
    if not file_key:
        raise DomainError("飞书语音消息缺少 file_key")
    return file_key


def voice_draft_reply(draft: dict) -> tuple[str, dict]:
    ready = draft["status"] in {"ready", "confirmed"}
    title = "语音候选待确认" if ready else "语音处理失败"
    kinds = {"note": "灵感笔记", "drill_candidate": "待剥离问题", "task_draft": "待办草稿"}
    lines = [title]
    if ready:
        for candidate in draft["candidates"]:
            name = " ".join(candidate["title"].splitlines())
            lines.append(f"• {kinds[candidate['kind']]} · {name}")
        lines.append("请回工作台语音草稿确认，确认后才会写入笔记或任务队列。")
    else:
        lines.append(draft.get("error") or "请回工作台语音草稿查看失败状态。")
    lines.append(f"草稿 ID · {draft['id']}")
    text = "\n".join(lines)
    elements = [{"tag": "div", "text": {"tag": "plain_text", "content": text}}]
    if button := workbench_button("查看语音草稿", {"voice": draft["id"]}):
        elements.append(button)
    card = {"schema": "2.0", "config": {"update_multi": True},
            "header": {"title": {"tag": "plain_text", "content": title}}, "body": {"elements": elements}}
    return text, card
