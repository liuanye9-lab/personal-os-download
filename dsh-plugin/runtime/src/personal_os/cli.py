from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

import typer

from .config import PROJECT_ROOT, ensure_home
from .db import Database
from .feishu import FeishuBridge
from .human_gate import HumanGateError, resolve_cli_human, set_kill_switch
from .providers import ProviderError, ProviderRouter
from .rsi import RsiRunner
from .services import DomainError, PersonalOS

app = typer.Typer(help="Personal OS：本地优先的认知与执行操作系统", no_args_is_help=True)
node_app = typer.Typer(help="认知公理管理")
decision_app = typer.Typer(help="Colab 决策单元")
feishu_app = typer.Typer(help="飞书卡片与同步")
app.add_typer(node_app, name="node")
app.add_typer(decision_app, name="decision")
app.add_typer(feishu_app, name="feishu")

YES = typer.Option(False, "--yes", help="确认这是你本人的操作。仅在交互终端（TTY）或设置 POS_HUMAN_TOKEN 时生效，AI 经子进程调用无法伪造")


def emit(value) -> None:
    typer.echo(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def data_arg(value: str) -> dict:
    path = Path(value)
    return json.loads(path.read_text(encoding="utf-8") if path.exists() else value)


@app.command()
def init():
    """初始化 ~/.personal-os、WAL 数据库、Markdown/Git 与 0600 权限。"""
    import shutil
    import uuid
    service = PersonalOS()
    actions = {"xiaoye": "home.exception", "qingcheng": "capture.segment", "mingli": "drill.peel", "luban": "task.execute", "tiemian": "task.review"}
    existing = {skill["name"] for skill in service.list_skills()}
    for path in sorted((PROJECT_ROOT / "skills").glob("*/SKILL.md")):
        target = ensure_home() / "skills" / path.parent.name
        target.mkdir(exist_ok=True)
        shutil.copyfile(path, target / "SKILL.md")
        if path.parent.name not in existing:
            service.register_skill({"name": path.parent.name, "bound_ui_action": actions[path.parent.name], "bound_emp": path.parent.name, "version": "0.1.0", "prompt_body": path.read_text(encoding="utf-8")}, service.human_token())
    service.store.snapshot("initialize Personal OS sovereign store")
    emit(service.status())


@app.command()
def capture(title: str, domain: str = "未分类", channel: str = "local", content: str = ""):
    emit(PersonalOS().capture_source(title, domain, channel, content))


@app.command()
def drill(segment_id: str, answer: str = "", use_model: bool = typer.Option(True, "--model", help="使用明理真实 Provider；本地模板路径已移除")):
    emit(PersonalOS().drill_down(segment_id, answer, use_model=use_model))


@app.command("drill-branch")
def drill_branch(branch_id: str, action: str, text: str = "", yes: bool = YES):
    emit(PersonalOS().update_drill_branch(branch_id, action, text, resolve_cli_human(yes)))


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8765):
    import uvicorn
    # Legacy sentinel watches may still carry a query token. Never write it
    # to uvicorn's request-line access log; new callers use X-Node-Token.
    uvicorn.run("personal_os.api:app", host=host, port=port, access_log=False)


@app.command("workbench-open")
def workbench_open(
    target: str = typer.Option("http://127.0.0.1:8765/?tab=notes", "--target", help="loopback 工作台目标"),
    open_browser: bool = typer.Option(True, "--open/--no-open", help="自动打开默认浏览器"),
):
    """签发 90 秒一次性本机握手并打开工作台；绝不打印长期人工令牌。"""
    import webbrowser
    from .local_handshake import TICKET_SECONDS, issue_handshake
    url = issue_handshake(Database(), target)
    opened = bool(webbrowser.open(url)) if open_browser else False
    emit({"opened": opened, "expires_in_seconds": TICKET_SECONDS, **({} if opened else {"url": url})})


