# Personal OS 官方下载与双版本分发

这是 **Personal OS** 的公开分发仓库，提供两个清晰分离的官方版本：

1. **Personal OS 独立应用版（macOS Apple Silicon）**：原生 `Personal OS.app`（`com.personalos.app`），以独立桌面主窗口呈现完整工作台，并原生融合轻量的**灵动胶囊**快捷入口（`Option + Space`）。
2. **Personal OS DeepSeek 插件版（DSH Plugin）**：标准 DSH 插件包（`personal-os-dsh-<版本>.tgz`），在 DeepSeek Harness 左侧栏挂载工作台，提供念头暂存囊、只读引用桥接与官方定时任务。

- 下载页：https://liuanye9-lab.github.io/personal-os-download/
- ARM64 安装包与插件 Release：https://github.com/liuanye9-lab/personal-os-download/releases/latest
- 发布与更新运维：[docs/RELEASE_OPERATIONS.md](docs/RELEASE_OPERATIONS.md)

## 安装独立应用（macOS ARM64）

下载 `Personal-OS-<版本>-arm64.dmg`，打开后将 **Personal OS.app** 拖入「应用程序」。当前为 ad-hoc 签名，首次打开请在 Finder 中右键应用并选择「打开」。

## 安装 DeepSeek (DSH) 插件版

在 DSH 的「插件 → 添加插件」中粘贴 Release 中的 `personal-os-dsh-<版本>.tgz` 完整下载地址（不要把 `index.json` 粘进该窗口）。

插件索引 `https://liuanye9-lab.github.io/personal-os-download/dsh/index.json` 仅用于支持「添加索引源」的入口。

也可在源码目录执行：

```sh
./scripts/install-dsh-plugin.sh --profile web --ref main
```

## 本地验证

```sh
npm test --prefix website
npm test --prefix dsh-plugin
python3 scripts/build_download_site.py --commit "$(git rev-parse HEAD)"
```
