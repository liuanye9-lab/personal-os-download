import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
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

test('Schedule templates use the official DSH timing selector contract', async () => {
  const schedules = JSON.parse(await readFile(new URL('./scheduled-tasks.json', import.meta.url), 'utf8'))
  const selectors = {
    after: 'after_seconds', at: 'at', every: 'every_seconds',
    daily: 'daily', weekly: 'weekly', cron: 'cron', rrule: 'rrule',
  }

  assert.equal(schedules.length, 3)
  for (const schedule of schedules) {
    const { timing } = schedule
    const selector = selectors[timing.kind]
    assert.ok(selector, `${schedule.key}: unknown timing kind`)
    assert.deepEqual(
      Object.keys(timing).sort(),
      ['kind', selector].sort(),
      `${schedule.key}: timing must contain exactly kind and its matching selector`,
    )
    if (timing.kind === 'daily') {
      assert.match(timing.daily.time, /^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$/)
      assert.equal(timing.daily.time_zone, 'Asia/Shanghai')
    }
    if (timing.kind === 'cron') {
      assert.equal(typeof timing.cron.expression, 'string')
      assert.equal(timing.cron.expression.split(/\s+/).length, 5)
      assert.equal(timing.cron.time_zone, 'Asia/Shanghai')
    }
  }
})

test('Shipped DSH manifests never hardcode local user paths', async () => {
  const patchText = await readFile(new URL('./cordis.patch.yml', import.meta.url), 'utf8')
  const scheduleText = await readFile(new URL('./scheduled-tasks.json', import.meta.url), 'utf8')
  assert.doesNotMatch(patchText, /\/Users\//)
  assert.doesNotMatch(scheduleText, /\/Users\//)
})

const readyResponse = () => ({
  ok: true,
  json: async () => ({ name: 'Personal OS', mode: 'local', database: { valid: true } }),
})

test('DSH connector reuses a healthy local service without spawning another', async () => {
  let spawned = 0
  const connector = new __internals.LocalPersonalOS({
    fetchImpl: async () => readyResponse(),
    spawnImpl: async () => { spawned += 1 },
  })
  const result = await connector.connect()
  assert.equal(result.ready, true)
  assert.equal(spawned, 0)
})

test('DSH connector starts the installed runtime only after an offline health check', async t => {
  const root = await runtimeRoot()
  t.after(() => rm(root, { recursive: true, force: true }))
  let calls = 0
  const launches = []
  const connector = new __internals.LocalPersonalOS({
    env: { PERSONAL_OS_HOME: path.join(root, 'data') },
    projectRoot: root,
    uv: '/mock/uv',
    existsImpl: () => true,
    fetchImpl: async () => {
      calls += 1
      if (calls === 1) throw new TypeError('fetch failed')
      return readyResponse()
    },
    spawnImpl: (command, args, options) => {
      launches.push({ command, args, options })
      const child = new EventEmitter()
      child.unref = () => {}
      return child
    },
  })
  const initial = await connector.connect()
  assert.equal(initial.state, 'starting')
  assert.ok(connector.starting, 'first-run installation must continue in the background')
  const result = await connector.starting
  assert.equal(result.ready, true)
  const connected = await connector.connect()
  assert.equal(connected.ready, true)
  assert.equal(launches.length, 1)
  assert.equal(launches[0].command, '/mock/uv')
  assert.deepEqual(launches[0].args.slice(0, 4), ['run', '--directory', root, 'pos'])
  assert.equal(launches[0].options.cwd, root)
  assert.equal(launches[0].options.detached, true)
  assert.equal(launches[0].options.shell, false)
  assert.equal(launches[0].options.env.PERSONAL_OS_HOME, path.join(root, 'data'))
})

test('DSH connector never launches over an unrelated service on port 8765', async () => {
  let spawned = 0
  const connector = new __internals.LocalPersonalOS({
    projectRoot: '/unused',
    fetchImpl: async () => ({ ok: true, json: async () => ({ name: 'another-service' }) }),
    spawnImpl: () => { spawned += 1 },
  })
  const result = await connector.connect()
  assert.equal(result.ready, false)
  assert.equal(result.state, 'identity')
  assert.equal(spawned, 0)
})

test('DSH connector reports a missing runtime instead of looping retries', async () => {
  let spawned = 0
  const connector = new __internals.LocalPersonalOS({
    projectRoot: null,
    fetchImpl: async () => { throw new TypeError('fetch failed') },
    spawnImpl: () => { spawned += 1 },
  })
  const initial = await connector.connect()
  assert.equal(initial.state, 'starting')
  const result = await connector.starting
  assert.equal(result.ready, false)
  assert.equal(result.state, 'runtime-missing')
  const repeated = await connector.connect()
  assert.equal(repeated.state, 'runtime-missing')
  assert.equal(spawned, 0)
})
