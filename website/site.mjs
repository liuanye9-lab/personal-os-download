import { LATEST_RELEASE_URL, loadLatestRelease, releaseVersion, selectArm64Download, selectChecksum, selectPluginDownload } from './release.mjs'

const byId = id => document.getElementById(id)

function showReleaseError() {
  byId('release-status').textContent = '暂时无法读取版本信息；可通过下载按钮打开 GitHub 发布页。'
  byId('version-label').textContent = 'Apple Silicon · macOS 13+'
  byId('download-card-button').textContent = '查看可用发布包'
  byId('dsh-spec').textContent = '暂时无法读取插件地址，请打开发布页下载 personal-os-dsh.tgz。'
}

function populateRelease(release) {
  const installer = selectArm64Download(release)
  const version = releaseVersion(release)
  if (!installer) throw new Error('No uploaded Personal OS ARM64 installer')
  const checksum = selectChecksum(release, installer)
  for (const id of ['download-arm64', 'download-card-button']) {
    const link = byId(id)
    link.href = installer.browser_download_url
    link.setAttribute('aria-label', `下载 Personal OS ${version} Apple Silicon ARM64 安装包`)
  }
  byId('download-card-button').textContent = `下载 v${version}`
  byId('version-label').textContent = `v${version} · ${Math.max(1, Math.round(installer.size / 1024 / 1024))} MB · Apple Silicon`
  byId('release-notes').href = release.html_url || LATEST_RELEASE_URL
  byId('checksum-link').href = checksum?.browser_download_url || release.html_url || LATEST_RELEASE_URL
  byId('release-status').textContent = '最新正式版 · ARM64 安装包 · 附带 SHA256 校验文件'

  const plugin = selectPluginDownload(release)
  if (plugin) {
    byId('dsh-spec').textContent = plugin.browser_download_url
    byId('copy-spec').disabled = false
  } else {
    byId('dsh-spec').textContent = '此 Release 暂未提供插件包，请打开发布页确认。'
  }
}

for (const button of document.querySelectorAll('[data-copy-target]')) {
  button.addEventListener('click', async () => {
    const text = byId(button.dataset.copyTarget)?.textContent?.trim() || ''
    const status = byId('copy-status')
    if (!text || button.disabled) return
    try {
      await navigator.clipboard.writeText(text)
      status.textContent = '插件地址已复制。'
      button.textContent = '已复制'
      setTimeout(() => { button.textContent = '复制' }, 1600)
    } catch {
      status.textContent = '浏览器未允许剪贴板访问，请手动选择地址复制。'
    }
  })
}

async function initialize() {
  try {
    populateRelease(await loadLatestRelease())
  } catch {
    showReleaseError()
  }
}

void initialize()
