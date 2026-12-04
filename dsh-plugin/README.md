# Personal OS · DeepSeek (DSH) 插件版

这是 Personal OS 面向 **DeepSeek Harness (DSH)** 的官方插件版本。它把本地 Personal OS 工作台、念头暂存、只读引用桥接、主题同步和官方定时任务接入 DSH，并与独立的桌面版 Personal OS 共享同一份本地数据库（`~/.personal-os-dsh/core.db`）。

## 安装方式

### 方式一：DSH 客户端直装（推荐）

在 DSH 的「插件 → 添加插件」中粘贴 Release 的 `.tgz` 安装包地址（例如 `personal-os-dsh-0.2.2.tgz`）。

### 方式二：命令行安装

```sh
./scripts/install-dsh-plugin.sh --profile web --ref main
```

只查看固定提交安装地址而不修改 DSH：

```sh
./scripts/install-dsh-plugin.sh --ref main --print-spec
```

如果系统未单独安装 `pnpm`，安装器会通过 Corepack 创建临时 shim，不修改全局 Node.js 配置。安装后如未开启热重载，重启 DSH 即可生效。

## 前置服务与定时任务

- 打开左侧栏 **Personal OS** 标签时，插件会在 DSH 主进程检查 `127.0.0.1:8765`；服务已经运行时直接连接，未运行时自动从已安装的 Personal OS 运行目录启动，无需手动执行 `uv run pos serve`。
- 插件依次从 `PERSONAL_OS_PROJECT_ROOT`、插件相邻目录、`~/Desktop/personal os` 和 `~/personal os` 查找包含 `pyproject.toml` 与 `src/personal_os/api.py` 的运行目录。启动日志位于 `~/.personal-os-dsh/logs/dsh-backend.log`。
- 未找到运行目录时，界面会明确报告“缺少运行组件”；插件不会自动下载后端，也不会占用已有其他服务的 8765 端口。
