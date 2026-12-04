"""Deterministic pre-dispatch checks adapted from qiaomu-goal-meta-skill (MIT)."""
from __future__ import annotations

import re

_PLACEHOLDER = re.compile(r"(?i)(?:\bTODO\b|\bTBD\b|待定|待补充|\[[^\]\n]{0,40}(?:xxx|outcome|填写|占位)[^\]\n]{0,40}\])")
_VAGUE = re.compile(r"(?i)^(?:/goal\s*)?(?:make it better|improve this|finish this|fix bugs?|do it|优化一下|做得更好|修一下|完成它|弄好|搞一下|处理一下)[。！!.\s]*$")
_ACCEPTANCE = re.compile(r"(?i)验收|验证|测试|通过|可核对|证据|日志|截图|命令|产物|完成条件|acceptance|verif|test|pass|evidence|artifact|deliverable")
_BOUNDARY = re.compile(r"(?i)边界|只(?:修改|写入)|不要改动|不得|禁止|约束|scope|boundar|constraint|do not|only write")
_PAUSE = re.compile(r"(?i)暂停|停止条件|凭证|人工决定|遇到.{0,8}(?:阻断|失败)|pause|stop when|blocked|credential")


def _issue(code: str, message: str, suggestion: str, severity: str = "error") -> dict:
    return {"code": code, "message": message, "suggestion": suggestion, "severity": severity}


def lint_goal(goal: str, context: str = "") -> dict:
    """Return suggestions without calling a model or changing task state."""
    goal = goal.strip() if isinstance(goal, str) else ""
    context = context.strip() if isinstance(context, str) else ""
    combined = "\n".join(part for part in (goal, context) if part)
    issues = []
    if not combined:
        issues.append(_issue("empty_goal", "没有可派发的工作目标。",
                             "写明要交付的具体结果，例如“生成一份可下载报告”。"))
    if _PLACEHOLDER.search(combined):
        issues.append(_issue("unresolved_placeholder", "目标仍含 TODO、待定或方括号占位符。",
                             "把每个占位符替换为真实对象、范围和预期产物。"))
    goal_without_placeholders = _PLACEHOLDER.sub("", goal).strip()
    if goal and (_VAGUE.match(goal_without_placeholders) or (len(re.sub(r"\W", "", goal_without_placeholders)) < 6 and not _ACCEPTANCE.search(context))):
        issues.append(_issue("vague_outcome", "目标只描述动作或情绪，没有可辨认的结果。",
                             "补充对象、交付物和完成后的可观察变化。"))
    if combined and not _ACCEPTANCE.search(combined):
        issues.append(_issue("missing_acceptance", "没有说明怎样证明目标已经完成。",
                             "加入验收命令、测试、截图/日志证据，或明确产物检查标准。"))
    if combined and not _BOUNDARY.search(combined):
        issues.append(_issue("missing_write_boundary", "没有显式写出修改边界。",
                             "补充允许修改的目录/对象，以及不得触碰的数据和系统。", "suggestion"))
    if combined and not _PAUSE.search(combined):
        issues.append(_issue("missing_pause_condition", "没有说明何时应暂停并交还人工。",
                             "补充凭证、付费、破坏性操作或所有权不清时的暂停条件。", "suggestion"))
    return {
        "ok": not any(item["severity"] == "error" for item in issues),
        "requires_confirmation": any(item["severity"] == "error" for item in issues),
        "issues": issues,
        "summary": "目标结构完整，可以启动。" if not issues else
                   f"发现 {sum(item['severity'] == 'error' for item in issues)} 个需确认问题和 {sum(item['severity'] == 'suggestion' for item in issues)} 条建议。",
        "source": {"repository": "https://github.com/joeseesun/qiaomu-goal-meta-skill",
                   "path": "SKILL.md", "license": "MIT", "commit": "f29e0189f2ea03392c50b4f1c7230886bd838a13"},
    }
