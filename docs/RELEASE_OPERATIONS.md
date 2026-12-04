# Personal OS 发布与更新运维

## 双版本产品与公开通道

Personal OS 在同一共享内核（`src/personal_os/` + `web/`）之上提供两个清晰解耦的交付版本：

1. **Personal OS 独立应用版（`apps/macos/`）**：
   - 应用名称：`Personal OS.app`，应用标识：`com.personalos.app`；
   - 架构：原生 macOS 应用（SwiftUI / AppKit + `WKWebView` 独立主窗口 + DynamicNotchKit 原生灵动胶囊快捷入口）；
   - 运行边界：`PERSONAL_OS_EDITION=standalone`，默认数据目录 `~/.personal-os-standalone`，仅使用直连模型路由，不依赖 DSH。
2. **Personal OS DeepSeek 插件版（`dsh-plugin/`）**：
   - 包名：`personal-os-dsh`，在 DSH 左侧栏嵌入工作台、提供念头暂存囊、只读引用桥接与官方定时任务；
   - 运行边界：`PERSONAL_OS_EDITION=plugin`，默认数据目录 `~/.personal-os-dsh`，使用 DSH 订阅模型路由。

公开分发通道：
- 公开分发仓库：`https://github.com/liuanye9-lab/personal-os-download`
- 下载页：`https://liuanye9-lab.github.io/personal-os-download/`

## 本地构建与验收

在仓库根目录执行：

```sh
./scripts/verify.sh
./scripts/package-macos-arm64.sh
```

发布打包前必须确认：

- `dist/Personal OS.app/Contents/MacOS/PersonalOS` 只含 `arm64`；
- `CFBundleIdentifier` 为 `com.personalos.app`，`CFBundleName` 与 `CFBundleDisplayName` 均为 `Personal OS`；
- 应用包含 `PersonalOS.icns`，ad-hoc 签名通过 `codesign --verify --deep --strict`；
- `swift test --package-path apps/macos` 与全部 Python / Web / DSH / Website 测试全绿；
- `dist/release/` 产出 `Personal-OS-<版本>-arm64.dmg`、`personal-os-dsh-<版本>.tgz`、对应 `.sha256` 与 `release-manifest.json`。

确认无误后发布至公开通道：

```sh
python3 scripts/publish_public_release.py
```

## 安装与更新

### 独立应用版（macOS ARM64）

1. 从下载页下载 `Personal-OS-<版本>-arm64.dmg` 与 `.sha256`。
2. 打开 DMG，将 **Personal OS.app** 拖入 `/Applications`。
3. 推出安装盘后从「应用程序」打开；首次如被系统安全提示拦截，在 Finder 中右键选择「打开」。
4. 升级时正常退出旧版本后替换 `/Applications/Personal OS.app`，个人数据保存在 `~/.personal-os-standalone` 不会被清除。

### DeepSeek (DSH) 插件版

1. 在 DSH 的「插件 → 添加插件」中粘贴 Release 里的 `personal-os-dsh-<版本>.tgz` 完整地址（勿粘入 `dsh/index.json`）。
2. 启用后打开左侧 **Personal OS**。安装包自携后端、工作台页面与锁定依赖；插件自动复用或启动 `127.0.0.1:8765`，首次准备期间持续显示进度，无需手动运行终端命令。
3. 数据位于 `~/.personal-os-dsh`，启动日志位于 `~/.personal-os-dsh/logs/dsh-backend.log`；定时任务 `timing` 严格遵守 DSH selector 契约（`daily` / `cron` + `time_zone`），且发布清单绝不含硬编码个人路径。

## 当前边界

- 独立应用安装包面向 Apple Silicon ARM64、macOS 13+；
- 当前为 ad-hoc 签名，尚未接入 Apple Developer ID 与公证；
- 更新采用「应用内检查更新 + 网页下载 + 人工确认替换」，不做后台静默覆盖。
