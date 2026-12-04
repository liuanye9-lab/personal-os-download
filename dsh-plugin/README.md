# Personal OS · DeepSeek (DSH) 插件版

这是 Personal OS 面向 **DeepSeek Harness (DSH)** 的官方插件版本。它把本地 Personal OS 工作台、念头暂存、只读引用桥接、主题同步和官方定时任务接入 DSH，并与独立的桌面版 Personal OS 共享同一份本地数据库（`~/.personal-os-dsh/core.db`）。

## 安装方式

### 方式一：DSH 客户端直装（推荐）

在 DSH 的「插件 → 添加插件」中粘贴 Release 的 `.tgz` 安装包地址（例如 `personal-os-dsh-0.2.3.tgz`）。

### 方式二：命令行安装

```sh
./scripts/install-dsh-plugin.sh --profile web --ref main
```

只查看固定提交安装地址而不修改 DSH：

```sh
./scripts/install-dsh-plugin.sh --ref main --print-spec
```

如果系统未单独安装 `pnpm`，安装器会通过 Corepack 创建临时 shim，不修改全局 Node.js 配置。安装后如未开启热重载，重启 DSH 即可生效。

## 本机运行与定时任务

- 安装包自携 Personal OS 后端、已构建工作台、数据库迁移和锁定的 Python 依赖清单；不要求电脑存在源码目录。
- 打开左侧栏 **Personal OS** 时，插件先复用 `127.0.0.1:8765` 上健康的服务；离线时从插件内置 `runtime` 自动启动，无需手动执行终端命令。
- 首次启动由 `uv` 按锁文件准备隔离 Python 环境，可能需要几分钟；界面会持续显示准备状态并自动刷新。启动日志位于 `~/.personal-os-dsh/logs/dsh-backend.log`。
- DSH 远程连接协议是正式安装依赖，不依赖另一台电脑的全局 `node_modules`。
- `PERSONAL_OS_PROJECT_ROOT` 仍可用于开发调试；没有设置时始终优先使用插件内置运行组件。插件不会覆盖或占用已有其他服务的 8765 端口。
