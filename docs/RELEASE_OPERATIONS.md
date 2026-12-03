# Personal OS 发布与更新运维

## 通道总览

项目使用一条可追溯的发布链路，并将**私有源码**与**公开分发**分开：

1. `personal-os-v4` 保留私有源码和构建工作流；不会为了开 Pages 而公开私人项目历史。
2. `liuanye9-lab/personal-os-download` 是公开发布仓库，只接收下载站、DSH 插件、公开运维文档和已校验安装包。
3. **公开 GitHub Releases** 是版本与安装包的权威来源，**GitHub Pages** 发布介绍、下载按钮和 DSH 索引。
4. **灵动胶囊菜单 → 检查更新…** 读取公开 Releases，经用户确认后下载 ARM64 DMG。
5. **DSH 插件索引** 使用公开仓库的完整 Git 提交与 `path:/dsh-plugin`，让 DSH 能识别来源并安装固定版本。

下载页：`https://liuanye9-lab.github.io/personal-os-download/`

DSH 索引：`https://liuanye9-lab.github.io/personal-os-download/dsh/index.json`

当前更新采用“检查 + 确认下载 + 替换应用”，**不是后台静默覆盖**。应用不会自行删除旧版本、改写个人数据或中断正在执行的工作。

## 发布一个版本

### 1. 准备版本

- 在 `apps/capsule-macos/Info.plist` 同时递增 `CFBundleShortVersionString` 与 `CFBundleVersion`。
- DSH 插件行为变化时，同步递增 `dsh-plugin/package.json` 的 `version`。
- 应用更新以公开版本号判断先后；同一公开版本号不用于多个不同安装包。
- 确认 `web/dist` 可从当前源码重新构建，不能把本地产物当作唯一来源。

### 2. 本地验收

```sh
./scripts/verify.sh
./scripts/package-macos-arm64.sh
```

打包脚本会验证：

- 可执行文件只含 `arm64`；
- 应用包含后端源码、技能、迁移脚本和已构建工作台；
- `config/providers.json` 等本机配置不会进入应用包；
- DMG 可读、应用 ad-hoc 签名有效；
- DMG 和 DSH `.tgz` 均生成独立 SHA256 文件与 `release-manifest.json`。

### 3. 发布

提交并推送私有源码 `main` 后创建轻量标签（本机目标远端名为 `github`）：

```sh
git tag v0.15.1
git push github main v0.15.1
```

`.github/workflows/release.yml` 会在私有源码仓库重新测试和构建，供发布前复核。随后由维护者执行公开发布：

```sh
./scripts/package-macos-arm64.sh
python3 scripts/publish_public_release.py
```

公开脚本只同步白名单文件，检查 DMG/插件包哈希，向 `personal-os-download` 推送公开提交与同名标签，再上传 Release 资产。已有不同内容的同名资产会拒绝覆盖。公开仓库的 `.github/workflows/pages.yml` 发布下载页和固定提交 DSH 索引；只有公开 Release 与 Pages 均可用后，才能把新版本视为已发布。

## 安装与更新

### 新用户

1. 从下载页取得 `PersonalOSCapsule-<版本>-arm64.dmg` 和对应 `.sha256`。
2. 可选校验：`shasum -a 256 -c PersonalOSCapsule-<版本>-arm64.dmg.sha256`。
3. 打开 DMG，把应用拖入 `/Applications`，再右键选择“打开”。
4. 首次启动需要 `uv`。应用将运行组件复制到 `~/Library/Application Support/Personal OS/runtime/<版本-构建号>`，不会往签名应用包内写 `.venv`。

### 已安装用户

1. 先完成当日备份，并确认没有正在运行的关键工作流。
2. 从菜单选择“检查更新…”，核对版本与发布说明。
3. 下载新 DMG，退出旧应用后替换 `/Applications` 中的应用。
4. 启动后检查本地服务、工作台和 DSH 插件状态。

个人数据仍在 `PERSONAL_OS_HOME`（默认 `~/.personal-os-dsh`），不会因替换应用而被复制或清空。运行组件按版本隔离，旧运行目录仅用于排查，不代表应当长期保留所有历史副本。

## DSH 插件安装与更新

网页索引安装：在 DSH 的“插件 → 发现 → 添加索引源”中添加上述索引 URL。

源码目录命令安装：

```sh
./scripts/install-dsh-plugin.sh --profile web --ref main
# 只生成地址，不修改 DSH
./scripts/install-dsh-plugin.sh --ref v0.15.1 --print-spec
```

安装器会解析分支或标签到完整提交，并生成：

```text
git+https://github.com/liuanye9-lab/personal-os-download.git#<完整提交>&path:/dsh-plugin
```

缺少 `pnpm` 时通过 Corepack 创建临时 shim，不要求修改全局 Node.js 配置。若 Git 安装后的定时任务需要工作目录，设置 `PERSONAL_OS_PROJECT_ROOT` 为已安装运行目录；未设置时插件可加载，但不会创建指向错误目录的定时任务。

## 回滚

1. 不要直接假定新数据库能被旧代码读取；先检查本版本的迁移记录并保留备份。
2. 退出灵动胶囊，停止相关 LaunchAgent 或本地服务。
3. 从对应历史 Release 下载旧 ARM64 DMG 与校验文件。
4. 替换应用并启动旧版本，验证数据库与工作台。
5. 若数据库不兼容，使用升级前备份恢复；不要混用新旧运行目录。

DSH 回滚使用历史固定提交重新安装。若 profile 不支持热重载，需要重启 DSH。

## 日常运维与故障证据

- 数据备份：`uv run pos backup`；默认保留策略由现有维护任务执行。
- 服务诊断：`uv run pos doctor`。
- 诊断包：工作台“设置 → 导出脱敏诊断包”，只导出脱敏元数据。
- 服务保活：`scripts/install-launchagent.sh`。
- 发布失败：先看 GitHub Actions 对应工作流；网站没有 ARM 资产时下载按钮回退到 Releases，不伪造成功状态。
- 更新失败：应用保持当前版本，不自动替换；记录版本、错误与 Release 链接后再处理。

## 当前边界

- 仅发布 Apple Silicon ARM64、macOS 13+ 安装包；没有 Intel 或 Windows 安装器。
- 当前为 ad-hoc 签名，尚未接入 Apple Developer ID 与公证。
- 尚未接入 Sparkle 等签名自动替换框架；更新需要用户确认并手动替换应用。
- 回滚是否涉及数据恢复取决于迁移兼容性，不能仅靠替换旧二进制保证。
