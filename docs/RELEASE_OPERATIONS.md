# Lay 灵动胶囊发布与更新运维

## 唯一产品与公开通道

当前公开产品是 **LayWorkbench / Lay 灵动胶囊**，应用标识为 `com.lay.personal-os.workbench`。正确界面包含首页、音乐、通知和“融合工作台”，以及“从收录到复盘，留在一个窗口”“进入统一工作区”。

原项目参考：`https://github.com/liuanye9-lab/my-personal-os`

公开分发仓库：`https://github.com/liuanye9-lab/personal-os-download`

下载页：`https://liuanye9-lab.github.io/personal-os-download/`

公开 Release 是安装包与 SHA256 的权威来源。`PersonalOSCapsule` 是另一套简易记录界面，**不是本发布线的产品**；打包与下载脚本都会拒绝它，不得用它回退或顶替 LayWorkbench。

## 本地构建与验收

在 `my-personal-os` 对应源码目录执行：

```sh
cd apps/lay-workbench-electron
npm test
LAY_WORKBENCH_APP_OUTPUT="../../dist/LayWorkbench.app" npm run pack
```

发布打包前必须确认：

- `Contents/MacOS/Electron` 只含 `arm64`；
- 应用标识为 `com.lay.personal-os.workbench`；
- ad-hoc 签名通过 `codesign --verify --deep --strict`；
- 包内 `lay-personal-os-ui.js` 包含“从收录到复盘，留在一个窗口”“切换不会重载 Lay”“进入统一工作区”；
- 首页、音乐、通知和融合工作台通过实际界面验收；
- DMG 可读，DMG 与 DSH `.tgz` 均有独立 SHA256 和 `release-manifest.json`。

分发目录中执行：

```sh
./scripts/package-macos-arm64.sh
python3 scripts/publish_public_release.py
```

公开脚本只同步白名单文件、校验资产哈希并上传 Release。已有不同内容的同名资产会拒绝覆盖；不要用同名标签发布另一个不同包。

## 安装与更新

### 新用户

1. 从下载页取得 `LayWorkbench-<版本>-arm64.dmg` 和对应 `.sha256`。
2. 可选校验：`shasum -a 256 -c LayWorkbench-<版本>-arm64.dmg.sha256`。
3. 打开 DMG，把 **LayWorkbench.app** 拖入 `/Applications`。
4. 在 Finder 中右键 LayWorkbench，选择“打开”。展开后核对首页、音乐、通知与融合工作台。

LayWorkbench 是完整 Electron 应用，不要求安装旧 PersonalOSCapsule 的 `uv` 首次运行组件。Personal OS 服务是否已连接会在融合工作台中如实显示；未连接时仍可先使用 Lay 本地功能。

### 已安装用户

1. 备份个人资料，确认没有未保存草稿或正在执行的关键工作流。
2. 从公开下载页取得最新 LayWorkbench ARM64 DMG。
3. 正常退出旧应用后替换 `/Applications/LayWorkbench.app`。
4. 重新打开，核对版本和图 2 界面，并检查 Personal OS 连接状态。

当前更新是“网页检查 + 下载 + 用户替换”，不是后台静默覆盖。替换应用不等于清空个人资料，但任何版本切换都应先备份。

## DSH 插件安装与更新

### 添加插件窗口（推荐）

在 DSH 的“插件 → 添加插件”中粘贴 Release 里的 `.tgz` 完整地址，例如：

```text
https://github.com/liuanye9-lab/personal-os-download/releases/download/v0.15.2/personal-os-dsh-0.2.0.tgz
```

该窗口接受包名、Git 仓库或 tarball，**不要把 `dsh/index.json` 粘到这里**。若已安装更高版本，不要为使用公开包而降级；先核对现有插件版本和兼容性。

### 索引入口

`https://liuanye9-lab.github.io/personal-os-download/dsh/index.json` 只用于支持“添加索引源”的界面。索引中的 Git 来源固定完整提交并携带 `path:/dsh-plugin`，供支持 monorepo 的安装器使用。

### 源码目录命令安装

```sh
./scripts/install-dsh-plugin.sh --profile web --ref main
# 只生成地址，不修改 DSH
./scripts/install-dsh-plugin.sh --ref v0.15.2 --print-spec
```

缺少 `pnpm` 时安装脚本通过 Corepack 创建临时 shim，不要求修改全局 Node.js 配置。

## 回滚与故障证据

- 回滚只能回到 **LayWorkbench 的历史版本**，不能用 PersonalOSCapsule 代替。
- 先备份，再检查配置和数据兼容性；不要假定替换二进制就能恢复全部状态。
- 下载异常时记录 Release 版本、资产名称、SHA256 和实际错误。
- DSH 报“URL 必须指向 Git 仓库或 tarball”时，先检查是否误把 `index.json` 粘进“添加插件”。
- 网站查询失败时，下载按钮回退到 Release 页面，不伪造最新版本或下载成功状态。

## 当前边界

- 仅发布 Apple Silicon ARM64、macOS 13+ 安装包；没有 Intel 或 Windows 安装器。
- 当前为 ad-hoc 签名，尚未接入 Apple Developer ID 与公证。
- 尚未接入签名自动替换框架；更新需要用户确认并手动替换应用。
