import { useCallback, useEffect, useRef, useState } from 'react'
import Graph, { COLORS } from './Graph.jsx'
import Scene from './Scene.jsx'
import Settings from './Settings.jsx'

const token = new URLSearchParams(location.hash.slice(1)).get('token') || ''

function beep(level) {
  const ctx = (beep.ctx ||= new AudioContext())
  const notes = { info: [660], warning: [520, 420], critical: [880, 620, 880, 620] }[level] || [660]
  notes.forEach((freq, i) => {
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    const at = ctx.currentTime + i * 0.16
    osc.frequency.value = freq
    osc.type = level === 'critical' ? 'square' : 'sine'
    gain.gain.setValueAtTime(0.08, at)
    gain.gain.exponentialRampToValueAtTime(0.001, at + 0.14)
    osc.connect(gain).connect(ctx.destination)
    osc.start(at)
    osc.stop(at + 0.15)
  })
}

function Typewriter({ text }) {
  const [shown, setShown] = useState(0)
  useEffect(() => {
    if (shown >= text.length) return undefined
    const timer = setTimeout(() => setShown((n) => n + Math.max(1, Math.ceil((text.length - n) / 60))), 16)
    return () => clearTimeout(timer)
  }, [shown, text])
  return <span>{text.slice(0, shown)}{shown < text.length && <b className="caret">▋</b>}</span>
}

function Waveform({ live }) {
  const ref = useRef(null)
  useEffect(() => {
    const canvas = ref.current
    const g = canvas.getContext('2d')
    const history = new Array(90).fill(0)
    let frame
    let tick = 0
    const draw = () => {
      frame = requestAnimationFrame(draw)
      if (tick++ % 3) return
      const listening = live.current.state === 'listening'
      history.push(live.current.level)
      history.shift()
      g.clearRect(0, 0, canvas.width, canvas.height)
      g.fillStyle = listening ? '#7dff9a' : '#39d5ff'
      history.forEach((v, i) => {
        const h = Math.max(2, v * canvas.height)
        g.globalAlpha = listening ? 1 : 0.45
        g.fillRect(i * 6, (canvas.height - h) / 2, 3, h)
      })
    }
    draw()
    return () => cancelAnimationFrame(frame)
  }, [live])
  return <canvas ref={ref} width="540" height="46" className="wave" aria-label="Microphone level" />
}

function Bar({ label, value, unit = '%', warn = 85 }) {
  return (
    <div className="bar">
      <span>{label}</span>
      <i><b style={{ width: `${Math.min(100, value)}%` }} className={value >= warn ? 'hot' : ''} /></i>
      <em>{Math.round(value)}{unit}</em>
    </div>
  )
}

function Panel({ title, children, className = '', action }) {
  return (
    <section className={`panel ${className}`} aria-label={title}>
      <h2>{title}{action}</h2>
      {children}
    </section>
  )
}

