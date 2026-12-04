from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any

from opencc import OpenCC

from ..ingestors.models import IngestedDocument
from ..providers import ProviderRouter
from .base import DomainError


_SIMPLIFY = OpenCC("t2s")
_ANCHOR_WRAPPERS = (("【", "】"), ("[", "]"), ("（", "）"), ("(", ")"))
_TITLED_CHAPTER = re.compile(r"(Ch\.\d+(?:\.\d+)?)[ \t:：—–-]+(\S.*)")


def _normalized_with_positions(value: str) -> tuple[str, list[int]]:
    characters: list[str] = []
    positions: list[int] = []
    for index, character in enumerate(value):
        converted = unicodedata.normalize("NFKC", _SIMPLIFY.convert(character)).casefold()
        for item in converted:
            if item.isspace() or unicodedata.category(item)[0] in {"P", "Z", "C"}:
                continue
            characters.append(item)
            positions.append(index)
    return "".join(characters), positions


def _normalize_evidence(value: str) -> str:
    return _normalized_with_positions(value)[0]


def _original_quote_span(evidence: str, source_text: str) -> tuple[int, int] | None:
    haystack, positions = _normalized_with_positions(source_text)
    needle = _normalize_evidence(evidence)
    if not needle:
        return None
    start = haystack.find(needle)
    if start < 0 or not positions:
        return None
    original_start = positions[start]
    original_end = positions[start + len(needle) - 1] + 1
    while original_end < len(source_text) and unicodedata.category(source_text[original_end]).startswith("P"):
        original_end += 1
    return original_start, original_end


def _restore_original_quote(evidence: str, source_text: str) -> str:
    span = _original_quote_span(evidence, source_text)
    return source_text[slice(*span)].strip() if span else ""


def _canonical_anchor(value: object, anchors: dict[str, str], allow_chapter_title: bool) -> str:
    if not isinstance(value, str):
        return ""
    anchor, title = value.strip(), ""
    for left, right in _ANCHOR_WRAPPERS:
        if anchor.startswith(left):
            anchor, closing, title = anchor[len(left):].partition(right)
            if not closing:
                return ""
            anchor, title = anchor.strip(), title.strip()
            break
    if not title and anchor in anchors:
        return anchor
    if not allow_chapter_title:
        return ""
    if not title and (match := _TITLED_CHAPTER.fullmatch(anchor)):
        anchor, title = match.groups()
    if not (title and anchor in anchors and anchor.startswith("Ch.")):
        return ""
    title = title.lstrip(" \t:：—–-")
    first_line = anchors[anchor].partition("\n")[0]
    title_words = unicodedata.normalize("NFKC", title).casefold().split()
    source_words = unicodedata.normalize("NFKC", first_line).casefold().split()
    return anchor if title_words == source_words else ""


