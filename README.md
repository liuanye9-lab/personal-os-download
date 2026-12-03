# Lay 灵动胶囊官方下载与 DSH 分发

这是 **LayWorkbench / Lay 灵动胶囊**的公开分发仓库，只包含下载站、DSH 插件、发布说明和安装包入口；不包含私人源码历史、个人数据或本机配置。

正确应用包含首页、音乐、通知和 Personal OS 融合工作台。`PersonalOSCapsule` 的简易记录界面不是本发布线产品。

- 下载页：https://liuanye9-lab.github.io/personal-os-download/
- ARM64 安装包：https://github.com/liuanye9-lab/personal-os-download/releases/latest
- 原项目参考：https://github.com/liuanye9-lab/my-personal-os
- 发布与更新运维：[docs/RELEASE_OPERATIONS.md](docs/RELEASE_OPERATIONS.md)

## 安装应用

下载 `LayWorkbench-<版本>-arm64.dmg`，打开后把 **LayWorkbench.app** 拖入“应用程序”。当前为 ad-hoc 签名，首次打开请在 Finder 中右键应用并选择“打开”。

## 安装 DSH 插件

在 DSH 的“插件 → 添加插件”中粘贴 Release 里的 `personal-os-dsh-<版本>.tgz` 完整下载地址。不要把 `index.json` 粘进这个窗口。

插件索引 `https://liuanye9-lab.github.io/personal-os-download/dsh/index.json` 只用于支持“添加索引源”的入口。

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

安装包仅支持 Apple Silicon ARM64、macOS 13+。
