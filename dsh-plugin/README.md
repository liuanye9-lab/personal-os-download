# Personal OS for DeepSeek Harness

把 Personal OS 工作台、念头暂存、只读引用桥接和官方定时任务接入 DSH。

## 从 GitHub 安装

在 Personal OS 源码目录运行：

```sh
./scripts/install-dsh-plugin.sh --profile web --ref main
```

安装器会把 `main` 解析成完整提交，并生成 DSH 支持的 monorepo 子目录安装地址：

```text
git+https://github.com/liuanye9-lab/personal-os-download.git#<完整提交>&path:/dsh-plugin
```

只查看安装地址而不修改 DSH：

```sh
./scripts/install-dsh-plugin.sh --ref main --print-spec
```

如果电脑没有独立的 `pnpm` 命令，安装器会通过 Corepack 创建临时 shim，不改全局 Node.js 配置。`desktop` profile 必须先由 DSH Desktop 初始化；安装后如未启用热重载，需要重启 DSH。

## 定时任务的工作目录

GitHub 安装后的插件位于 DSH profile 的 `node_modules`，不能把它误当成 Personal OS 项目目录。需要官方定时任务时，将 `PERSONAL_OS_PROJECT_ROOT` 指向包含 `pyproject.toml` 与 `src/personal_os/api.py` 的已安装运行目录；未设置时插件正常加载，但不会创建定时任务。