export default function App() {
  const [connected, setConnected] = useState(false)
  const [agents, setAgents] = useState([])
  const [stats, setStats] = useState(null)
  const [voice, setVoice] = useState('off')
  const [chat, setChat] = useState([])
  const [task, setTask] = useState('')
  const [audit, setAudit] = useState([])
  const [usage, setUsage] = useState([])
  const [confirm, setConfirm] = useState(null)
  const [toasts, setToasts] = useState([])
  const [flash, setFlash] = useState(0)
  const [halted, setHalted] = useState(false)
  const [graph, setGraph] = useState({ nodes: [], edges: [] })
  const [node, setNode] = useState(null)
  const [wide, setWide] = useState(false)
  const [settings, setSettings] = useState(null)
  const [keyResult, setKeyResult] = useState(null)
  const [showSettings, setShowSettings] = useState(false)
  const [input, setInput] = useState('')
  const live = useRef({ level: 0, state: 'off', busy: false, halted: false })
  const socket = useRef(null)
  const sounds = useRef(true)

  live.current.state = voice
  live.current.halted = halted
  live.current.busy = agents.some((a) => a.busy && !['guard', 'orchestrator'].includes(a.name)) || Boolean(task)
  sounds.current = settings?.config.ui.sounds ?? true

  const send = useCallback((type, data = {}) => {
    if (socket.current?.readyState === 1) socket.current.send(JSON.stringify({ type, data }))
  }, [])

  const toast = useCallback((alert) => {
    const id = Math.random().toString(36).slice(2)
    setToasts((list) => [...list.slice(-3), { ...alert, id }])
    if (sounds.current) beep(alert.level)
    if (alert.level === 'critical') setFlash((n) => n + 1)
    setTimeout(() => setToasts((list) => list.filter((t) => t.id !== id)), alert.level === 'critical' ? 15000 : 7000)
  }, [])

  useEffect(() => {
    let closed = false
    let retry
    let graphTimer
    const say = (turn, update) => setChat((list) => {
      const at = list.findIndex((m) => m.turn === turn && m.role === 'jarvis')
      const old = at < 0 ? { turn, role: 'jarvis', text: '' } : list[at]
      const next = at < 0 ? [...list, update(old)] : list.map((m, i) => (i === at ? update(old) : m))
      return next.slice(-12)
    })
    const handlers = {
      hello: (d) => {
        setAgents(d.agents)
        setHalted(d.halted)
        setVoice(d.voice_state)
        setAudit(d.audit)
        setUsage(d.usage)
        setSettings(d.settings)
        send('get_graph')
      },
      settings: setSettings,
      key_result: setKeyResult,
      stats: setStats,
      agent_status: (d) => setAgents((list) => list.map((a) => (a.name === d.name ? { ...a, busy: d.busy, action: d.action } : a))),
      audio_level: (d) => { live.current.level = d.level },
      voice_state: (d) => {
        setVoice(d.state)
        if (d.state !== 'listening') live.current.level = 0
      },
      user: (d) => setChat((list) => [...list, { turn: d.turn, role: 'you', text: d.text }].slice(-12)),
      token: (d) => say(d.turn, (m) => ({ ...m, text: m.text + d.text })),
      reply: (d) => say(d.turn === 'ui' ? `ui${Date.now()}` : d.turn, (m) => ({ ...m, text: d.text })),
      task: (d) => setTask(d.text),
      audit: (d) => setAudit((list) => [d, ...list].slice(0, 100)),
      usage: () => send('get_usage'),
      usage_totals: setUsage,
      confirm: (d) => {
        setConfirm({ ...d, until: Date.now() + d.timeout * 1000 })
        if (sounds.current) beep('warning')
      },
      confirm_done: () => setConfirm(null),
      alert: toast,
      error: (d) => toast({ level: 'warning', title: 'Problem', message: d.message }),
      halted: (d) => setHalted(d.halted),
      graph: (d) => { setGraph(d); setNode(null) },
      memory_changed: () => {
        clearTimeout(graphTimer)
        graphTimer = setTimeout(() => send('get_graph'), 600)
      },
    }
    const connect = () => {
      const ws = new WebSocket(`ws://${location.host}/ws?token=${encodeURIComponent(token)}`)
      socket.current = ws
      ws.onopen = () => setConnected(true)
      ws.onmessage = (event) => {
        const { type, data } = JSON.parse(event.data)
        handlers[type]?.(data)
      }
      ws.onclose = () => {
        setConnected(false)
        if (!closed) retry = setTimeout(connect, 2000)
      }
    }
    connect()
    return () => {
      closed = true
      clearTimeout(retry)
      clearTimeout(graphTimer)
      socket.current?.close()
    }
  }, [send, toast])

  const submit = (e) => {
    e.preventDefault()
    if (input.trim()) send('command', { text: input })
    setInput('')
  }
  const disk = stats ? Object.entries(stats.disks) : []
  const performanceMode = settings?.config.ui.performance_mode ?? false

  return (
    <div className={`hud ${halted ? 'halted' : ''}`}>
      <Scene live={live} performanceMode={performanceMode} />
      {flash > 0 && <div className="edge-flash" key={flash} aria-hidden="true" />}

      <header className="top">
        <h1>J.A.R.V.I.S.</h1>
        <span className={`pill ${connected ? 'ok' : 'bad'}`}>{connected ? 'online' : 'reconnecting'}</span>
        <span className="pill">{halted ? 'HALTED' : voice === 'off' ? 'voice off' : voice}</span>
        <div className="grow" />
        <button onClick={() => send('set_settings', { ui: { performance_mode: !performanceMode } })} aria-pressed={performanceMode}>
          Performance mode {performanceMode ? 'on' : 'off'}
        </button>
        <button onClick={() => setShowSettings(true)} disabled={!settings}>Settings</button>
        {halted
          ? <button className="primary" onClick={() => send('rearm')}>Re-arm</button>
          : <button className="danger" onClick={() => send('kill')}>Kill switch</button>}
      </header>

      <aside className="left">
        <Panel title="System">
          {!stats && <p className="hint">Waiting for readings…</p>}
          {stats && <>
            <Bar label="CPU" value={stats.cpu} />
            <Bar label="RAM" value={stats.ram} />
            {disk.map(([name, v]) => <Bar key={name} label={name} value={v} warn={90} />)}
            {stats.gpu && <>
              <Bar label="GPU" value={stats.gpu.load} />
              <Bar label="VRAM" value={stats.gpu.memory} />
              <Bar label="GPU temp" value={stats.gpu.temp} unit="°" warn={82} />
            </>}
            <p className="hint">↓ {stats.net.down_kbs} KB/s ↑ {stats.net.up_kbs} KB/s
              {stats.battery && ` · battery ${stats.battery.percent}%`}</p>
          </>}
        </Panel>
        <Panel title="Agents">
          <ul className="agents">
            {agents.map((a) => (
              <li key={a.name} className={a.busy ? 'busy' : ''}>
                <span className="dot" />{a.name}<em>{halted ? 'halted' : a.busy ? a.action || 'working' : 'ready'}</em>
              </li>
            ))}
          </ul>
        </Panel>
        <Panel title="Model usage">
          {usage.length === 0 && <p className="hint">No model calls yet.</p>}
          {usage.map((u) => (
            <p className="row" key={u.provider}><span>{u.provider}</span><em>{u.calls} calls · {(u.prompt + u.completion).toLocaleString()} tok</em></p>
          ))}
        </Panel>
      </aside>

      <main>
        <div className="chat" aria-live="polite">
          {chat.slice(-4).map((m, i) => (
            <p key={`${m.turn}-${m.role}-${i}`} className={m.role}>
              <small>{m.role === 'you' ? 'YOU' : 'JARVIS'}</small>
              {m.role === 'you' ? m.text : <Typewriter text={m.text} />}
            </p>
          ))}
        </div>
        <Waveform live={live} />
        <form onSubmit={submit}>
          <input value={input} onChange={(e) => setInput(e.target.value)} placeholder="Type a command…" aria-label="Command" />
          <button type="submit" className="primary">Send</button>
          <button type="button" onClick={() => send('ptt')} disabled={voice === 'off' || halted}>Talk</button>
        </form>
      </main>

      <aside className="right">
        <Panel title="Current task">
          <p className="task">{task || 'Standing by.'}</p>
        </Panel>
        <Panel title={`Memory graph (${graph.nodes.length})`} className={wide ? 'graph wide' : 'graph'}
          action={<button onClick={() => setWide(!wide)}>{wide ? 'Shrink' : 'Expand'}</button>}>
          {graph.nodes.length ? <Graph graph={graph} onPick={setNode} /> : <p className="hint">Say “remember …” to add a memory.</p>}
          {node && (
            <div className="node">
              <b style={{ color: COLORS[node.type] }}>{node.type}</b> {node.text}
              <small>source: {node.source} · {node.when}</small>
              <button onClick={() => send('forget', { id: node.id })}>Forget this</button>
            </div>
          )}
        </Panel>
        <Panel title="Audit log" className="audit">
          <ul>
            {audit.map((r, i) => (
              <li key={`${r.ts}-${i}`} title={`${r.args}\n${r.result}`} className={r.result?.startsWith('failed') ? 'denied' : r.decision}>
                <time>{new Date(r.ts * 1000).toLocaleTimeString()}</time>
                <span>{r.action}</span><em className={r.tier}>{r.tier}</em>
                <b>{r.result?.startsWith('failed') ? 'failed' : r.decision}</b>
              </li>
            ))}
          </ul>
        </Panel>
      </aside>

      <div className="toasts">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.level}`} role={t.level === 'info' ? 'status' : 'alert'}>
            <b>{t.title}</b><span>{t.message}</span>
            <button aria-label="Dismiss" onClick={() => setToasts((list) => list.filter((x) => x.id !== t.id))}>×</button>
          </div>
        ))}
      </div>

      {confirm && (
        <div className="modal-back">
          <div className={`modal confirm ${confirm.tier}`} role="alertdialog" aria-modal="true" aria-label="Permission needed">
            <h2>Permission needed · {confirm.tier}</h2>
            <p>{confirm.desc} <code>{confirm.action}</code></p>
            <pre>{Object.entries(confirm.args).map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`).join('\n')}</pre>
            {confirm.reason && <p className="reason">{confirm.reason}</p>}
            <div className="countdown" style={{ animationDuration: `${confirm.timeout}s` }} />
            <footer>
              <button key={confirm.id} autoFocus onClick={() => send('confirm_reply', { id: confirm.id, approved: false })}>Deny</button>
              <button className="danger" onClick={() => send('confirm_reply', { id: confirm.id, approved: true })}>Approve</button>
            </footer>
          </div>
        </div>
      )}

      {showSettings && settings && (
        <Settings settings={settings} keyResult={keyResult} send={send} onClose={() => setShowSettings(false)} />
      )}
    </div>
  )
}
