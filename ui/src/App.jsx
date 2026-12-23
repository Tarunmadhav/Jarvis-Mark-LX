import { useCallback, useEffect, useRef, useState } from 'react'
import Graph, { COLORS } from './Graph.jsx'
import Hands from './hands.jsx'
import { Panel, resetLayout, useMoved } from './panels.jsx'
import Scene, { ACCENT } from './Scene.jsx'
import Settings from './Settings.jsx'
import Stage, { TITLES } from './Stage.jsx'

const token = new URLSearchParams(location.hash.slice(1)).get('token') || ''

// Quiet cues. Only a critical alert is meant to turn heads.
const CUES = { info: [[660], 0.03], warning: [[520, 415], 0.045], critical: [[880, 620, 880, 620], 0.08], listening: [[587, 880], 0.022], heard: [[880, 587], 0.018],
  ask: [[494, 494], 0.04], approved: [[523, 784], 0.03], denied: [[392], 0.03] }

function beep(name) {
  const ctx = (beep.ctx ||= new AudioContext())
  const [notes, volume] = CUES[name] || CUES.info
  notes.forEach((freq, i) => {
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    const at = ctx.currentTime + i * 0.12
    osc.frequency.value = freq
    osc.type = name === 'critical' ? 'triangle' : 'sine'
    gain.gain.setValueAtTime(0.0001, at)
    gain.gain.exponentialRampToValueAtTime(volume, at + 0.015)
    gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.16)
    osc.connect(gain).connect(ctx.destination)
    osc.start(at)
    osc.stop(at + 0.18)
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
    let flat = 0
    const draw = () => {
      frame = requestAnimationFrame(draw)
      flat = live.current.level > 0.01 ? 0 : flat + 1
      if (tick++ % 3 || flat > 300) return // a flat line needs no drawing
      const listening = live.current.state === 'listening'
      history.push(live.current.level)
      history.shift()
      g.clearRect(0, 0, canvas.width, canvas.height)
      g.fillStyle = ACCENT[live.current.persona] || ACCENT.jarvis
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

// Pick who does the thinking. Saying "switch to Gemini" does the same.
function ModelPicker({ ai, busy, onPick, onMore }) {
  const { now, services } = ai
  return (
    <label className="model">
      <span>{busy ? 'Trying it' : 'Thinking with'}</span>
      <select value={now.chosen ? now.provider : ''} disabled={busy} title={now.model} onChange={(e) => (e.target.value === '+' ? onMore() : onPick(e.target.value || 'automatic'))}>
        <option value="">{now.chosen ? 'Automatic' : `Automatic${now.label ? ` (${now.label})` : ''}`}</option>
        {services.filter((s) => s.ready).map((s) => <option key={s.id} value={s.id}>{s.label[0].toUpperCase() + s.label.slice(1)}</option>)}
        <option value="+">Add another service</option>
      </select>
    </label>
  )
}

const IDEAS = ['What can you do?', "What's eating my storage?", 'Give me my brief', 'Make a PowerPoint about solar energy', 'Where did my money go?', 'Play lo-fi on YouTube']
const LEVELS = { critical: 'Critical', warning: 'Warning', info: 'Note' }
const FACES = { idle: 'Ready when you are', listening: "I'm listening", thinking: 'Working on it', speaking: 'Here you go', off: 'Type to me' }
const HOLD = 1500 // ms that a spoken reply's words wait for the voice, so that both arrive together

export default function App() {
  const [connected, setConnected] = useState(false)
  const [agents, setAgents] = useState([])
  const [stats, setStats] = useState(null)
  const [voice, setVoice] = useState('off')
  const [chat, setChat] = useState([])
  const [tasks, setTasks] = useState([]) // what is being worked on right now, side by side
  const [audit, setAudit] = useState([])
  const [usage, setUsage] = useState([])
  const [usageDays, setUsageDays] = useState([])
  const [confirm, setConfirm] = useState(null)
  const [toasts, setToasts] = useState([])
  const [flash, setFlash] = useState(0)
  const [halted, setHalted] = useState(false)
  const [free, setFree] = useState(0)  // until when it may act without asking
  const [graph, setGraph] = useState({ nodes: [], edges: [] })
  const [node, setNode] = useState(null)
  const [wide, setWide] = useState(false)
  const [settings, setSettings] = useState(null)
  const [keyResult, setKeyResult] = useState(null)
  const [showSettings, setShowSettings] = useState('') // which tab
  const [switching, setSwitching] = useState(false)
  const [notes, setNotes] = useState({}) // the meeting being written down
  const [picked, setPicked] = useState({}) // the text selected in another program
  const [unsure, setUnsure] = useState('') // something I heard that may not have been for me
  const [models, setModels] = useState({})
  const [input, setInput] = useState('')
  const [show, setShow] = useState(null) // what is on the stage: { kind, data }
  const [viewCommand, setViewCommand] = useState(null)
  const [threats, setThreats] = useState([])
  const [mic, setMic] = useState(false)
  const [camera, setCamera] = useState({ on: false, why: [] })
  const [phone, setPhone] = useState(false)
  const [speed, setSpeed] = useState(null)
  const moved = useMoved()
  const frames = useRef(null)
  const live = useRef({ level: 0, speech: 0, state: 'off', busy: false, halted: false, pulse: 0, stage: false, persona: 'jarvis' })
  const socket = useRef(null)
  const sounds = useRef(true)

  const persona = settings?.config.persona.active ?? 'jarvis'
  live.current.persona = persona
  useEffect(() => { // for the whole page: colours in style.css, and a ripple through the scene
    document.documentElement.dataset.who = persona
    live.current.pulse += 1
  }, [persona])
  useEffect(() => { document.documentElement.toggleAttribute('data-halted', halted) }, [halted])
  live.current.stage = Boolean(show)
  live.current.state = voice
  live.current.halted = halted
  live.current.busy = agents.some((a) => a.busy && !['guard', 'orchestrator'].includes(a.name)) || tasks.length > 0
  live.current.aloud = voice !== 'off' && (settings?.config.voice.speak_replies ?? false)
  sounds.current = settings?.config.ui.sounds ?? true

  const send = useCallback((type, data = {}) => {
    if (socket.current?.readyState === 1) socket.current.send(JSON.stringify({ type, data }))
  }, [])

  const toast = useCallback((alert) => {
    const id = Math.random().toString(36).slice(2)
    setToasts((list) => [...list.slice(-3), { ...alert, id }])
    if (sounds.current) beep(alert.level)
    if (alert.level === 'critical') setFlash((n) => n + 1)
    if (alert.level !== 'info') live.current.pulse += 1
    setTimeout(() => setToasts((list) => list.filter((t) => t.id !== id)), alert.level === 'critical' ? 15000 : 7000)
  }, [])

  useEffect(() => {
    let closed = false
    let retry
    let graphTimer
    let unsureTimer
    let pickedTimer
    const spoken = new Set() // turns that were asked for by voice, until their words are on screen
    const held = new Map() // turn -> what to show once the voice is heard
    const release = (turn) => {
      const waiting = held.get(turn)
      held.delete(turn)
      spoken.delete(turn)
      if (waiting) {
        clearTimeout(waiting.timer)
        waiting.show.forEach((f) => f())
      }
    }
    const withVoice = (turn, show) => {
      if (!spoken.has(turn)) return show()
      if (!held.has(turn)) held.set(turn, { show: [], timer: setTimeout(release, HOLD, turn) })
      held.get(turn).show.push(show)
      return undefined
    }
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
        setFree(d.free_until)
        setTasks(d.tasks ?? [])
        setConfirm(d.confirm ?? null)
        setVoice(d.voice_state)
        setAudit(d.audit)
        setUsage(d.usage)
        setSettings(d.settings)
        setMic(d.mic)
        setCamera(d.camera)
        setThreats(d.threats)
        setPhone(d.settings.remote.on)
        setNotes(d.notes ?? {})
        send('get_graph')
      },
      settings: setSettings,
      ai_model: (d) => setSettings((s) => s && { ...s, ai: { ...s.ai, now: d } }),
      models: (d) => setModels((m) => ({ ...m, [d.id]: d.models })),
      voice_started: () => [...held.keys()].forEach(release),
      notes: setNotes,
      selection: (d) => {
        clearTimeout(pickedTimer)
        setPicked(d)
        if (!d.text) toast({ level: 'info', title: 'Nothing selected', message: 'Select some text first, then press the keys again.' })
        pickedTimer = setTimeout(setPicked, 120000, {}) // as long as JARVIS remembers it
      },
      unsure: (d) => {
        clearTimeout(unsureTimer)
        setUnsure(d.text)
        unsureTimer = setTimeout(setUnsure, 30000, '')
      },
      key_result: setKeyResult,
      stats: setStats,
      agent_status: (d) => setAgents((list) => list.map((a) => (a.name === d.name ? { ...a, busy: d.busy, action: d.action } : a))),
      audio_level: (d) => Object.assign(live.current, d),
      voice_state: (d) => {
        setVoice(d.state)
        if (d.state !== 'listening') live.current.level = 0
        if (sounds.current && d.state === 'listening') beep('listening')
        if (sounds.current && d.state === 'thinking') beep('heard')
      },
      wake: () => { live.current.pulse += 1 },
      latency: setSpeed,
      mic: (d) => setMic(d.on),
      camera: setCamera,
      camera_frame: (d) => frames.current?.(d.image),
      remote: (d) => setPhone(d.on),
      threat: (d) => setThreats((list) => [...list.slice(-29), d]),
      persona: (d) => setSettings((s) => s && { ...s, config: { ...s.config, persona: { ...s.config.persona, ...d } } }),
      model: (d) => { setViewCommand(null); setShow({ kind: 'model', data: d }) },
      model_view: (d) => {
        setShow((now) => (now?.kind === 'model' ? now : { kind: 'model', data: { id: 'reactor', name: 'Arc reactor', kind: 'reactor' } }))
        setViewCommand({ ...d })
      },
      ...Object.fromEntries(['plot', 'diagnostics', 'brief', 'scan', 'pairing', 'money', 'plan'].map((kind) => [kind, (data) => setShow({ kind, data })])),
      user: (d) => {
        if (d.source === 'voice' && live.current.aloud) spoken.add(d.turn)
        setUnsure('')
        setChat((list) => [...list, { turn: d.turn, role: 'you', text: d.text }].slice(-12))
      },
      token: (d) => withVoice(d.turn, () => say(d.turn, (m) => ({ ...m, text: m.text + d.text }))),
      reply: (d) => { // always the newest line, also when other requests came in between
        const turn = d.turn === 'ui' ? `ui${Date.now()}` : d.turn
        if (d.turn === 'ui') setSwitching(false)
        if (!d.text) return release(turn)
        return withVoice(turn, () => setChat((list) => [...list.filter((m) => m.turn !== turn || m.role === 'you'), { turn, role: 'jarvis', text: d.text, asked: d.asked }].slice(-12)))
      },
      tasks: (d) => setTasks(d.tasks),
      audit: (d) => setAudit((list) => [d, ...list].slice(0, 100)),
      usage: () => send('get_usage'),
      usage_totals: setUsage,
      usage_days: setUsageDays,
      settings_show: (d) => setShowSettings(d.page),
      confirm: (d) => {
        setConfirm(d)
        if (sounds.current) beep('ask')
      },
      confirm_waits: (d) => setConfirm((c) => (c?.id === d.id ? { ...c, until: Date.now() / 1000 + d.timeout, phone: c.phone || d.phone } : c)),
      confirm_done: (d) => {
        setConfirm(null)
        if (sounds.current) beep(d.approved ? 'approved' : 'denied')
      },
      alert: toast,
      error: (d) => toast({ level: 'warning', title: 'Problem', message: d.message }),
      halted: (d) => {
        setHalted(d.halted)
        if (!d.halted) setToasts((list) => list.filter((t) => t.title !== 'Kill switch engaged'))
      },
      permission: (d) => setFree(d.until),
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
      clearTimeout(unsureTimer)
      clearTimeout(pickedTimer)
      held.forEach((w) => clearTimeout(w.timer))
      socket.current?.close()
    }
  }, [send, toast])

  const submit = (e) => {
    e.preventDefault()
    if (input.trim()) send('command', { text: input })
    setInput('')
  }
  const handProblem = useCallback((message) => {
    toast({ level: 'warning', title: 'Gestures', message })
    send('action', { name: 'gestures', args: { on: false } })
  }, [toast, send])
  const disk = stats ? Object.entries(stats.disks) : []
  const performanceMode = settings?.config.ui.performance_mode ?? false
  const gestures = camera.why.includes('gestures')
  const forget = () => { send('forget', { id: node.id }); setNode(null) }
  const face = halted ? 'Stopped. Press Re‑arm to wake me' : !connected ? 'Reconnecting' : tasks.length && voice === 'idle' ? FACES.thinking : FACES[voice] || voice
  const hour = new Date().getHours()
  const you = settings?.config.persona.address
  const command = (text) => () => send('command', { text })
  const acting = free * 1000 > Date.now()  // the readings redraw this every two seconds
  const act = (name, args = {}) => () => send('action', { name, args })

  return (
    <div className={`hud ${halted ? 'halted' : ''} ${persona}`} onKeyDown={(e) => e.key === 'Escape' && !confirm && !showSettings && setShow(null)}>
      <Scene live={live} performanceMode={performanceMode} />
      {flash > 0 && <div className="edge-flash" key={flash} aria-hidden="true" />}

      <header className="top">
        <h1>{settings?.personas[persona]?.name ?? 'Jarvis'}</h1>
        {Object.entries(settings?.personas ?? {}).filter(([id]) => id !== persona).map(([id, p]) => (
          <button key={id} className={`swap ${id}`} title={p.about} onClick={() => send('action', { name: 'persona_set', args: { name: id } })}>Switch to {p.name}</button>))}
        {settings && <ModelPicker ai={settings.ai} busy={switching} onMore={() => setShowSettings('AI models')}
          onPick={(name) => { setSwitching(true); send('action', { name: 'model_use', args: { name } }) }} />}
        <div className="lamps">
          {mic && <span className="lamp"><i />Microphone on</span>}
          {camera.on && <span className="lamp camera"><i />Camera on{camera.why.length > 0 && `: ${camera.why.join(', ')}`}</span>}
          {phone && <span className="lamp"><i />Phone link open</span>}
          {acting && <span className="lamp camera"><i />Acts without asking until {new Date(free * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>}
        </div>
        <div className="grow" />
        {acting && <button onClick={act('permission_take')}>Ask me again</button>}
        {moved && <button onClick={resetLayout}>Tidy panels</button>}
        <button onClick={act('gestures', { on: !gestures })} aria-pressed={gestures}>{gestures ? 'Stop gestures' : 'Gestures'}</button>
        <button onClick={() => setShowSettings('Character')} disabled={!settings}>Settings</button>
        {halted
          ? <button className="primary" onClick={() => send('rearm')}>Re-arm</button>
          : <button className="danger" onClick={() => send('kill')} title="Ctrl + Alt + Shift + K works anywhere">Kill switch</button>}
      </header>

      <aside className="left">
        <Panel id="system" title="Systems" action={<button onClick={act('diagnostics')}>Suit status</button>}>
          {!stats && <p className="hint">Taking the first readings.</p>}
          {stats && <>
            <Bar label="Processor" value={stats.cpu} />
            <Bar label="Memory" value={stats.ram} />
            {disk.map(([name, v]) => <Bar key={name} label={`${name[0]} drive`} value={v} warn={90} />)}
            {stats.gpu && <Bar label="Graphics" value={stats.gpu.load} />}
            {stats.gpu && <Bar label="Heat" value={stats.gpu.temp} unit="°" warn={82} />}
            <p className="hint">{stats.net.down_kbs} KB/s down, {stats.net.up_kbs} up{stats.battery && `, battery ${stats.battery.percent}%`}</p>
          </>}
        </Panel>
        <Panel id="security" title="Security" action={<button onClick={act('threat_report')}>Report</button>}>
          {threats.length === 0 && <p className="hint">Nothing unusual so far.</p>}
          <ul className="threats">
            {[...threats].reverse().slice(0, 5).map((t, i) => (
              <li key={`${t.ts}-${i}`} className={t.level}><b>{LEVELS[t.level]}</b>{t.message}</li>
            ))}
          </ul>
        </Panel>
        <Panel id="agents" title="Agents">
          <ul className="agents">
            {agents.map((a) => (
              <li key={a.name} className={a.busy ? 'busy' : ''} title={halted ? 'halted' : a.busy ? a.action || 'working' : 'ready'}>
                <span className="dot" />{a.name.replace('research-backup', 'backup')}
              </li>
            ))}
          </ul>
          {usage.some((u) => u.today) && <div className="usage">
            {usage.filter((u) => u.today).map((u) => <p className="row" key={u.provider}><span>{u.label}</span><em>{u.today.toLocaleString()} tokens today</em></p>)}
          </div>}
        </Panel>
      </aside>

      {show && (
        <Panel id="stage" title={show.kind === 'model' ? show.data.name : show.data.title ?? TITLES[show.kind]} className="stage"
          action={<button onClick={() => setShow(null)}>Close</button>}>
          <Stage show={show} command={viewCommand} token={token} accent={ACCENT[persona]} send={send} />
        </Panel>
      )}

      <main>
        <p className={`face ${voice} ${chat.length || show ? 'small' : ''}`} role="status">{face}</p>
        {chat.length === 0 && connected && !halted && !show && (
          <div className="ideas">
            <p>{hour < 5 ? 'Still up' : hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening'}{you ? `, ${you}` : ''}. What shall we do?</p>
            {IDEAS.map((idea) => <button key={idea} onClick={command(idea)}>{idea}</button>)}
          </div>
        )}
        <div className="chat" aria-live="polite">
          {chat.slice(show ? -2 : -4).map((m, i, list) => (
            <p key={`${m.turn}-${m.role}`} className={m.role}>
              {m.asked && list[i - 1]?.turn !== m.turn && <small>About: {m.asked}</small>}
              {m.role === 'you' ? m.text : <Typewriter text={m.text} />}
            </p>
          ))}
        </div>
        {unsure && (
          <div className="unsure" role="status">
            <span>Was this for me? <q>{unsure}</q></span>
            <button className="primary" onClick={() => { command(unsure)(); setUnsure('') }}>Yes, do it</button>
            <button onClick={() => setUnsure('')}>No</button>
          </div>
        )}
        {picked.text && (
          <div className="unsure picked" role="status">
            <span>From {picked.title}: <q>{picked.text}</q></span>
            {[['Explain', 'explain this in simple words'], ['Translate', 'translate this'], ['Make it polite', 'make this polite and put it back'], ['Read aloud', 'read this aloud']].map(([label, words]) => (
              <button key={label} onClick={() => { command(words)(); setPicked({}) }}>{label}</button>
            ))}
          </div>
        )}
        {notes.title && (
          <div className="unsure noting" role="status">
            <i className="dot" />
            <span>Writing down: {notes.title}, {notes.lines} {notes.lines === 1 ? 'line' : 'lines'}{notes.last && <small>{notes.last}</small>}</span>
            <button className="primary" onClick={command('stop taking notes')}>Stop and sum up</button>
          </div>
        )}
        {tasks.length > 0 && (
          <ul className="tasks" aria-label="Working on">
            {tasks.map((t) => (
              <li key={t.turn}>
                <span className="dot" /><span className="what" title={t.text}>{t.text}</span>
                {t.now && <span className="now">{t.now}</span>}
                <button type="button" onClick={() => send('task_stop', { turn: t.turn })} aria-label={`Stop: ${t.text}`}>Stop</button>
              </li>
            ))}
          </ul>
        )}
        <Waveform live={live} />
        <form onSubmit={submit}>
          <input value={input} onChange={(e) => setInput(e.target.value)} placeholder={tasks.length ? 'Give me something else meanwhile' : 'Ask, or tell me what to do'} aria-label="Command" />
          <button type="submit" className="primary">Send</button>
          <button type="button" onClick={() => send('ptt')} disabled={voice === 'off' || halted}>Talk</button>
        </form>
      </main>

      <aside className="right">
        <Panel id="memory" title={`Memory, ${graph.nodes.length} ${graph.nodes.length === 1 ? 'thing' : 'things'}`} className={wide ? 'graph wide' : 'graph'}
          action={<button onClick={() => setWide(!wide)}>{wide ? 'Shrink' : 'Expand'}</button>}>
          {graph.nodes.length ? <Graph graph={graph} onPick={setNode} /> : <p className="hint">Say “remember” and tell me something.</p>}
          {node && (
            <div className="node">
              <b style={{ color: COLORS[node.type] }}>{node.type}</b> {node.text}
              <small>From {node.source}, {node.when}</small>
              <button onClick={forget}>Forget this</button>
            </div>
          )}
        </Panel>
        <Panel id="audit" title="What I've done" className="audit">
          <ul>
            {audit.map((r, i) => {
              const failed = r.result?.startsWith('failed')
              return (
                <li key={`${r.ts}-${i}`} title={`${r.args}\n${r.result}`} className={failed ? 'denied' : r.decision}>
                  <time>{new Date(r.ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</time>
                  <span>{r.action.replaceAll('_', ' ')}</span><em className={r.tier}>{r.tier.toLowerCase()}</em>
                  <b>{failed ? 'failed' : r.decision}</b>
                </li>
              )
            })}
          </ul>
        </Panel>
        {speed && <p className="hint speed">Answered {(speed.total / 1000).toFixed(1)} seconds after you stopped talking, with the {speed.engine} voice</p>}
      </aside>

      {gestures && <Hands token={token} frames={frames} onProblem={handProblem} />}

      <div className="toasts">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.level}`} role={t.level === 'info' ? 'status' : 'alert'}>
            <b>{t.title}</b><span>{t.message}</span>
            {t.offer && <button className="offer" onClick={() => {
              send('command', { text: t.offer })
              setToasts((list) => list.filter((x) => x.id !== t.id))
            }}>Yes, go ahead</button>}
            <button className="dismiss" aria-label="Dismiss" onClick={() => setToasts((list) => list.filter((x) => x.id !== t.id))}>×</button>
          </div>
        ))}
      </div>

      {confirm && (
        <div className="modal-back asking">
          <div className={`modal confirm ${confirm.tier}`} role="alertdialog" aria-label="Permission needed">
            <h2>{confirm.question}?</h2>
            {confirm.request && tasks.length > 1 && <p className="hint">For: {confirm.request}</p>}
            {confirm.phone && <p className="hint">I've asked on your phone too.</p>}
            {confirm.reason && <p className="reason">{confirm.reason[0].toUpperCase() + confirm.reason.slice(1)}.</p>}
            {Object.keys(confirm.args).length > 0 &&
              <pre>{Object.entries(confirm.args).map(([k, v]) => `${k}: ${typeof v === 'string' ? v : Array.isArray(v) ? `\n${v.join('\n')}` : JSON.stringify(v)}`).join('\n')}</pre>}
            <p className="hint">Say “yes” or “no”, or press a button. No answer means no. “Cancel” drops the whole task, and you can give me other work meanwhile.</p>
            <div key={confirm.until} className="countdown" style={{ animationDuration: `${confirm.until - Date.now() / 1000}s` }} />
            <footer>
              {confirm.optional && <button className="always" onClick={() => send('confirm_reply', { id: confirm.id, approved: true, always: true })}>Yes, and stop asking for this</button>}
              <button key={confirm.id} autoFocus={!document.activeElement?.value} onClick={() => send('confirm_reply', { id: confirm.id, approved: false })}>No</button>
              <button className="danger" onClick={() => send('confirm_reply', { id: confirm.id, approved: true })}>Yes, do it</button>
            </footer>
          </div>
        </div>
      )}

      {showSettings && settings && (
        <Settings key={showSettings} settings={settings} start={showSettings} usage={usage} days={usageDays} note={chat.findLast((m) => m.turn.startsWith('ui'))?.text} models={models} keyResult={keyResult} send={send} onClose={() => setShowSettings('')} />
      )}
    </div>
  )
}
