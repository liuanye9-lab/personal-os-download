"""Generate and mount Personal OS declarations for the official DSH subsystems.

No scheduler, subagent runner or trace store is reimplemented here. The generated Cordis
entries use @deepseek-ai/dsh-agent-preset and the desktop plugin consumes ctx.schedule.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import yaml

from .config import PROJECT_ROOT, home
from .services import DomainError

EMPLOYEES = {
    "xiaoye": ("小叶", "主控与例外干预"),
    "qingcheng": ("清澄", "素材降噪与切片"),
    "mingli": ("明理", "苏格拉底追问与反例"),
    "luban": ("鲁班", "隔离工程执行"),
    "tiemian": ("铁面", "异构只读监理"),
}
RED_LINE = (
    "\n\n人工红线不可委托：不得替你标红、确认公理终稿、拍板或复盘定性，"
    "不得编辑人工思维树、操作 Kill Switch 或自行将 RSI 候选转正。"
    "personal-os-mcp 只提供只读查询和冲突证据；遇到红线必须交还本人。"
)
SCHEDULE_FILE = "scheduled-tasks.json"
PLUGIN_NAME = "personal-os-dsh"


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(text)
    os.chmod(temporary, mode)
    os.replace(temporary, path)


@contextmanager
def dsh_model_overlay(provider: str | None, model: str | None, subscription_plugin: str | None = None):
    """Yield a disposable headless patch; never mutate the user's DSH profile."""
    if not provider and not model:
        yield None
        return
    entries: list[dict[str, Any]] = []
    if subscription_plugin:
        entries.append({"insert": [{"id": "llm-subscriptions", "name": subscription_plugin}]})
    entries.append({"id": "agent-default-model", "config": {"provider": provider, "model": model}})
    path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".yml", delete=False) as handle:
            path = Path(handle.name)
            yaml.safe_dump(entries, handle, allow_unicode=True, sort_keys=False)
        yield str(path)
    finally:
        if path:
            path.unlink(missing_ok=True)


def subscription_entrypoint(dsh_home: Path, profile: str) -> str:
    """Use the plugin's documented absolute-path headless overlay when available."""
    for name in dict.fromkeys((profile, "desktop")):
        candidate = dsh_home / "profiles" / name / "node_modules" / "dsh-plugin-subscriptions" / "lib" / "index.js"
        if candidate.is_file():
            return str(candidate)
    return "dsh-plugin-subscriptions"


