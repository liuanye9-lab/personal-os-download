import { LATEST_RELEASE_URL, loadRelease } from './release.mjs'

const $ = selector => document.querySelector(selector)
const $$ = selector => Array.from(document.querySelectorAll(selector))
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
const formatBytes = bytes => {
  if (!Number.isFinite(bytes) || bytes <= 0) return ''
  if (bytes >= 1024 * 1024) return `${Math.round(bytes / 1024 / 1024)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

const releasePromise = loadRelease().then(report => {
  const releaseUrl = report.releaseUrl || LATEST_RELEASE_URL
  for (const selector of ['#release-page', '#macos-other', '#dsh-release-page']) $(selector)?.setAttribute('href', releaseUrl)
  const mac = report.macos
  const dsh = report.dsh
  const channel = $('#release-channel-status')
  const channels = [mac?.primary ? `App ${mac.version}` : '', dsh?.primary ? `DSH ${dsh.version}` : ''].filter(Boolean)
  if (channel) {
    channel.textContent = channels.length === 2
      ? `GitHub 正式版 · ${channels.join(' / ')} · 下载渠道已校验`
      : channels.length === 1
        ? `GitHub 正式版 · ${channels[0]} · 另一版本请前往 Release 核对`
        : '发布渠道暂时不可用 · 可前往 GitHub Release'
  }

  const installer = mac?.primary
  const macLink = $('#download-arm64')
  if (installer && macLink) {
    macLink.href = installer.browser_download_url
    macLink.setAttribute('aria-label', `下载 Personal OS ${mac.version} Apple Silicon ARM64 安装包`)
    macLink.querySelector('span').textContent = '下载 DMG ↓'
    $('#version-label').textContent = [`v${mac.version}`, formatBytes(installer.size), 'Apple Silicon · macOS 13+'].filter(Boolean).join(' · ')
    $('#release-status').textContent = mac.checksum ? '最新正式版 · ARM64 安装包 · 附带 SHA256 校验文件' : '最新正式版 · ARM64 安装包 · 请在 Release 核对校验信息'
    if (mac.checksum) $('#checksums-link').href = mac.checksum.browser_download_url
  } else {
    $('#version-label').textContent = 'Apple Silicon · macOS 13+ · 版本请在 Release 核对'
    $('#release-status').textContent = '未读取到已上传的 ARM64 安装包；按钮将打开最新 Release。'
    if (macLink) macLink.querySelector('span').textContent = '查看 Release ↗'
  }

  const plugin = dsh?.primary
  const pluginLink = $('#dsh-package')
  const copyButton = $('#copy-dsh-command')
  if (plugin && pluginLink) {
    pluginLink.href = plugin.browser_download_url
    pluginLink.setAttribute('aria-label', `下载 Personal OS DSH 插件 ${dsh.version}`)
    $('#dsh-version-label').textContent = [`v${dsh.version}`, formatBytes(plugin.size), 'DSH .tgz 插件包'].filter(Boolean).join(' · ')
    $('#dsh-release-status').textContent = dsh.checksum ? '最新插件包 · 附带 SHA256 校验文件' : '最新插件包 · 请在 Release 核对校验信息'
    $('#dsh-command').textContent = plugin.browser_download_url
    if (copyButton) copyButton.disabled = false
  } else {
    $('#dsh-version-label').textContent = 'DSH 插件 · 版本请在 Release 核对'
    $('#dsh-release-status').textContent = '未读取到已上传的插件包；按钮将打开最新 Release。'
    $('#dsh-command').textContent = '暂时无法读取插件包地址，请打开最新 Release 下载 .tgz。'
    if (copyButton) copyButton.disabled = true
  }
  return report
})

let copyReset
$('#copy-dsh-command')?.addEventListener('click', async event => {
  const button = event.currentTarget
  const text = $('#dsh-command')?.textContent?.trim() || ''
  if (button.disabled || !text.startsWith('https://')) return
  try {
    await navigator.clipboard.writeText(text)
    $('#copy-status').textContent = '插件包地址已复制，可粘贴到 DSH「添加插件」。'
    button.textContent = '已复制'
    clearTimeout(copyReset)
    copyReset = setTimeout(() => { button.textContent = '复制' }, 1600)
  } catch {
    $('#copy-status').textContent = '浏览器未允许剪贴板访问，请手动选择地址复制。'
  }
})

const header = $('[data-header]')
const navToggle = $('.nav-toggle')
const mainNav = $('#main-nav')
const closeNav = () => {
  navToggle?.setAttribute('aria-expanded', 'false')
  navToggle?.setAttribute('aria-label', '展开导航')
  mainNav?.classList.remove('is-open')
  header?.classList.remove('nav-open')
}
navToggle?.addEventListener('click', () => {
  const open = navToggle.getAttribute('aria-expanded') !== 'true'
  navToggle.setAttribute('aria-expanded', String(open))
  navToggle.setAttribute('aria-label', open ? '收起导航' : '展开导航')
  mainNav?.classList.toggle('is-open', open)
  header?.classList.toggle('nav-open', open)
})
$$('.main-nav a').forEach(link => link.addEventListener('click', closeNav))
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') { closeNav(); navToggle?.focus() }
})

const flows = {
  discover: {
    image: 'assets/personal-os-feeds.png',
    alt: 'Personal OS 情报源、订阅条目与正文阅读界面',
    caption: 'AI Pulse / Feeds → 来源保留 → 深阅读',
    kicker: 'AI PULSE + UNIVERSAL FEEDS',
    title: '热点发现异常，订阅持续追踪。',
    description: 'AI Pulse 负责聚簇、热榜和日报；通用 Feeds 负责 RSS / Atom、OPML 与 YouTube 频道。两条入口都能把同一篇原文送进笔记，不再复制粘贴。',
    points: ['来源、作者与原文链接完整保留', '已读、正文获取与相关度状态可追踪', '一键进入精读，收藏不再是终点'],
  },
  understand: {
    image: 'assets/personal-os-notes.png',
    alt: 'Personal OS 笔记原文、双语精读、批注与费曼复述界面',
    caption: '原文锚点 → 双语 / 批注 → 费曼复述',
    kicker: 'DEEP READING + EVIDENCE',
    title: '不是更长的摘要，而是更清楚的理解。',
    description: '正文、双语对照、自由批注和费曼复述共享同一份原文。点击锚点回到证据位置，再用人自己的话暴露理解缺口。',
    points: ['段落、时间戳与原文位置可回跳', '批注、下钻与公理进入同一笔记', '模型故障不吞掉已保存的原文与批注'],
  },
  practice: {
    image: 'assets/personal-os-practice.png',
    alt: 'Personal OS 工作流模板、目标确认与运行记录界面',
    caption: '72 小时实践 → 人工反馈 → 可审查工作流',
    kicker: 'PRACTICE + GOVERNED WORKFLOWS',
    title: '把一个理解，变成一次现实验证。',
    description: '从公理写下 72 小时最小实践，到期后由人回填反馈。需要继续执行时，Goal Linter 先检查目标与验收证据，再由人确认派发。',
    points: ['提醒不会自动宣布一条公理有效', '个人 Skill 保留来源、版本与许可元数据', '灵动胶囊始终能回到完整独立工作台'],
  },
}
const flowOrder = Object.keys(flows)
const flowTabs = $$('[data-flow]')
const selectFlow = (name, focus = false) => {
  const flow = flows[name]
  if (!flow) return
  const index = flowOrder.indexOf(name)
  flowTabs.forEach(tab => {
    const selected = tab.dataset.flow === name
    tab.setAttribute('aria-selected', String(selected))
    tab.tabIndex = selected ? 0 : -1
    if (selected && focus) tab.focus()
  })
  const image = $('#flow-image')
  if (image) { image.src = flow.image; image.alt = flow.alt }
  $('#flow-caption').textContent = flow.caption
  $('#flow-kicker').textContent = flow.kicker
  $('#flow-title').textContent = flow.title
  $('#flow-description').textContent = flow.description
  $('#flow-points').innerHTML = flow.points.map(point => `<li>${point}</li>`).join('')
  const panel = $('#flow-panel')
  panel?.classList.remove('is-changing')
  requestAnimationFrame(() => panel?.classList.add('is-changing'))
  const progress = $('#flow-progress-bar')
  if (progress) progress.style.transform = `translateX(${index * 100}%)`
}
flowTabs.forEach((tab, index) => {
  tab.addEventListener('click', () => selectFlow(tab.dataset.flow))
  tab.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
    event.preventDefault()
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? flowOrder.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + flowOrder.length) % flowOrder.length
    selectFlow(flowOrder[next], true)
  })
})

const revealItems = $$('[data-reveal]')
if ('IntersectionObserver' in window && !reducedMotion.matches) {
  const observer = new IntersectionObserver(entries => {
    entries.forEach(entry => {
      if (!entry.isIntersecting) return
      entry.target.classList.add('is-visible')
      observer.unobserve(entry.target)
    })
  }, { rootMargin: '0px 0px -8% 0px', threshold: .08 })
  revealItems.forEach(item => observer.observe(item))
} else {
  revealItems.forEach(item => item.classList.add('is-visible'))
}

let ticking = false
const updateScroll = () => {
  const y = window.scrollY
  header?.classList.toggle('is-scrolled', y > 24)
  if (!reducedMotion.matches) {
    const product = $('#hero-product')
    const backdrop = $('.hero-backdrop')
    if (y < window.innerHeight * 1.2) {
      product?.style.setProperty('--hero-product-shift', `${Math.min(y * .085, 76)}px`)
      backdrop?.style.setProperty('--hero-bg-shift', `${Math.min(y * .04, 34)}px`)
    }
  }
  ticking = false
}
window.addEventListener('scroll', () => {
  if (!ticking) { ticking = true; requestAnimationFrame(updateScroll) }
}, { passive: true })
updateScroll()

$('#current-year').textContent = String(new Date().getFullYear())

export { releasePromise, selectFlow }
