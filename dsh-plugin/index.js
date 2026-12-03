import { existsSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

export const name = 'personal-os-dsh'
export const inject = ['schedule']

const pluginDir = path.dirname(fileURLToPath(import.meta.url))

function resolveProjectRoot(configuredRoot = process.env.PERSONAL_OS_PROJECT_ROOT, localRoot = path.resolve(pluginDir, '..')) {
  return [configuredRoot, localRoot].find(candidate => candidate && (
    existsSync(path.join(candidate, 'pyproject.toml'))
    && existsSync(path.join(candidate, 'src', 'personal_os', 'api.py'))
  )) || null
}

async function ensureOfficialSchedules(ctx) {
  const projectRoot = resolveProjectRoot()
  if (!projectRoot) {
    ctx.logger('personal-os').info('Personal OS schedules are disabled until PERSONAL_OS_PROJECT_ROOT points to an installed runtime.')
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

export async function apply(ctx) {
  // Official DSH Schedule owns persistence, cron timing, sessions and execution traces.
  // No Personal OS scheduler or daemon is started here.
  await ensureOfficialSchedules(ctx)
}

export const __internals = { ensureOfficialSchedules, resolveProjectRoot }
