# Personal OS 官方下载与 DSH 分发

这是 Personal OS 的**公开分发仓库**，只包含下载站、DSH 插件、发布说明和安装包下载入口；不包含私人源码历史、个人数据或本机配置。

- 下载页：https://liuanye9-lab.github.io/personal-os-download/
- ARM64 安装包：https://github.com/liuanye9-lab/personal-os-download/releases/latest
- DSH 插件索引：https://liuanye9-lab.github.io/personal-os-download/dsh/index.json
- 发布与更新运维：[docs/RELEASE_OPERATIONS.md](docs/RELEASE_OPERATIONS.md)

## 安装 DSH 插件

```sh
./scripts/install-dsh-plugin.sh --profile web --ref main
```

只生成固定提交的安装地址，不修改 DSH：

```sh
./scripts/install-dsh-plugin.sh --ref main --print-spec
```

安装器会解析完整提交并携带 `path:/dsh-plugin`。缺少 `pnpm` 时使用临时 Corepack shim，不修改全局 Node.js 配置。

## 本地验证

```sh
npm test --prefix website
npm test --prefix dsh-plugin
python3 scripts/build_download_site.py --commit "$(git rev-parse HEAD)"
```

安装包仅支持 Apple Silicon ARM64、macOS 13+。当前为 ad-hoc 签名，首次打开请在 Finder 中右键应用并选择“打开”。
