import test from 'node:test'
import assert from 'node:assert/strict'
import { createReleaseReport, loadRelease, pluginSpec, releaseVersion, selectArm64Download, selectChecksum, selectPluginDownload } from '../release.mjs'

const asset = (name, extra = {}) => ({
  name, state: 'uploaded', browser_download_url: `https://github.com/download/${name}`, ...extra,
})

test('download selects only the uploaded Personal OS ARM64 DMG for the stable release', () => {
  const release = {
    tag_name: 'v1.2.3', draft: false, prerelease: false,
    assets: [asset('PersonalOSCapsule-1.2.3-arm64.dmg'), asset('LayWorkbench-1.2.3-arm64.dmg'), asset('Personal-OS-1.2.3-arm64.dmg'), asset('personal-os-dsh-0.2.1.tgz')],
  }
  assert.equal(releaseVersion(release), '1.2.3')
  assert.equal(selectArm64Download(release).name, 'Personal-OS-1.2.3-arm64.dmg')
})

test('download rejects old products, x64, prerelease, and unfinished assets', () => {
  for (const oldName of ['PersonalOSCapsule-1.2.3-arm64.dmg', 'LayWorkbench-1.2.3-arm64.dmg']) {
    assert.equal(selectArm64Download({ tag_name: 'v1.2.3', assets: [asset(oldName)] }), null)
  }
  const wrong = { tag_name: 'v1.2.3', assets: [asset('Personal-OS-1.2.3-x64.dmg')] }
  assert.equal(selectArm64Download(wrong), null)
  assert.equal(selectArm64Download({ ...wrong, prerelease: true, assets: [asset('Personal-OS-1.2.3-arm64.dmg')] }), null)
  assert.equal(selectArm64Download({ ...wrong, assets: [asset('Personal-OS-1.2.3-arm64.dmg', { state: 'starter' })] }), null)
})

test('checksum must belong to the selected Personal OS installer', () => {
  const release = { tag_name: 'v1.2.3', assets: [asset('Personal-OS-1.2.3-arm64.dmg'), asset('Personal-OS-1.2.3-arm64.dmg.sha256')] }
  const installer = selectArm64Download(release)
  assert.equal(selectChecksum(release, installer).name, 'Personal-OS-1.2.3-arm64.dmg.sha256')
  assert.equal(selectChecksum(release, null), null)
})

test('DSH Add plugin uses the newest uploaded tarball rather than the index URL', () => {
  const release = { assets: [asset('personal-os-dsh-0.2.0.tgz'), asset('personal-os-dsh-0.2.1.tgz')] }
  assert.equal(selectPluginDownload(release).name, 'personal-os-dsh-0.2.1.tgz')
  assert.equal(selectPluginDownload({ assets: [asset('index.json')] }), null)
  assert.equal(selectPluginDownload({ assets: [asset('personal-os-dsh-0.2.1.tgz', { state: 'starter' })] }), null)
})

test('DSH index produces a pinned monorepo Git install spec', () => {
  const commit = 'a'.repeat(40)
  const index = { plugins: [{ name: 'personal-os-dsh', versions: [{ source: {
    type: 'git', url: 'https://github.com/liuanye9-lab/personal-os-download', commit, path: 'dsh-plugin',
  } }] }] }
  assert.equal(pluginSpec(index), `git+https://github.com/liuanye9-lab/personal-os-download.git#${commit}&path:/dsh-plugin`)
  assert.equal(pluginSpec({ plugins: [] }), '')
  assert.equal(pluginSpec({ plugins: [{ name: 'personal-os-dsh', versions: [{ source: { type: 'git', url: 'http://unsafe', commit, path: 'dsh-plugin' } }] }] }), '')
})

test('release report keeps App and DSH on their independent real version lines', () => {
  const release = {
    tag_name: 'v0.15.3', html_url: 'https://github.com/release/v0.15.3', assets: [
      asset('Personal-OS-0.15.3-arm64.dmg', { size: 133 * 1024 * 1024 }),
      asset('Personal-OS-0.15.3-arm64.dmg.sha256'),
      asset('Personal-OS-0.15.3-x64.dmg'),
      asset('personal-os-dsh-0.2.3.tgz'),
      asset('personal-os-dsh-0.2.4.tgz', { size: 769 * 1024 }),
      asset('personal-os-dsh-0.2.4.tgz.sha256'),
    ],
  }
  const report = createReleaseReport(release)
  assert.equal(report.macos.version, '0.15.3')
  assert.equal(report.macos.primary.name, 'Personal-OS-0.15.3-arm64.dmg')
  assert.equal(report.dsh.version, '0.2.4')
  assert.equal(report.dsh.primary.name, 'personal-os-dsh-0.2.4.tgz')
  assert.equal(report.dsh.checksum.name, 'personal-os-dsh-0.2.4.tgz.sha256')
  assert.deepEqual(report.warnings, [])
})

test('release loader degrades honestly without inventing a version or download', async () => {
  const report = await loadRelease(async () => ({ ok: false, status: 503 }))
  assert.equal(report.macos, null)
  assert.equal(report.dsh, null)
  assert.match(report.warnings[0], /503/)
})
