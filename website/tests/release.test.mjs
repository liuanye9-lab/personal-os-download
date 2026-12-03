import test from 'node:test'
import assert from 'node:assert/strict'
import { pluginSpec, releaseVersion, selectArm64Download, selectChecksum } from '../release.mjs'

const asset = (name, extra = {}) => ({
  name, state: 'uploaded', browser_download_url: `https://github.com/download/${name}`, ...extra,
})

test('download selects the uploaded ARM64 DMG for the stable release', () => {
  const release = {
    tag_name: 'v1.2.3', draft: false, prerelease: false,
    assets: [asset('PersonalOSCapsule-1.2.3-arm64.dmg'), asset('personal-os-dsh-0.2.0.tgz')],
  }
  assert.equal(releaseVersion(release), '1.2.3')
  assert.equal(selectArm64Download(release).name, 'PersonalOSCapsule-1.2.3-arm64.dmg')
})

test('download never substitutes an x64, prerelease, or unfinished asset', () => {
  const wrong = { tag_name: 'v1.2.3', assets: [asset('PersonalOSCapsule-1.2.3-x64.dmg')] }
  assert.equal(selectArm64Download(wrong), null)
  assert.equal(selectArm64Download({ ...wrong, prerelease: true, assets: [asset('PersonalOSCapsule-1.2.3-arm64.dmg')] }), null)
  assert.equal(selectArm64Download({ ...wrong, assets: [asset('PersonalOSCapsule-1.2.3-arm64.dmg', { state: 'starter' })] }), null)
})

test('checksum must belong to the selected installer', () => {
  const release = { tag_name: 'v1.2.3', assets: [asset('PersonalOSCapsule-1.2.3-arm64.dmg'), asset('PersonalOSCapsule-1.2.3-arm64.dmg.sha256')] }
  const installer = selectArm64Download(release)
  assert.equal(selectChecksum(release, installer).name, 'PersonalOSCapsule-1.2.3-arm64.dmg.sha256')
  assert.equal(selectChecksum(release, null), null)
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