@app.command("ai-ping")
def ai_ping(employee: str = "qingcheng", timeout: int = typer.Option(120, min=1, max=600)):
    """真实发送短提示，返回实际 Provider、DSH 路由、模型和耗时；失败非零退出。"""
    result = ProviderRouter().generate(employee, "这是 Personal OS 的真实模型连通性诊断。只回复 POS_AI_OK，不要调用任何工具。", timeout=timeout)
    emit({"state": "ok", "employee": employee, "provider": result["provider"], "route": result.get("route"), "model": result["model"], "latency_ms": result.get("latency_ms"), "fallback": result.get("fallback", False), "reply": result["text"][:300]})


@app.command()
def doctor():
    """检查数据库、配置权限、前端构建、模型路由与可选外部依赖，不读取或打印密钥。"""
    from .operations import doctor_report
    emit(doctor_report())


@app.command("lay-status")
def lay_status():
    """检查可选 Lay OS 本地桥接；不读取或导出素材正文。"""
    from .lay_bridge import connection_status
    emit(connection_status(check=True))


@app.command("lay-reconcile")
def lay_reconcile(export_id: str):
    """按已有导出回执只读查询 Lay 并修复本地状态；不新建或批准 Proposal。"""
    from .services.lay_export import LayExportService
    emit(LayExportService().reconcile(export_id))


@app.command()
def backup():
    """使用 SQLite 在线备份并打包 Markdown 资产，写入本机 backups 目录。"""
    from .operations import backup_now
    emit(backup_now())


@app.command("mcp-serve")
def mcp_serve_command(transport: Optional[str] = typer.Option(None, help="stdio（默认）或 http（Streamable HTTP）"), host: str = "127.0.0.1", port: int = 8766):
    from .mcp_server import serve as mcp_serve
    mcp_serve(transport, host, port)


@app.command("mcp")
def mcp_command(transport: Optional[str] = typer.Option(None, help="stdio（默认）或 http（Streamable HTTP）"), host: str = "127.0.0.1", port: int = 8766):
    """DSH 桌面端使用的 MCP 启动别名；默认 stdio。"""
    mcp_serve_command(transport, host, port)


@app.command("human-token")
def human_token():
    """打印本地人工令牌（仅在交互终端执行），粘贴到工作台「人工令牌」后即可执行红线操作。"""
    if not sys.stdin.isatty():
        raise typer.BadParameter("为防止 AI 读取，人工令牌只能在交互终端打印；也可直接查看 ~/.personal-os/config.json 的 human_token")
    emit({"human_token": PersonalOS().human_token(), "usage": "工作台右上角「人工令牌」粘贴一次即可；API 调用请放在 X-Human-Token 请求头"})


@app.command("kill-switch")
def kill_switch(engaged: bool = typer.Option(..., "--on/--off"), reason: str = "人工急停", yes: bool = YES):
    """全局急停：挂起所有 Provider 调用、任务租约、RSI 运行与 24h 哨兵注册；解除同样需要人工。"""
    emit(set_kill_switch(Database(), engaged, resolve_cli_human(yes), reason))


@app.command("git-audit")
def git_audit():
    """检查 ~/.personal-os 的 Git 索引与历史是否含数据库或密钥（只读）。"""
    emit(PersonalOS().store.audit())


@app.command("sync-feishu")
def sync_feishu(all: bool = typer.Option(False, "--all", help="将历史沉淀全部纳入 Wiki 同步队列")):
    if all:
        from .feishu_wiki import FeishuWikiSync
        emit(FeishuWikiSync().sync(all=True))
    else:
        emit(FeishuBridge().sync())


@app.command("feishu-config")
def feishu_config(values: Optional[list[str]] = typer.Option(None, "--set", help="非敏感配置，格式 key=value；可重复传入")):
    """读取或保存统一飞书配置；App Secret 只允许来自环境变量。"""
    from .feishu_routes import public_feishu_config, save_feishu_config
    if not values:
        emit(public_feishu_config())
        return
    payload = {}
    for item in values:
        key, separator, value = item.partition("=")
        if not separator:
            raise typer.BadParameter("--set 必须使用 key=value")
        payload[key] = value
    try:
        emit(save_feishu_config(PersonalOS(), payload))
    except ValueError as error:
        raise typer.BadParameter(str(error)) from error