def _yaml_entries(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(data, list):
        raise DomainError(f"DSH Cordis 配置必须是 entry list：{path}")
    return data


def _entry_id(entry: dict[str, Any]) -> str:
    if entry.get("id"):
        return str(entry["id"])
    inserted = entry.get("insert")
    if isinstance(inserted, list) and inserted and isinstance(inserted[0], dict):
        return str(inserted[0].get("id", ""))
    return ""


def _entry_payload(entry: dict[str, Any]) -> dict[str, Any]:
    inserted = entry.get("insert")
    if isinstance(inserted, list) and inserted and isinstance(inserted[0], dict):
        return inserted[0]
    return entry


def _merge_entries(path: Path, replacements: list[dict[str, Any]]) -> None:
    entries = _yaml_entries(path)
    by_id = {_entry_id(entry): index for index, entry in enumerate(entries) if _entry_id(entry)}
    for replacement in replacements:
        identity = _entry_id(replacement)
        if identity in by_id:
            entries[by_id[identity]] = replacement
        else:
            entries.append(replacement)
            by_id[identity] = len(entries) - 1
    _atomic_text(path, yaml.safe_dump(entries, allow_unicode=True, sort_keys=False, width=120))


def _skill_body(project_root: Path, employee_id: str) -> str:
    path = project_root / "skills" / employee_id / "SKILL.md"
    if not path.exists():
        raise DomainError(f"缺少员工 Skill：{path}")
    body = path.read_text(encoding="utf-8").strip()
    if body.startswith("---\n") and "\n---\n" in body[4:]:
        body = body.split("\n---\n", 1)[1].strip()
    return body + RED_LINE


def _preset(project_root: Path, dsh_home: Path, employee_id: str, order: int) -> dict[str, Any]:
    display, role = EMPLOYEES[employee_id]
    persona = _skill_body(project_root, employee_id) + (
        "\n复用 DSH 官方并发、Subagent、Skill、持久任务与 Developer tools Trace；"
        "不要在 Personal OS 后端另造通用调度器。"
    )
    return {
        "insert": [{
            "id": f"preset-personal-os-{employee_id}",
            "name": "@deepseek-ai/dsh-agent-preset",
            "config": {
                "id": f"personal-os-{employee_id}",
                "name": f"Personal OS · {display}",
                "description": role + "；人工红线始终交还本人",
                "order": order,
                "plugins": [
                    {"id": "persona", "name": "@deepseek-ai/dsh-persona", "config": {"prefix": persona}},
                    {"id": "agent-instructions", "name": "@deepseek-ai/dsh-agent-instructions", "config": {"maxBytes": 65536}},
                    {"id": "time-context", "name": "@deepseek-ai/dsh-time-context"},
                    {"id": "tool-bash", "name": "@deepseek-ai/dsh-tool-bash"},
                    {"id": "tool-jobs", "name": "@deepseek-ai/dsh-tool-jobs"},
                    {"id": "tool-schedule", "name": "@deepseek-ai/dsh-tool-schedule"},
                    {"id": "skill-filesystem", "name": "@deepseek-ai/dsh-skill-filesystem", "config": {"customSkillDirs": [str(dsh_home / "skills")]}},
                    {"id": "tool-skill", "name": "@deepseek-ai/dsh-tool-skill"},
                    {
                        "id": "delegation", "name": "cordis:group", "group": True,
                        "isolate": {"workflowEngine": True},
                        "config": [
                            {"id": "tool-subagent-control", "name": "@deepseek-ai/dsh-tool-subagent-control", "config": {"interrupt": False}},
                            {"id": "tool-subagent", "name": "@deepseek-ai/dsh-tool-subagent", "config": {"provider": "spawn", "toolName": "subagent", "modelSelection": True, "modelDiscovery": True}},
                            {"id": "tool-subagent-fork", "name": "@deepseek-ai/dsh-tool-subagent", "config": {"provider": "fork", "toolName": "subagent_fork"}},
                        ],
                    },
                ],
            },
        }]
    }


def _mcp_entry(project_root: Path, pos_home: Path, dsh_home: Path) -> dict[str, Any]:
    executable = project_root / ".venv" / "bin" / "pos"
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise DomainError(f"DSH MCP 路径不存在或不可执行：{executable}；请先执行 uv sync")
    return {
        "insert": [{
            "id": "personal-os-mcp",
            "name": "@deepseek-ai/dsh-mcp-client",
            "config": {
                "serverName": "personal-os-mcp",
                "transport": "stdio",
                "command": str(executable),
                "args": ["mcp"],
                "cwd": str(project_root),
                "env": {"PERSONAL_OS_HOME": str(pos_home), "POS_SENTINEL_HOME": str(dsh_home)},
                "failOnStartupError": True,
                "startupTimeoutMs": 20000,
            },
        }]
    }


def _schedules(project_root: Path) -> list[dict[str, Any]]:
    common = {"kind": "new_once", "create": {"cwd": str(project_root), "agentPreset": "personal-os-xiaoye"}}
    return [
        {
            "key": "personal-os-decision-review-daily",
            "title": "Personal OS · 每日 09:00 决策复盘巡检",
            "timing": {"kind": "daily", "daily": {"time": "09:00:00", "time_zone": "Asia/Shanghai"}},
            "prompt": (
                "通过 personal-os-mcp 的 list_decisions 读取真实决策，只筛选 status=tracking 且 review_due_at 已到期的记录。"
                "没有到期记录就简短结束。对有到期的记录，仅生成/推送飞书复盘卡，不得替用户验证有效、证伪或延期。"
                "只有飞书 CLI 已配置时才调用 pos feishu push-card --type decision --id <真实决策ID>；未配置时明确列出缺失项，不得假报推送成功。"
            ),
            "target": common,
        },
        {
            "key": "personal-os-rsi-weekly",
            "title": "Personal OS · 每周五 21:00 Skill 进化建议",
            "timing": {"kind": "cron", "cron": {"expression": "0 21 * * 5", "time_zone": "Asia/Shanghai"}},
            "prompt": (
                "本地 Personal OS 可用时先 GET /api/skills，检查启用中的 Skill 与近期表现（GET /api/rsi/performance），"
                "按需生成进化草稿或提示在工作台启动 GEPA 演化。候选只留在工作台供本人审阅，不外发，不调用批准接口。"
            ),
            "target": common,
        },
        {
            "key": "personal-os-cognitive-digest-weekly",
            "title": "Personal OS · 每周五 18:00 认知体检",
            "timing": {"kind": "cron", "cron": {"expression": "0 18 * * 5", "time_zone": "Asia/Shanghai"}},
            "prompt": "在 Personal OS 项目目录执行 uv run pos digest-weekly，仅生成本地候选周报。汇报真实生成状态；飞书发送由用户在工作台审阅确认。",
            "target": common,
        },
    ]


def _export_skills(project_root: Path, dsh_home: Path) -> list[str]:
    written = []
    for employee_id, (display, role) in EMPLOYEES.items():
        target = dsh_home / "skills" / f"personal-os-{employee_id}" / "SKILL.md"
        if target.exists() and "<!-- Generated by pos dsh-setup -->" not in target.read_text(encoding="utf-8"):
            raise DomainError(f"拒绝覆盖非本命令生成的 Skill：{target}")
        frontmatter = (
            "<!-- Generated by pos dsh-setup -->\n---\n"
            f"name: personal-os-{employee_id}\n"
            f"description: {json.dumps('Personal OS ' + display + '：' + role + '。只读/执行员工职责，人工红线交还本人。', ensure_ascii=False)}\n"
            "user-invocable: true\n---\n\n"
        )
        _atomic_text(target, frontmatter + _skill_body(project_root, employee_id) + "\n")
        written.append(str(target))
    return written


def _profile_package(profile: Path, plugin_dir: Path) -> bool:
    path = profile / "package.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"name": "dsh-profile-desktop", "private": True}
    before = json.dumps(data, sort_keys=True)
    dependencies = data.setdefault("dependencies", {})
    dependencies[PLUGIN_NAME] = f"link:{plugin_dir}"
    bundles = data.setdefault("dsh", {}).setdefault("profile", {}).setdefault("bundles", [])
    if PLUGIN_NAME not in bundles:
        bundles.append(PLUGIN_NAME)
    changed = json.dumps(data, sort_keys=True) != before
    if changed:
        _atomic_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return changed


def _check_profile_bundle(profile: Path, plugin_dir: Path) -> list[str]:
    problems = []
    manifest = profile / "package.json"
    try:
        package = json.loads(manifest.read_text(encoding="utf-8"))
        dependency = package["dependencies"][PLUGIN_NAME]
        bundles = package["dsh"]["profile"]["bundles"]
    except (OSError, ValueError, TypeError, KeyError):
        return [f"profile 未声明 {PLUGIN_NAME} bundle（{manifest}）"]
    if not isinstance(bundles, list) or PLUGIN_NAME not in bundles:
        problems.append(f"profile 未启用 {PLUGIN_NAME} bundle")
    expected = plugin_dir.resolve()
    if not isinstance(dependency, str) or not dependency.startswith("link:") or (profile / dependency[5:]).resolve() != expected:
        problems.append(f"profile 的 {PLUGIN_NAME} 依赖须链接到当前项目")

    installed = profile / "node_modules" / PLUGIN_NAME
    if not installed.is_dir() or installed.resolve() != expected:
        problems.append(f"{PLUGIN_NAME} bundle 未安装或未链接到当前项目（{installed}）")
        return problems
    try:
        bundle = json.loads((installed / "package.json").read_text(encoding="utf-8"))
        if bundle["name"] != PLUGIN_NAME or bundle["dsh"]["bundle"]["patch"] not in {"./cordis.patch.yml", "cordis.patch.yml"}:
            problems.append(f"{PLUGIN_NAME} bundle 清单不匹配")
    except (OSError, ValueError, TypeError, KeyError):
        problems.append(f"{PLUGIN_NAME} bundle 清单无法读取")
    for filename in ("client.js", "index.js", "cordis.patch.yml", SCHEDULE_FILE):
        if not (installed / filename).is_file():
            problems.append(f"{PLUGIN_NAME} bundle 缺少 {filename}")
    return problems


def setup_dsh(
    profile: Path | None = None,
    dsh_home: Path | None = None,
    project_root: Path = PROJECT_ROOT,
    pos_home: Path | None = None,
    install: bool = True,
    check: bool = False,
) -> dict[str, Any]:
    profile = (profile or Path("~/.dsh/profiles/desktop")).expanduser().resolve()
    dsh_home = (dsh_home or profile.parent.parent).expanduser().resolve()
    pos_home = pos_home.expanduser().resolve() if pos_home is not None else home()
    project_root = project_root.expanduser().resolve()
    plugin_dir = project_root / "dsh-plugin"
    patch_path = plugin_dir / "cordis.patch.yml"
    schedule_path = plugin_dir / SCHEDULE_FILE
    presets = [_preset(project_root, dsh_home, employee_id, 20 + index) for index, employee_id in enumerate(EMPLOYEES)]
    mcp = _mcp_entry(project_root, pos_home, dsh_home)
    schedules = _schedules(project_root)
    expected_skills = [dsh_home / "skills" / f"personal-os-{employee_id}" / "SKILL.md" for employee_id in EMPLOYEES]

    if check:
        project_ids = {_entry_id(entry) for entry in _yaml_entries(patch_path)}
        profile_entries = _yaml_entries(profile / "cordis.patch.yml")
        profile_by_id = {_entry_id(entry): entry for entry in profile_entries if _entry_id(entry)}
        missing = [f"preset-personal-os-{employee_id}" for employee_id in EMPLOYEES if f"preset-personal-os-{employee_id}" not in project_ids]
        missing.extend(_check_profile_bundle(profile, plugin_dir))
        actual_mcp = profile_by_id.get("personal-os-mcp")
        if not actual_mcp:
            missing.append("personal-os-mcp")
        elif "insert" not in actual_mcp:
            missing.append("personal-os-mcp 必须使用官方 insert 挂载")
        elif _entry_payload(actual_mcp).get("name") != _entry_payload(mcp).get("name") or _entry_payload(actual_mcp).get("config") != _entry_payload(mcp).get("config"):
            missing.append("personal-os-mcp 配置不一致（命令、路径或环境变量）")
        missing.extend(str(path) for path in expected_skills if not path.exists())
        if not schedule_path.exists():
            missing.append(str(schedule_path))
        if missing:
            raise DomainError("DSH setup 校验失败：" + "、".join(missing))
        return {"state": "ok", "profile": str(profile), "presets": list(EMPLOYEES), "schedules": [item["key"] for item in schedules], "mcp": _entry_payload(mcp)["config"]}

    _merge_entries(patch_path, presets)
    _atomic_text(schedule_path, json.dumps(schedules, ensure_ascii=False, indent=2) + "\n")
    _merge_entries(profile / "cordis.patch.yml", [mcp])
    skills = _export_skills(project_root, dsh_home)
    package_changed = _profile_package(profile, plugin_dir)
    install_result = "skipped"
    if install:
        corepack = shutil.which("corepack")
        if not corepack:
            raise DomainError("未找到 corepack，无法更新 desktop profile 的本地 link 依赖")
        result = subprocess.run([corepack, "pnpm", "install", "--dir", str(profile)], text=True, capture_output=True, check=False)
        install_result = "completed" if result.returncode == 0 else "failed"
        if result.returncode:
            raise DomainError("pnpm 更新 DSH desktop profile 失败：" + (result.stderr or result.stdout)[-1200:])
    return {
        "state": "configured",
        "profile": str(profile),
        "plugin": str(plugin_dir),
        "mcp": _entry_payload(mcp)["config"],
        "presets": [f"personal-os-{employee_id}" for employee_id in EMPLOYEES],
        "skills": skills,
        "schedule_templates": [item["key"] for item in schedules],
        "package_changed": package_changed,
        "install": install_result,
        "restart_required": True,
        "note": "声明已写入；重启 DSH 后由官方 Loader / Schedule 激活，需在桌面 UI 复核，不能把文件存在等同于 UI 已连接。",
    }
