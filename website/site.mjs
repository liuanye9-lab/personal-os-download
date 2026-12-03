import { LATEST_RELEASE_URL, loadLatestRelease, pluginSpec, releaseVersion, selectArm64Download, selectChecksum } from './release.mjs'

const byId = id => document.getElementById(id)

async function populateRelease() {
  const status = byId('release-status')
  try {
    const release = await loadLatestRelease()
    const installer = selectArm64Download(release)
    const version = releaseVersion(release)
    if (!installer) throw new Error('No uploaded ARM64 installer')
    const checksum = selectChecksum(release, installer)
    for (const id of ['download-arm64', 'download-card-button']) {
      const link = byId(id)
      link.href = installer.browser_download_url
      link.setAttribute('aria-label', `下载 Personal OS ${version} Apple Silicon ARM64 安装包`)
    }
    byId('download-card-button').textContent = `下载 v${version} · ARM64 DMG`
    byId('version-label').textContent = `v${version} · ${Math.max(1, Math.round(installer.size / 1024 / 1024))} MB · Apple Silicon`
    byId('release-notes').href = release.html_url || LATEST_RELEASE_URL
    byId('checksum-link').href = checksum?.browser_download_url || release.html_url || LATEST_RELEASE_URL
    status.textContent = `最新正式版 v${version} · 已通过 ARM64 架构校验并附带 SHA256`
  } catch {
    status.textContent = '暂时无法读取版本信息；点击按钮可打开 GitHub 发布页手动选择 ARM64 包。'
    byId('version-label').textContent = '请在发布页确认版本与 ARM64 标识'
    byId('download-card-button').textContent = '查看可用发布包'
  }
}

async function populatePluginSpec() {
  const target = byId('dsh-spec')
  try {
    const response = await fetch('./dsh/index.json', { cache: 'no-store' })
    if (!response.ok) throw new Error('Plugin index unavailable')
    const spec = pluginSpec(await response.json())
    if (!spec) throw new Error('Plugin index has no pinned Git source')
    target.textContent = spec
    byId('copy-spec').disabled = false
  } catch {
    target.textContent = '索引尚未发布；可在源码目录运行 ./scripts/install-dsh-plugin.sh --profile web --ref main'
  }
}

for (const button of document.querySelectorAll('[data-copy-target]')) {
  button.addEventListener('click', async () => {
    const text = byId(button.dataset.copyTarget)?.textContent?.trim() || ''
    const status = byId('copy-status')
    if (!text || button.disabled) return
    try {
      await navigator.clipboard.writeText(text)
      status.textContent = '已复制到剪贴板。'
      button.textContent = '已复制'
      setTimeout(() => { button.textContent = '复制' }, 1600)
    } catch {
      status.textContent = '浏览器未允许剪贴板访问，请手动选择文本复制。'
    }
  })
}

void populateRelease()
void populatePluginSpec()