@app.command("feishu-listen")
def feishu_listen():
    """使用飞书官方 WebSocket 长连接接收消息与卡片动作，无需公网回调。"""
    from .feishu_ws import FeishuWebSocketBridge, feishu_ws_status
    service = PersonalOS()
    status = feishu_ws_status(service.db.path.parent)
    if not status["credentials_configured"]:
        emit({**status, "setup": ["export FEISHU_APP_ID=<app-id>", "export FEISHU_APP_SECRET=<app-secret>", "export FEISHU_VERIFICATION_TOKEN=<verification-token>"]})
        raise typer.Exit(4)
    FeishuWebSocketBridge(service).listen()


@app.command("dsh-setup")
def dsh_setup_command(
    profile: Path = typer.Option(Path("~/.dsh/profiles/desktop"), "--profile", help="DSH desktop profile 目录"),
    dsh_home: Optional[Path] = typer.Option(None, "--dsh-home", help="DSH_HOME；默认取 profile 上两级"),
    skip_install: bool = typer.Option(False, "--skip-install", help="只写声明，不运行 corepack pnpm install"),
    check: bool = typer.Option(False, "--check", help="只校验现有声明，不写文件"),
):
    """生成并挂载 DSH 官方 MCP、Agent presets、Skills 与 Scheduled tasks 声明。"""
    from .dsh_setup import setup_dsh
    emit(setup_dsh(profile=profile, dsh_home=dsh_home, install=not skip_install, check=check))


@app.command("archive-cold")
def archive_cold():
    emit({"archived": PersonalOS().archive_cold(14)})


@app.command("rsi-run")
def rsi_run(skill_id: str):
    emit(RsiRunner().run(skill_id))


@app.command("digest-weekly")
def digest_weekly():
    """生成到工作台，飞书发送由用户另行确认。"""
    from .services.digest import CognitiveDigestService

    emit(CognitiveDigestService(PersonalOS()).generate())


@node_app.command("create")
def node_create(data: str = typer.Option(..., help="JSON 字符串或 JSON 文件"), yes: bool = YES):
    emit(PersonalOS().create_cognitive_node(data_arg(data), resolve_cli_human(yes)))


@node_app.command("revoke")
def node_revoke(node_id: str, yes: bool = YES):
    emit(PersonalOS().revoke_cognitive_node(node_id, resolve_cli_human(yes)))


@node_app.command("list")
def node_list(all: bool = False):
    emit(PersonalOS().list_nodes(all))


@decision_app.command("create")
def decision_create(data: str = typer.Option(...), yes: bool = YES):
    emit(PersonalOS().record_decision(data_arg(data), resolve_cli_human(yes)))


@decision_app.command("review")
def decision_review(decision_id: str, action: str, yes: bool = YES):
    emit(PersonalOS().review_decision(decision_id, action, resolve_cli_human(yes)))


@decision_app.command("list")
def decision_list():
    emit(PersonalOS().list_decisions())


@feishu_app.command("push-card")
def push_card(type: str = typer.Option(...), id: str = typer.Option(...), receive_id: str = ""):
    emit(FeishuBridge().push_card(type, id, receive_id))


@app.command("claim")
def claim(token: str, employee: Optional[str] = None):
    expected = ensure_home().joinpath("config.json")
    config = json.loads(expected.read_text(encoding="utf-8"))
    if token != config["node_token"]:
        raise typer.BadParameter("节点令牌无效")
    emit(PersonalOS().claim_task(employee))


def main():
    try:
        app()
    except HumanGateError as exc:  # exit 3 = "a human must do this"; distinct from exit 2 = bad input
        typer.secho(str(exc), fg=typer.colors.RED)
        raise SystemExit(3) from exc  # typer.Exit only works inside click's standalone context; here we ARE the process
    except DomainError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise SystemExit(2) from exc
    except ProviderError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise SystemExit(4) from exc


if __name__ == "__main__":
    main()
