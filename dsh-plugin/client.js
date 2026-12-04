window.__ModuleLoader__.load({
  id: 'personal-os-dsh',
  factory: (require) => {
    const React = require('react')
    const h = React.createElement
    const API = 'http://127.0.0.1:8765'
    const PANEL = 'personal-os'
    const REMOTE = {
      package: 'personal-os-dsh',
      descriptors: [{
        id: 'personal-os-dsh#personalOS/connect',
        service: 'personalOS', namespace: 'personalOS', method: 'connect',
        invocation: { kind: 'direct' }, parameters: [], result: { mode: 'src-json' },
        cancellation: { parameter: 'signal' },
      }, {
        id: 'personal-os-dsh#personalOS/retry',
        service: 'personalOS', namespace: 'personalOS', method: 'retry',
        invocation: { kind: 'direct' }, parameters: [], result: { mode: 'src-json' },
        cancellation: { parameter: 'signal' },
      }],
    }
    const referenceTools = new Map([
      ['source', ['list_sources', 'source_id']],
      ['node', ['list_nodes', 'node_id']],
      ['employee', ['employee_context', 'employee_id']],
    ])

    const isDark = () => document.body.hasAttribute('data-ds-dark-theme')

    async function remoteValue(invoke) {
      const outcome = await invoke()
      if (outcome?.ok === false) {
        throw new Error(outcome.error?.message || 'Personal OS 连接失败')
      }
      if (outcome?.ok !== true || !outcome.value || typeof outcome.value !== 'object') {
        throw new Error('DSH 本地连接桥接返回格式无效')
      }
      return outcome.value
    }

    function PersonalOSIcon(props) {
      const size = (props && props.size) || 18
      return h('span', {
        style: { width: size, height: size, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontFamily: 'Georgia,serif', fontWeight: 700, fontSize: size },
      }, 'P')
    }

    function PersonalOSPanel({ bridge }) {
      const frameRef = React.useRef(null)
      const request = React.useRef(0)
      const [status, setStatus] = React.useState('checking')
      const [message, setMessage] = React.useState('')
      const check = React.useCallback(async (manual = false) => {
        const revision = ++request.current
        setStatus('checking')
        if (manual) setMessage('')
        try {
          const result = await (manual && bridge.retry ? bridge.retry() : bridge.connect())
          if (request.current !== revision) return result
          if (result?.state === 'starting') {
            setStatus('checking')
            setMessage(result.message || '正在准备本机组件')
          } else {
            setStatus(result?.ready === true ? 'ready' : 'offline')
            setMessage(result?.message || '本机 Personal OS 尚未连接')
          }
          return result
        } catch (error) {
          if (request.current === revision) {
            setStatus('offline')
            setMessage(error?.message || 'DSH 本地连接桥接不可用')
          }
          return { ready: false, state: 'error' }
        }
      }, [bridge])
      React.useEffect(() => {
        let cancelled = false
        let timer = null
        const poll = async () => {
          const result = await check()
          if (!cancelled && result?.state === 'starting') timer = setTimeout(poll, 2000)
        }
        void poll()
        return () => {
          cancelled = true
          if (timer) clearTimeout(timer)
          request.current += 1
        }
      }, [check])
      const attachFrame = React.useCallback(frame => {
        if (!frame && bridge.frame === frameRef.current) bridge.frame = null
        frameRef.current = frame
      }, [bridge])
      if (status !== 'ready') {
        const dark = isDark()
        return h('section', {
          'aria-busy': status === 'checking',
          style: {
            minHeight: '320px', height: '100%', display: 'grid', placeItems: 'center', padding: 28,
            background: dark ? '#131316' : '#FCFCFD', color: dark ? '#F5F5F7' : '#1D1D1F',
            fontFamily: '-apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", sans-serif',
          },
        }, h('div', {
          style: {
            maxWidth: 400, textAlign: 'center', lineHeight: 1.65, padding: 28, borderRadius: 16,
            background: dark ? '#1B1B1F' : '#FFFFFF',
            border: `1px solid ${dark ? 'rgba(255,255,255,0.09)' : 'rgba(29,29,31,0.09)'}`,
          },
        },
          h('div', {
            style: {
              width: 36, height: 36, margin: '0 auto 14px', borderRadius: 10, display: 'grid', placeItems: 'center',
              background: dark ? 'rgba(120,215,174,0.14)' : 'rgba(35,122,87,0.10)',
              color: dark ? '#78D7AE' : '#237A57', fontFamily: 'Georgia, serif', fontWeight: 700, fontSize: 18,
            },
          }, 'P'),
          h('p', { role: 'status', style: { fontWeight: 600, fontSize: 15, margin: '0 0 8px' } },
            status === 'checking' ? '正在连接并启动本机 Personal OS…' : 'Personal OS 尚未连接'),
          message && h('p', { style: { fontSize: 13, color: dark ? '#A5A5AD' : '#64646B', margin: '0 0 18px' } }, message),
          status === 'offline' && h('button', {
            type: 'button', onClick: () => { void check(true) },
            style: {
              font: 'inherit', fontSize: 13, fontWeight: 600,
              color: dark ? '#131316' : '#FFFFFF',
              background: dark ? '#78D7AE' : '#237A57',
              border: 0, borderRadius: 10, padding: '8px 18px', cursor: 'pointer',
            },
          }, '重试连接')))
      }
      return h('iframe', {
        ref: attachFrame,
        title: 'Personal OS',
        src: API,
        style: { width: '100%', height: '100%', minHeight: '480px', border: 0, display: 'block', background: isDark() ? '#131316' : '#FCFCFD' },
        allow: "clipboard-read; clipboard-write; fullscreen; microphone 'src'",
        onError: () => setStatus('offline'),
        onLoad: event => {
          if (event.currentTarget !== frameRef.current) return
          bridge.frame = event.currentTarget
          bridge.frameRevision += 1
          bridge.postTheme()
        },
      })
    }

    function ThoughtOverlay(props) {
      const [open, setOpen] = React.useState(false)
      const [text, setText] = React.useState('')
      const [status, setStatus] = React.useState('')
      const [busy, setBusy] = React.useState(false)
      const activePanel = props.usePanelInfo ? props.usePanelInfo(info => info.activePanelId) : null
      if (activePanel === PANEL) return null
      const dark = isDark()
      const palette = dark
        ? { bg: '#1B1B1F', input: '#131316', border: 'rgba(255,255,255,0.12)', ink: '#F5F5F7', muted: '#A5A5AD', accent: '#78D7AE', accentInk: '#131316' }
        : { bg: '#FCFCFD', input: '#FFFFFF', border: 'rgba(29,29,31,0.12)', ink: '#1D1D1F', muted: '#64646B', accent: '#237A57', accentInk: '#FFFFFF' }
      const submit = async event => {
        event.preventDefault()
        if (!text.trim() || busy) return
        setBusy(true)
        setStatus('正在写入本地…')
        try {
          const response = await fetch(`${API}/api/thoughts`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ content: text.trim() }),
          })
          const data = await response.json().catch(() => ({}))
          if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`)
          setText('')
          setStatus('已暂存，未切换会话')
        } catch (error) {
          setStatus(`暂存失败：${error.message}`)
        } finally {
          setBusy(false)
        }
      }
      const shellStyle = {
        position: 'absolute', right: 22, bottom: 22, zIndex: 30,
        fontFamily: '-apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", sans-serif',
        color: palette.ink,
      }
      if (!open) {
        return h('div', { style: shellStyle },
          h('button', {
            type: 'button', onClick: () => { setOpen(true); setStatus('') }, 'aria-label': '打开 Personal OS 念头暂存囊',
            style: {
              border: `1px solid ${palette.border}`, borderRadius: 999, padding: '8px 14px',
              background: palette.bg, color: palette.ink, boxShadow: '0 8px 24px rgba(0,0,0,.16)',
              cursor: 'pointer', fontSize: 12, fontWeight: 500, display: 'inline-flex', alignItems: 'center', gap: 7,
            },
          },
          h('span', { style: { width: 7, height: 7, borderRadius: 999, background: palette.accent, display: 'inline-block' } }),
          'Personal OS · 念头暂存'))
      }
      return h('div', {
        style: {
          ...shellStyle, width: 312, padding: 14, borderRadius: 16,
          background: palette.bg, border: `1px solid ${palette.border}`, boxShadow: '0 16px 48px rgba(0,0,0,.24)',
        },
      },
        h('div', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 } },
          h('strong', { style: { fontSize: 13 } }, '念头暂存'),
          h('button', { type: 'button', onClick: () => setOpen(false), 'aria-label': '收起念头暂存囊', style: { border: 0, background: 'transparent', color: palette.muted, cursor: 'pointer', fontSize: 18, lineHeight: 1 } }, '×')),
        h('form', { onSubmit: submit },
          h('textarea', {
            value: text, onChange: event => setText(event.target.value), autoFocus: true, rows: 3,
            placeholder: '2 秒记下，不打断当前 DSH 会话',
            'aria-label': '暂存念头内容',
            style: {
              width: '100%', boxSizing: 'border-box', resize: 'vertical',
              border: `1px solid ${palette.border}`, borderRadius: 10, padding: 10,
              background: palette.input, color: palette.ink, font: 'inherit', fontSize: 12.5,
            },
          }),
          h('div', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginTop: 10 } },
            h('span', { role: 'status', style: { fontSize: 11, color: palette.muted, flex: 1 } }, status || '仅写入本地 Personal OS'),
            h('button', {
              type: 'submit', disabled: !text.trim() || busy,
              style: {
                border: 0, borderRadius: 9, padding: '7px 13px',
                background: palette.accent, color: palette.accentInk, cursor: 'pointer', fontSize: 12, fontWeight: 600,
              },
            }, busy ? '写入中' : '暂存'))))
    }

    function referenceDraft(reference) {
      const lookup = referenceTools.get(reference?.kind)
      if (!lookup) throw new Error('不支持的引用类型')
      const id = reference.id
      if (typeof id !== 'string' || id.length < 1 || id.length > 128 || /[^A-Za-z0-9:_-]/.test(id)) {
        throw new Error('引用 ID 格式无效')
      }
      const [tool, key] = lookup
      return [
        '[Personal OS 只读引用]',
        `请调用 personal-os-mcp 的 ${tool}(${JSON.stringify({ [key]: id })}) 读取这条记录。`,
        '如果结果为空，请告知记录不存在或不可用。请保留此 ID 限制。',
        '仅用于阅读、分析与讨论，人工确认仍由本人完成。',
      ].join('\n')
    }

    function waitForDraft(input, draft) {
      let unsubscribe
      let timeout
      return new Promise((resolve, reject) => {
        const check = () => {
          if (input.getSnapshot().draft === draft) resolve()
        }
        unsubscribe = input.subscribe(check)
        timeout = setTimeout(() => reject(new Error('DSH 输入框未确认接收引用，请重试')), 1200)
        check()
      }).finally(() => {
        clearTimeout(timeout)
        unsubscribe?.()
      })
    }

    async function submitReference(bridge, draft) {
      const { frame, frameRevision, sessions, uiSession } = bridge
      if (!sessions || !uiSession) throw new Error('DSH 会话服务尚未就绪')
      const current = uiSession.current
      const sessionId = current?.value?.key
      if (typeof sessionId !== 'string' || !sessionId) throw new Error('请先打开一个 DSH 会话，再发送引用')
      if (typeof current.subscribe !== 'function') throw new Error('当前 DSH 版本不支持原生会话桥接')

      let switched = false
      const stop = current.subscribe(() => {
        if (current.value?.key !== sessionId) switched = true
      })
      const requireOriginalTarget = () => {
        if (switched || bridge.sessions !== sessions || bridge.uiSession !== uiSession
            || uiSession.current !== current || current.value?.key !== sessionId) {
          throw new Error('当前 DSH 会话已切换，本次引用未发送')
        }
        if (bridge.frame !== frame || bridge.frameRevision !== frameRevision) {
          throw new Error('工作台页面已变化，本次引用未发送')
        }
      }
      let retained
      try {
        requireOriginalTarget()
        retained = sessions.retain(sessionId, { source: 'personal-os-dsh' })
        const binding = uiSession.bindingSource(retained).value
        const input = binding?.hooks?.input
        const actions = binding?.props?.inputActions
        if (!input || !actions || typeof input.getSnapshot !== 'function' || typeof input.subscribe !== 'function'
            || typeof actions.setDraft !== 'function' || typeof actions.submit !== 'function') {
          throw new Error('当前 DSH 版本不支持原生会话桥接')
        }
        const state = input.getSnapshot()
        if (state.phase !== 'plain') throw new Error('当前 DSH 会话正忙，请等待它空闲后再发送')
        if (state.attachmentIds?.length) throw new Error('DSH 输入框已有附件，本次引用未发送')
        if (state.draft.trim()) throw new Error('DSH 输入框已有草稿，本次引用未发送')

        requireOriginalTarget()
        actions.setDraft(draft)
        let submitting = false
        try {
          if (input.getSnapshot().draft !== draft) {
            try { await waitForDraft(input, draft) } catch (error) {
              requireOriginalTarget()
              throw error
            }
          }
          requireOriginalTarget()
          const latest = input.getSnapshot()
          if (latest.phase !== 'plain' || latest.draft !== draft || latest.attachmentIds?.length) {
            throw new Error('DSH 输入框状态已变化，本次引用未发送')
          }
          submitting = true
          await actions.submit()
        } finally {
          const latest = input.getSnapshot()
          if (!submitting && latest.phase === 'plain' && latest.draft === draft && !latest.attachmentIds?.length) actions.setDraft('')
        }
      } finally {
        stop()
        retained?.release()
      }
    }

    async function apply(ctx) {
      await ctx.remote.$mount(REMOTE)
      ctx.inject(['remote.personalOS'], ctx => {
        const bridge = {
          frame: null, frameRevision: 0, sending: false, sessions: null, uiSession: null,
          connect: () => remoteValue(() => ctx.remote.personalOS.connect()),
          retry: () => remoteValue(() => ctx.remote.personalOS.retry()),
          postTheme() {
            if (!this.frame?.contentWindow) return
            this.frame.contentWindow.postMessage({ type: 'personal-os:theme', dark: isDark() }, API)
          },
        }

        ctx.inject(['sessions', 'uiSession'], sessionCtx => {
          bridge.sessions = sessionCtx.sessions
          bridge.uiSession = sessionCtx.uiSession
          return () => {
            if (bridge.sessions === sessionCtx.sessions && bridge.uiSession === sessionCtx.uiSession) {
              bridge.sessions = null
              bridge.uiSession = null
            }
          }
        })

        const acknowledge = (target, requestId, ok, message) => {
          target.postMessage({ type: 'personal-os:dsh-bridge-result', requestId, ok, message }, API)
        }
        const onMessage = async event => {
          if (event.origin !== API || !bridge.frame || event.source !== bridge.frame.contentWindow) return
          const data = event.data
          if (!data || data.type !== 'personal-os:send-to-dsh') return
          const requestId = data.requestId
          if (typeof requestId !== 'string' || !requestId || requestId.length > 128) return
          if (bridge.sending) {
            acknowledge(event.source, requestId, false, '正在发送另一条引用，请稍后重试')
            return
          }
          bridge.sending = true
          try {
            await submitReference(bridge, referenceDraft(data.reference))
            acknowledge(event.source, requestId, true, '只读引用已提交到当前 DSH 会话')
          } catch (error) {
            acknowledge(event.source, requestId, false, error?.message || '发送失败')
          } finally {
            bridge.sending = false
          }
        }
        window.addEventListener('message', onMessage)
        const observer = new MutationObserver(() => bridge.postTheme())
        observer.observe(document.body, { attributes: true, attributeFilter: ['data-ds-dark-theme'] })
        ctx.effect(() => () => {
          window.removeEventListener('message', onMessage)
          observer.disconnect()
        })

        ctx.slots.inject('main', () => ctx.slots.register({ name: 'main', key: PANEL }, () => h(PersonalOSPanel, { bridge })))
        ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
          name: 'sidebar.panellist', id: PANEL, order: 7, label: () => 'Personal OS',
        }, PersonalOSIcon))
        ctx.slots.inject('shell.overlay', () => ctx.slots.register({ name: 'shell.overlay', id: 'personal-os-thoughts' }, ThoughtOverlay))
      })
    }

    return { apply, inject: ['slots', 'remote'], __internals: { PersonalOSPanel, PersonalOSIcon, ThoughtOverlay } }
  },
})
