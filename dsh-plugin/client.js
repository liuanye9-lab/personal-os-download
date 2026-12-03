window.__ModuleLoader__.load({
  id: 'personal-os-dsh',
  factory: (require) => {
    const React = require('react')
    const h = React.createElement
    const API = 'http://127.0.0.1:8765'
    const PANEL = 'personal-os'
    const referenceTools = new Map([
      ['source', ['list_sources', 'source_id']],
      ['node', ['list_nodes', 'node_id']],
      ['employee', ['employee_context', 'employee_id']],
    ])

    const isDark = () => document.body.hasAttribute('data-ds-dark-theme')

    function PersonalOSIcon(props) {
      const size = (props && props.size) || 18
      return h('span', {
        style: { width: size, height: size, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontFamily: 'Georgia,serif', fontWeight: 700, fontSize: size },
      }, 'P')
    }

    function PersonalOSPanel({ bridge }) {
      const frameRef = React.useRef(null)
      const request = React.useRef(null)
      const [status, setStatus] = React.useState('checking')
      const check = React.useCallback(async () => {
        request.current?.abort()
        const controller = new AbortController()
        request.current = controller
        setStatus('checking')
        const timeout = setTimeout(() => controller.abort(), 3000)
        let ready = false
        try {
          const response = await fetch(`${API}/api/health`, {
            cache: 'no-store', credentials: 'omit', redirect: 'error', signal: controller.signal,
          })
          const data = response.ok ? await response.json() : null
          ready = data?.name === 'Personal OS' && data.mode === 'local' && data.database?.valid === true
        } catch {
          // The local service can be started while this panel remains open.
        } finally {
          clearTimeout(timeout)
          if (request.current === controller) {
            request.current = null
            setStatus(ready ? 'ready' : 'offline')
          }
        }
      }, [])
      React.useEffect(() => {
        void check()
        return () => {
          const controller = request.current
          request.current = null
          controller?.abort()
        }
      }, [check])
      const attachFrame = React.useCallback(frame => {
        if (!frame && bridge.frame === frameRef.current) bridge.frame = null
        frameRef.current = frame
      }, [bridge])
      if (status !== 'ready') {
        return h('section', {
          'aria-busy': status === 'checking',
          style: { minHeight: '320px', height: '100%', display: 'grid', placeItems: 'center', padding: 24 },
        }, h('div', { style: { maxWidth: 360, textAlign: 'center', lineHeight: 1.6 } },
          h('p', { role: 'status', style: { fontWeight: 600 } }, status === 'checking' ? '正在检查本机工作台…' : '本机工作台未连接'),
          status === 'offline' && h(React.Fragment, null,
            h('p', null, '在项目目录运行 ', h('code', null, 'uv run pos serve'), ' 后重试。'),
            h('button', {
              type: 'button', onClick: check,
              style: { font: 'inherit', color: 'inherit', background: 'transparent', border: '1px solid currentColor', borderRadius: 8, padding: '6px 14px', cursor: 'pointer' },
            }, '重试连接'))))
      }
      return h('iframe', {
        ref: attachFrame,
        title: 'Personal OS',
        src: API,
        style: { width: '100%', height: '100%', minHeight: '480px', border: 0, display: 'block', background: isDark() ? '#1E1E1D' : '#FAF9F5' },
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
        fontFamily: 'ui-sans-serif, system-ui, sans-serif', color: '#1E1E1D',
      }
      if (!open) {
        return h('div', { style: shellStyle },
          h('button', {
            type: 'button', onClick: () => { setOpen(true); setStatus('') }, 'aria-label': '打开 Personal OS 念头暂存囊',
            style: { border: '1px solid rgba(30,30,29,.14)', borderRadius: 999, padding: '9px 14px', background: '#FAF9F5', boxShadow: '0 8px 28px rgba(30,30,29,.12)', cursor: 'pointer', fontSize: 12 },
          }, 'P · 念头暂存'))
      }
      return h('div', { style: { ...shellStyle, width: 300, padding: 14, borderRadius: 16, background: '#FAF9F5', border: '1px solid rgba(30,30,29,.14)', boxShadow: '0 16px 48px rgba(30,30,29,.18)' } },
        h('div', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 9 } },
          h('strong', { style: { fontSize: 13 } }, '念头暂存囊'),
          h('button', { type: 'button', onClick: () => setOpen(false), 'aria-label': '收起念头暂存囊', style: { border: 0, background: 'transparent', cursor: 'pointer', fontSize: 18 } }, '×')),
        h('form', { onSubmit: submit },
          h('textarea', {
            value: text, onChange: event => setText(event.target.value), autoFocus: true, rows: 3,
            placeholder: '2 秒记下，不打断当前 DSH 会话',
            'aria-label': '暂存念头内容',
            style: { width: '100%', boxSizing: 'border-box', resize: 'vertical', border: '1px solid #DDD9D0', borderRadius: 10, padding: 10, background: '#fff', color: '#1E1E1D', font: 'inherit', fontSize: 12 },
          }),
          h('div', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginTop: 9 } },
            h('span', { role: 'status', style: { fontSize: 11, color: '#66625B', flex: 1 } }, status || '仅写入本地 Personal OS'),
            h('button', { type: 'submit', disabled: !text.trim() || busy, style: { border: 0, borderRadius: 9, padding: '7px 11px', background: '#1E1E1D', color: '#FAF9F5', cursor: 'pointer', fontSize: 12 } }, busy ? '写入中' : '暂存'))))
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

    function apply(ctx) {
      const bridge = {
        frame: null, frameRevision: 0, sending: false, sessions: null, uiSession: null,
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
    }

    return { apply, inject: ['slots'], __internals: { PersonalOSPanel, PersonalOSIcon, ThoughtOverlay } }
  },
})