class DocumentDistiller:
    def __init__(self, service):
        self.service = service

    def generate(self, document: IngestedDocument, skill_id: str | None = None,
                 prefix_instruction: str = "") -> tuple[dict[str, Any], dict[str, Any]]:
        units = document.units()
        if not units:
            raise DomainError("正文中没有可用于锚定的段落或时间戳")
        dispatch = self.service._resolve_skill("qingcheng", skill_id, prefix_instruction)
        prompt = self._prompt(document, dispatch["prompt"])
        from .telemetry import Telemetry
        receipt = Telemetry(self.service.db).llm_call(operation="distillation.three_layer", prompt=prompt,
            prompt_version=f"distillation.three_layer.{dispatch['version']}", skill_id=dispatch["id"],
            skill_version=dispatch["version"], object_type="source", object_id=document.url[:200],
            invoke=lambda: ProviderRouter(self.service.db).generate(dispatch["employee_id"], prompt, timeout=240))
        receipt["prompt_sha256"] = hashlib.sha256(prompt.encode()).hexdigest()
        receipt.update({
            "skill_id": dispatch["id"], "skill_version": dispatch["version"],
            "employee_id": dispatch["employee_id"], "prefix_instruction": dispatch["prefix_instruction"],
        })
        payload = self._parse(receipt["text"], units, allow_chapter_title=document.platform == "epub")
        payload.update({
            "schema_version": 1,
            "layers": {"insights": "反常识洞察与因果机制", "skeleton": "原文锚点逻辑骨架", "original": "100% 完整原文折叠保存"},
            "lens": {"name": dispatch["name"], "display_name": dispatch["display_name"], "version": dispatch["version"]},
            "source_url": document.url,
            "platform": document.platform,
            "extractor": document.extractor,
            "warnings": document.warnings,
        })
        return payload, receipt

    @staticmethod
    def _prompt(document: IngestedDocument, lens: str) -> str:
        return f"""你是 Personal OS 清澄。请对下方真实素材执行三层无损蒸馏。
当前绑定模型只负责生成，不得宣称执行了标红、入网或决策。

【用户《提取透镜》偏好】
{lens}

【输出合同】
只输出一个 JSON 对象，不要 Markdown 代码围栏：
{{
  "insights": [
    {{"statement": "3–5 条反常识核心洞察之一", "mechanism": "因果机制", "key_data": "原文关键数据；没有则写 原文未提供", "evidence": "该锚点原文中的逐字证据", "anchor": "必须取自输入锚点"}}
  ],
  "skeleton": [
    {{"anchor": "必须取自输入锚点", "title": "该段逻辑角色", "logic": "与前后段的因果或论证关系"}}
  ]
}}
insights 必须恰好 3–5 条；evidence 必须逐字摘自对应 anchor 或其紧邻后一段，不得改写；系统会校验并回填真实原文。
skeleton 按原文顺序覆盖重要段落/时间戳，不得虚构原文没有的事实、数字或引文。
第三层完整原文由系统单独保存，不要在 JSON 中重复原文。

【素材标题】{document.title}
【带来源锚点的完整素材】
{document.anchored_text()}
"""

    @staticmethod
    def _parse(text: str, units, *, allow_chapter_title: bool = False) -> dict[str, Any]:
        match = re.search(r"\{.*\}", text.strip(), re.S)
        if not match:
            raise DomainError("三层总结模型未返回 JSON 对象")
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise DomainError(f"三层总结 JSON 无效：{exc}") from exc
        anchors = {unit.anchor: unit.text for unit in units}
        ordered_anchors = [unit.anchor for unit in units]
        if allow_chapter_title and len(anchors) != len(ordered_anchors):
            raise DomainError("EPUB 章节锚点重复，无法定位唯一章节")

        insights = payload.get("insights")
        skeleton = payload.get("skeleton")
        if not isinstance(insights, list) or not 3 <= len(insights) <= 5:
            raise DomainError("三层总结必须包含 3–5 条核心洞察")
        if not isinstance(skeleton, list) or not skeleton:
            raise DomainError("三层总结缺少带锚点的逻辑骨架")
        for insight in insights:
            if not isinstance(insight, dict) or not all(str(insight.get(key, "")).strip() for key in ("statement", "mechanism", "key_data", "evidence", "anchor")):
                raise DomainError("核心洞察缺少 statement / mechanism / key_data / evidence / anchor")
            raw_anchor = insight["anchor"]
            anchor = _canonical_anchor(raw_anchor, anchors, allow_chapter_title)
            if anchor not in anchors:
                raise DomainError(f"核心洞察引用了不存在的锚点 {raw_anchor}")
            insight["anchor"] = anchor
            anchor_index = ordered_anchors.index(anchor)
            evidence_window = anchors[anchor]
            if anchor_index + 1 < len(ordered_anchors):
                evidence_window += "\n" + anchors[ordered_anchors[anchor_index + 1]]
            original_quote = _restore_original_quote(str(insight["evidence"]), evidence_window)
            if not original_quote:
                raise DomainError(f"核心洞察证据不是 {anchor} 或紧邻后一段的逐字原文")
            insight["evidence"] = original_quote
            insight.pop("evidence_range", None)
        for item in skeleton:
            if not isinstance(item, dict) or not str(item.get("title", "")).strip() or not str(item.get("logic", "")).strip():
                raise DomainError("逻辑骨架必须包含有效 anchor、title 与 logic")
            anchor = _canonical_anchor(item.get("anchor"), anchors, allow_chapter_title)
            if anchor not in anchors:
                raise DomainError("逻辑骨架必须包含有效 anchor、title 与 logic")
            item["anchor"] = anchor
        return {"insights": insights, "skeleton": skeleton}
