export const REPOSITORY_URL = 'https://github.com/liuanye9-lab/personal-os-download'
export const LATEST_RELEASE_API = `${REPOSITORY_URL.replace('github.com', 'api.github.com/repos')}/releases/latest`
export const LATEST_RELEASE_URL = `${REPOSITORY_URL}/releases/latest`

function validAsset(asset) {
  return asset?.state === 'uploaded' && typeof asset.name === 'string'
    && typeof asset.browser_download_url === 'string'
    && asset.browser_download_url.startsWith('https://')
}

export function releaseVersion(release) {
  if (release?.draft || release?.prerelease || typeof release?.tag_name !== 'string') return ''
  return release.tag_name.replace(/^v/, '')
}

export function selectArm64Download(release) {
  const version = releaseVersion(release)
  if (!version || !Array.isArray(release.assets)) return null
  const expected = `Personal-OS-${version}-arm64.dmg`
  return release.assets.find(asset => validAsset(asset) && asset.name === expected) ?? null
}

export function selectChecksum(release, installer) {
  if (!installer || !Array.isArray(release.assets)) return null
  return release.assets.find(asset => validAsset(asset) && asset.name === `${installer.name}.sha256`) ?? null
}

export function selectPluginDownload(release) {
  if (!Array.isArray(release?.assets)) return null
  return release.assets
    .filter(asset => validAsset(asset) && /^personal-os-dsh-\d+\.\d+\.\d+\.tgz$/.test(asset.name))
    .sort((a, b) => b.name.localeCompare(a.name, undefined, { numeric: true }))[0] ?? null
}

export function pluginSpec(index) {
  const plugin = index?.plugins?.find(candidate => candidate?.name === 'personal-os-dsh')
  const version = plugin?.versions?.find(candidate => candidate?.source?.type === 'git')
  const source = version?.source
  if (!source || typeof source.url !== 'string' || !source.url.startsWith('https://')
      || !/^[0-9a-f]{40}$/i.test(source.commit) || source.path !== 'dsh-plugin') return ''
  const repository = source.url.replace(/\.git$/, '')
  return `git+${repository}.git#${source.commit}&path:/dsh-plugin`
}

export async function loadLatestRelease(fetcher = fetch) {
  const response = await fetcher(LATEST_RELEASE_API, {
    headers: { Accept: 'application/vnd.github+json' },
    cache: 'no-store',
  })
  if (!response.ok) throw new Error(`GitHub Release query failed: ${response.status}`)
  return response.json()
}

export function createReleaseReport(release) {
  const version = releaseVersion(release)
  const releaseUrl = release?.html_url || LATEST_RELEASE_URL
  const installer = version ? selectArm64Download(release) : null
  const plugin = version ? selectPluginDownload(release) : null
  const warnings = []
  if (!version) warnings.push('未读取到正式 Release 版本')
  if (version && !installer) warnings.push('正式 Release 中未找到已上传的 ARM64 安装包')
  if (version && !plugin) warnings.push('正式 Release 中未找到已上传的 DSH 插件包')
  return {
    macos: { version, primary: installer, checksum: selectChecksum(release, installer), releaseUrl },
    dsh: {
      version: plugin?.name.match(/^personal-os-dsh-(\d+\.\d+\.\d+)\.tgz$/)?.[1] || '',
      primary: plugin,
      checksum: selectChecksum(release, plugin),
      releaseUrl,
    },
    releaseUrl,
    warnings,
  }
}

export async function loadRelease(fetcher = fetch) {
  try {
    return createReleaseReport(await loadLatestRelease(fetcher))
  } catch (error) {
    return {
      macos: null,
      dsh: null,
      releaseUrl: LATEST_RELEASE_URL,
      warnings: [error instanceof Error ? error.message : '发布渠道暂时不可用'],
    }
  }
}
