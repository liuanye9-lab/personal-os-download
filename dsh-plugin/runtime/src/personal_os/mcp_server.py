from __future__ import annotations

import os
from typing import Annotated

from fastmcp import FastMCP
from pydantic import BeforeValidator

from .services import PersonalOS
from .services.personal_brain import PersonalBrain

# Human-Only red lines (mark / create node / revoke node / record decision / review / drill-branch edit /
# register skill / promote RSI) are deliberately NOT exposed here: personal-os-mcp is the AI-facing
# surface, and an AI must never be able to perform them, with or without a flag.
mcp = FastMCP("personal-os-mcp", instructions="Personal OS 的 AI 入口仅提供只读全域检索、列表、状态和冲突证据。任何捕获、追问写入、同步、公理、决策、Skill、工作流与删除动作都不在此暴露。个人 Skill 仅返回公开元数据；项目 Know-how 仅返回脱敏投影，信任账本与客户敏感字段永不暴露。")
os_service = PersonalOS()


def _require_id(value):
    if value is None:
        raise ValueError("指定 ID 时需要传入字符串")
    return value


# Omission preserves the inventory calls. Explicit null must not turn an exact lookup into an inventory.
ExactId = Annotated[str | None, BeforeValidator(_require_id, json_schema_input_type=str)]


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def list_nodes(include_revoked: bool = False, node_id: ExactId = None) -> list[dict]:
    """只读认知公理。提供 node_id 时只返回对应公理，找不到或已删除时返回空列表。"""
    return os_service.list_nodes(include_revoked, node_id=node_id)


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def decision_ammunition(question: str) -> dict:
    """拍板前只读递出“验证打法 / 踩坑反例 / 国学提醒”三张真实本地弹药卡；绝不代替人工拍板。"""
    return os_service.decision_ammunition(question)


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def list_decisions() -> list[dict]:
    """只读：列出决策单元及其 30 天回访状态。"""
    return os_service.list_decisions()


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def list_sources(source_id: ExactId = None) -> list[dict]:
    """只读素材与切片。提供 source_id 时只返回对应素材，找不到或已删除时返回空列表。"""
    return os_service.list_sources(source_id=source_id)


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def employee_context(employee_id: str) -> dict:
    """只读：读取员工上下文、水位与预算；不包含任何人工令牌，不能执行员工写操作。"""
    return os_service.employee(employee_id)


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def status() -> dict:
    """只读：数据库权限、计数、kill_switch 状态。"""
    return os_service.status()


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def search_personal_brain(query: str, category: str | None = None, limit: int = 12) -> list[dict]:
    """FTS5 检索活跃笔记、公理、决策。分类接受 ID 或完整路径并展开子类，决策按仍活跃的分类证据匹配。"""
    return PersonalBrain(os_service).search(query, category, limit)


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def list_personal_skills(scene: str | None = None) -> list[dict]:
    """只读取启用中的当前 Skill 元数据。scene 可使用 drill.peel、ingest.url 等绑定动作。"""
    return PersonalBrain(os_service).skills(scene)


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def get_active_axioms_by_category(category_id: str | None = None) -> list[dict]:
    """列出已验证或认知增量公理，分类可传 ID 或完整路径并展开子类。"""
    return PersonalBrain(os_service).axioms(category_id)


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": True})
def check_cognitive_conflicts(statement: str) -> dict:
    """用真实模型核对判断和有效公理的冲突，只返回证据，不签发人工裁决凭证。"""
    return PersonalBrain(os_service).conflicts(statement)


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def list_transferable_knowhow() -> list[dict]:
    """只读脱敏项目经验：仅行业、成果量级区间、Know-how、分类与项目证据 ID；不返回信任账本或客户敏感字段。"""
    return os_service.list_transferable_knowhow()


def serve(transport: str | None = None, host: str = "127.0.0.1", port: int = 8766) -> None:
    """stdio by default; `POS_MCP_TRANSPORT=http` (or --transport http) exposes Streamable HTTP on /mcp."""
    transport = (transport or os.environ.get("POS_MCP_TRANSPORT", "stdio")).lower()
    if transport == "http":
        mcp.run(transport="http", host=host, port=port)
    elif transport == "stdio":
        mcp.run(transport="stdio")
    else:
        raise ValueError(f"不支持的 MCP transport: {transport}（仅 stdio / http）")


if __name__ == "__main__":
    serve()
