import { spawn } from 'node:child_process'
import { closeSync, existsSync, mkdirSync, openSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { Remote, TypertRemoteService } from '@deepseek-ai/dsh-typert-protocol'

export const name = 'personal-os-dsh'
export const inject = ['schedule']

const pluginDir = path.dirname(fileURLToPath(import.meta.url))
const API = 'http://127.0.0.1:8765'
const SERVICE = 'personalOS'

function resolveProjectRoot(
  configuredRoot = process.env.PERSONAL_OS_PROJECT_ROOT,
  localRoot = path.resolve(pluginDir, '..'),
  additionalRoots = [],
) {
  return [configuredRoot, localRoot, ...additionalRoots].find(candidate => candidate && (
    existsSync(path.join(candidate, 'pyproject.toml'))
    && existsSync(path.join(candidate, 'src', 'personal_os', 'api.py'))
  )) || null
}

function installedProjectRoot(env = process.env) {
  return resolveProjectRoot(env.PERSONAL_OS_PROJECT_ROOT, path.join(pluginDir, 'runtime'), [
    path.resolve(pluginDir, '..'),
    path.join(homedir(), 'Desktop', 'personal os'),
    path.join(homedir(), 'personal os'),
  ])
}

async function ensureOfficialSchedules(ctx) {
  const projectRoot = installedProjectRoot()
  if (!projectRoot) {
    ctx.logger('personal-os').info('Personal OS schedules are disabled until a Personal OS runtime is installed.')
    return []
  }
  const templates = JSON.parse(await readFile(path.join(pluginDir, 'scheduled-tasks.json'), 'utf8'))
  const existing = await ctx.schedule.catalog()
  const titles = new Set(existing.map(item => item.title))
  const created = []
  for (const template of templates) {
    if (titles.has(template.title)) continue
    await ctx.schedule.create({
      title: template.title,
      prompt: template.prompt,
      timing: template.timing,
      target: {
        kind: 'new_once',
        create: { cwd: projectRoot, agentPreset: template.target?.create?.agentPreset || 'personal-os-xiaoye' },
      },
    })
    created.push(template.key)
  }
  if (created.length) ctx.logger('personal-os').info(`Created official DSH schedules: ${created.join(', ')}`)
  return created
}

function healthyPayload(data) {
  return data?.name === 'Personal OS' && data?.mode === 'local' && data?.database?.valid === true
}

function findUv(env = process.env) {
  return [
    env.PERSONAL_OS_UV,
    path.join(homedir(), '.local', 'bin', 'uv'),
    '/opt/homebrew/bin/uv',
    '/usr/local/bin/uv',
  ].find(candidate => candidate && existsSync(candidate)) || null
}

function delay(ms) {
  return new Promise(resolve => setTimeout(resolve, ms))
}

export class LocalPersonalOS {
  constructor(options = {}) {
    this.env = options.env || process.env
    this.fetch = options.fetchImpl || globalThis.fetch
    this.spawn = options.spawnImpl || spawn
    this.projectRoot = options.projectRoot === undefined ? installedProjectRoot(this.env) : options.projectRoot
    this.uv = options.uv === undefined ? findUv(this.env) : options.uv
    this.exists = options.existsImpl || existsSync
    this.starting = null
    this.lastResult = null
    this.child = null
    this.childError = null
  }

  async health() {
    let response
    try {
      response = await this.fetch(`${API}/api/health`, {
        cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(1800),
      })
    } catch {
      return { ready: false, state: 'offline', message: '本机 Personal OS 服务尚未运行' }
    }
    if (!response.ok) return { ready: false, state: 'http', message: `本机服务返回 HTTP ${response.status}` }
    let data
    try {
      data = await response.json()
    } catch {
      return { ready: false, state: 'identity', message: '8765 端口返回了无法识别的响应；未启动其他进程' }
    }
    return healthyPayload(data)
      ? { ready: true, state: 'ready', message: 'Personal OS 已连接' }
      : { ready: false, state: 'identity', message: '8765 端口上的服务不是可用的 Personal OS；未启动其他进程' }
  }

  launch() {
    if (!this.projectRoot) {
      return { ready: false, state: 'runtime-missing', message: '未找到 Personal OS 运行组件；请先安装桌面版或配置 PERSONAL_OS_PROJECT_ROOT' }
    }
    if (!this.uv || !this.exists(this.uv)) {
      return { ready: false, state: 'uv-missing', message: '未找到 uv，无法启动本机 Personal OS 服务' }
    }
    const dataHome = this.env.PERSONAL_OS_HOME || path.join(homedir(), '.personal-os-dsh')
    const logs = path.join(dataHome, 'logs')
    mkdirSync(logs, { recursive: true, mode: 0o700 })
    const logPath = path.join(logs, 'dsh-backend.log')
    const descriptor = openSync(logPath, 'a', 0o600)
    let child
    try {
      child = this.spawn(this.uv, [
        'run', '--directory', this.projectRoot, 'pos', 'serve', '--host', '127.0.0.1', '--port', '8765',
      ], {
        cwd: this.projectRoot,
        detached: true,
        shell: false,
        stdio: ['ignore', descriptor, descriptor],
        env: {
          ...process.env,
          ...this.env,
          PERSONAL_OS_EDITION: 'plugin',
          PERSONAL_OS_HOME: dataHome,
        },
      })
    } finally {
      closeSync(descriptor)
    }
    this.child = child
    this.childError = null
    child.once('error', error => {
      this.childError = error
      if (this.child === child) this.child = null
    })
    child.once('exit', () => {
      if (this.child === child) this.child = null
    })
    child.unref()
    return null
  }

  async waitUntilReady() {
    for (let attempt = 0; attempt < 1200; attempt += 1) {
      const health = await this.health()
      if (health.ready) return health
      if (health.state !== 'offline') return health
      if (this.childError) {
        return { ready: false, state: 'launch-failed', message: `Personal OS 启动失败：${this.childError.message}` }
      }
      if (!this.child && this.starting) {
        return { ready: false, state: 'launch-failed', message: 'Personal OS 启动进程已退出；请查看 ~/.personal-os-dsh/logs/dsh-backend.log' }
      }
      await delay(250)
    }
    return { ready: false, state: 'start-timeout', message: 'Personal OS 准备超时；请查看 ~/.personal-os-dsh/logs/dsh-backend.log 后重试' }
  }

  startingResult() {
    return { ready: false, state: 'starting', message: '正在准备 Personal OS 本机组件；首次安装可能需要几分钟' }
  }

  async connect() {
    const current = await this.health()
    if (current.ready || current.state !== 'offline') return current
    if (this.starting) return this.startingResult()
    if (this.lastResult && !this.lastResult.ready) return this.lastResult
    this.lastResult = null
    const pending = (async () => {
      if (!this.child) {
        try {
          const failure = this.launch()
          if (failure) return failure
        } catch (error) {
          return { ready: false, state: 'launch-failed', message: `Personal OS 启动失败：${error.message}` }
        }
      }
      return this.waitUntilReady()
    })()
    this.starting = pending
    pending.then(result => {
      this.lastResult = result
    }).catch(error => {
      this.lastResult = { ready: false, state: 'launch-failed', message: `Personal OS 启动失败：${error.message}` }
    }).finally(() => {
      if (this.starting === pending) this.starting = null
    })
    return this.startingResult()
  }

  async retry() {
    if (this.starting) return this.startingResult()
    this.lastResult = null
    return this.connect()
  }
}

class PersonalOSService extends TypertRemoteService {
  static inject = ['schedule']

  constructor(ctx) {
    super(ctx, SERVICE)
    this.connector = new LocalPersonalOS()
    this.schedules = ensureOfficialSchedules(ctx).catch(error => {
      ctx.logger('personal-os').error(`Personal OS schedule setup failed: ${error.message}`)
      return []
    })
  }

  async connect() {
    return this.connector.connect()
  }

  async retry() {
    return this.connector.retry()
  }
}

Remote('connect')(PersonalOSService.prototype.connect, {
  name: 'connect', private: false, static: false,
  addInitializer(fn) { fn.call(Object.create(PersonalOSService.prototype)) },
})
Remote('retry')(PersonalOSService.prototype.retry, {
  name: 'retry', private: false, static: false,
  addInitializer(fn) { fn.call(Object.create(PersonalOSService.prototype)) },
})

export const __internals = {
  LocalPersonalOS,
  PersonalOSService,
  ensureOfficialSchedules,
  findUv,
  healthyPayload,
  installedProjectRoot,
  resolveProjectRoot,
}

export default PersonalOSService
