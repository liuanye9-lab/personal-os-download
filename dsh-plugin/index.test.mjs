import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { __internals } from './index.js'

async function runtimeRoot() {
  const root = await mkdtemp(path.join(tmpdir(), 'personal-os-plugin-'))
  await mkdir(path.join(root, 'src', 'personal_os'), { recursive: true })
  await writeFile(path.join(root, 'pyproject.toml'), '[project]\nname = "personal-os"\n')
  await writeFile(path.join(root, 'src', 'personal_os', 'api.py'), '')
  return root
}

test('Git installs do not mistake node_modules for the Personal OS project', async t => {
  const root = await runtimeRoot()
  t.after(() => rm(root, { recursive: true, force: true }))
  assert.equal(__internals.resolveProjectRoot('', '/definitely/missing'), null)
  assert.equal(__internals.resolveProjectRoot(root, '/definitely/missing'), root)
})

test('Schedules use the configured installed runtime as their working directory', async t => {
  const root = await runtimeRoot()
  const previous = process.env.PERSONAL_OS_PROJECT_ROOT
  process.env.PERSONAL_OS_PROJECT_ROOT = root
  t.after(async () => {
    if (previous === undefined) delete process.env.PERSONAL_OS_PROJECT_ROOT
    else process.env.PERSONAL_OS_PROJECT_ROOT = previous
    await rm(root, { recursive: true, force: true })
  })
  const created = []
  const ctx = {
    schedule: {
      catalog: async () => [],
      create: async schedule => { created.push(schedule) },
    },
    logger: () => ({ info: () => {} }),
  }
  const keys = await __internals.ensureOfficialSchedules(ctx)
  assert.ok(keys.length > 0)
  assert.ok(created.every(schedule => schedule.target.create.cwd === root))
})
