# Personal OS 发布与更新运维

## 产品与公开通道

当前公开产品是 **Personal OS**，灵动胶囊是它的桌面功能。应用标识保持为 `com.lay.personal-os.workbench`，以兼容现有数据和配置。

- 项目源码：`https://github.com/liuanye9-lab/my-personal-os`
- 公开分发仓库：`https://github.com/liuanye9-lab/personal-os-download`
- 下载页：`https://liuanye9-lab.github.io/personal-os-download/`

公开 Release 是安装包、DSH 插件与 SHA256 的权威来源。下载页只选择当前正式 Release 中的 `Personal-OS-<版本>-arm64.dmg`。

## 本地构建与验收

在 `my-personal-os` 对应源码目录执行：

```sh
cd apps/lay-workbench-electron
npm test
LAY_WORKBENCH_APP_OUTPUT="../../dist/Personal OS.app" npm run pack
```

发布打包前必须确认：

- `Contents/MacOS/Electron` 只含 `arm64`；
- 应用标识为 `com.lay.personal-os.workbench`；
- `CFBundleName` 与 `CFBundleDisplayName` 均为 `Personal OS`；
- 应用包含 `PersonalOS.icns`，ad-hoc 签名通过 `codesign --verify --deep --strict`；
- 包内 `lay-personal-os-ui.js` 包含“从收录到复盘，留在一个窗口”“切换不会重载 Lay”“进入统一工作区”；
- 首页、音乐、通知和融合工作台通过实际界面验收；
- DMG 可读，安装窗口包含品牌背景、应用图标、Applications 链接与安装引导；
- DMG 与 DSH `.tgz` 均有独立 SHA256 和 `release-manifest.json`。

分发目录中执行：

```sh
python3 scripts/render_dmg_background.py
./scripts/package-macos-arm64.sh
python3 scripts/publish_public_release.py
```

公开脚本只同步白名单文件、校验资产哈希并上传 Release。已有不同内容的同名资产会拒绝覆盖；不要用同名标签发布另一个不同包。

本机到 GitHub 的大文件上传失败时，可使用公开仓库的 `Verify and upload a release asset` 工作流：提供临时 HTTPS 地址、既有 tag、资产文件名和预期 SHA256。工作流会在云端重新下载并校验摘要，只有一致时才附加到 Release。

## 安装与更新

### 新用户

1. 从下载页取得 `Personal-OS-<版本>-arm64.dmg` 和对应 `.sha256`。
2. 可选校验：`shasum -a 256 -c Personal-OS-<版本>-arm64.dmg.sha256`。
3. 打开 DMG，把 **Personal OS.app** 拖入 **Applications**。
4. 推出安装盘，从“应用程序”打开 Personal OS。首次如被安全提示拦截，在 Finder 中右键应用并选择“打开”。

Personal OS 是完整 Electron 应用。融合工作台会如实显示个人服务是否已连接；未连接时仍可使用本地首页、剪贴板、笔记、音乐与通知功能。

### 已安装用户

1. 备份个人资料，确认没有未保存草稿或正在执行的关键工作流。
2. 从公开下载页取得最新 Personal OS ARM64 DMG。
3. 正常退出旧应用后替换 `/Applications/Personal OS.app`。
4. 重新打开，核对版本、首页、音乐、通知与融合工作台。

当前更新是“网页检查 + 下载 + 用户替换”，不是后台静默覆盖。替换应用不等于清空个人资料，但任何版本切换都应先备份。

## DSH 插件安装与更新

### 添加插件窗口（推荐）

在 DSH 的“插件 → 添加插件”中粘贴 Release 里的 `.tgz` 完整地址，例如：

```text
https://github.com/liuanye9-lab/personal-os-download/releases/download/v0.15.3/personal-os-dsh-0.2.4.tgz
```

已有旧版时，先卸载旧版再安装。安装成功后点击“立即启用”，插件页应显示 Personal OS 为“运行中”。不要把 `dsh/index.json` 粘到“添加插件”。

0.2.3 起，DSH 远程连接协议作为正式依赖自动安装，安装包同时自携 Personal OS 后端、已构建工作台、数据库迁移与锁定的 Python 依赖清单，不再依赖开发机源码目录或全局 `node_modules`。打开左侧 Personal OS 时会复用健康服务，或从插件内置 `runtime` 自动启动；首次准备期间持续显示进度并自动刷新，无需手动执行终端命令。如果 8765 被其他服务占用或启动失败，面板会显示具体原因。

0.2.4 修正客户端对 DSH `RemoteResult` 的解包：只有远程调用成功且内层健康结果为 `ready=true` 时才挂载工作台；远程错误会显示真实原因，不再一律落到笼统的“尚未连接”。

定时任务的 `timing` 必须遵守当前 DSH 官方 selector 契约：每日任务使用 `kind + daily`，Cron 任务使用 `kind + cron`，时区字段为 `time_zone`。修改后必须在真实 DSH Desktop 中安装并启用验证，不能只运行 mock 测试。

### 索引入口

`https://liuanye9-lab.github.io/personal-os-download/dsh/index.json` 只用于支持“添加索引源”的界面。索引中的 Git 来源固定完整提交并携带 `path:/dsh-plugin`，供支持 monorepo 的安装器使用。

### 源码目录命令安装

```sh
./scripts/install-dsh-plugin.sh --profile web --ref main
# 只生成地址，不修改 DSH
./scripts/install-dsh-plugin.sh --ref v0.15.3 --print-spec
```

桌面版专属 profile 由 DSH Desktop 管理，外部 CLI 不能替代应用内安装。缺少 `pnpm` 时，Web profile 安装脚本通过 Corepack 创建临时 shim，不要求修改全局 Node.js 配置。

## 回滚与故障证据

- 回滚前备份，并检查配置和数据兼容性；不要假定替换二进制就能恢复全部状态。
- 下载异常时记录 Release 版本、资产名称、SHA256 和实际错误。
- DSH 报插件激活错误时，保留完整错误类别，并在同一 DSH Desktop 入口复验。
- 网站查询失败时，下载按钮回退到 Release 页面，不伪造最新版本或下载成功状态。

## 当前边界

- 仅发布 Apple Silicon ARM64、macOS 13+ 安装包；没有 Intel 或 Windows 安装器。
- 当前为 ad-hoc 签名，尚未接入 Apple Developer ID 与公证。
- 尚未接入签名自动替换框架；更新需要用户确认并手动替换应用。
