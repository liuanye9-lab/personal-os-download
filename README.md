# Personal OS 官方下载与 DSH 分发

这是 **Personal OS** 的公开分发仓库，包含下载站、DSH 插件、发布说明和安装包入口；不包含私人源码历史、个人数据或本机配置。

- 下载页：https://liuanye9-lab.github.io/personal-os-download/
- 最新安装包：https://github.com/liuanye9-lab/personal-os-download/releases/latest
- 项目源码：https://github.com/liuanye9-lab/my-personal-os
- 发布与更新运维：[docs/RELEASE_OPERATIONS.md](docs/RELEASE_OPERATIONS.md)

## 安装 Personal OS

1. 下载 `Personal-OS-<版本>-arm64.dmg`。
2. 打开 DMG，把 **Personal OS.app** 拖入 **Applications**。
3. 推出安装盘，从“应用程序”启动。

安装包仅支持 Apple Silicon ARM64、macOS 13+。当前使用 ad-hoc 签名，首次如被安全提示拦截，请在 Finder 中右键 Personal OS，选择“打开”，再确认一次。

## 安装 DSH 插件

在 DSH 的“插件 → 添加插件”中粘贴 Release 里的 `personal-os-dsh-<版本>.tgz` 完整下载地址。已有旧版时，先卸载旧版再安装；安装成功后点击“立即启用”。插件页应显示 Personal OS 为“运行中”。

不要把 `index.json` 粘进“添加插件”。插件索引 `https://liuanye9-lab.github.io/personal-os-download/dsh/index.json` 只用于支持“添加索引源”的入口。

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
