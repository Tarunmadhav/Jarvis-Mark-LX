// The middle of the room: whatever JARVIS is showing right now.
import { lazy, Suspense } from 'react'
import Money from './Money.jsx'
import Plot from './Plot.jsx'

const Viewer = lazy(() => import('./Viewer.jsx'))
const drive = (name) => `${name[0]} drive`
export const TITLES = { model: 'Schematic', plot: 'Plot', diagnostics: 'Suit status', brief: 'Your brief', scan: 'What I see', pairing: 'Pair your phone' }

function Gauge({ label, value, unit = '%', warn = 85, note }) {
  const share = Math.min(1, Math.max(0, value / 100))
  return (
    <figure className={`gauge ${value >= warn ? 'hot' : ''}`}>
      <svg viewBox="0 0 100 62" aria-hidden="true">
        <path d="M10 56 A40 40 0 0 1 90 56" />
        <path d="M10 56 A40 40 0 0 1 90 56" pathLength="1" className="fill" style={{ strokeDasharray: `${share} 1` }} />
      </svg>
      <b>{Math.round(value)}{unit}</b>
      <figcaption>{label}{value >= warn ? ', high' : ''}{note && <small>{note}</small>}</figcaption>
    </figure>
  )
}

function Diagnostics({ d, send }) {
  const act = (name) => send('action', { name: 'fix_run', args: { name } })
  return (
    <div className="diagnostics">
      <div className="gauges">
        <Gauge label="Processor" value={d.cpu} />
        <Gauge label="Memory" value={d.ram} warn={88} />
        {d.gpu && <Gauge label="Graphics" value={d.gpu.load} note={d.gpu.name} />}
        {d.gpu && <Gauge label="Graphics heat" value={d.gpu.temp} unit="°" warn={82} />}
        {d.battery && <Gauge label="Battery" value={d.battery.percent} warn={101} note={d.battery.plugged ? 'plugged in' : 'on battery'} />}
        {Object.entries(d.disks).map(([name, v]) => <Gauge key={name} label={drive(name)} value={v} warn={90} note={`${d.free_gb[name]} GB free`} />)}
      </div>
      <div className="split">
        <section>
          <h3>Using the most memory</h3>
          {d.top.map((p) => <p className="row" key={p.name}><span>{p.name}</span><em>{p.ram_mb.toLocaleString()} MB, {p.cpu}% processor</em></p>)}
        </section>
        <section>
          <h3>Windows errors, last day</h3>
          {d.errors.length ? d.errors.map((e) => <p key={e}>{e}</p>) : <p className="hint">None.</p>}
          <p className="hint">Running for {d.uptime_h} hours. {d.net.online ? 'Online' : 'Offline'}.</p>
        </section>
      </div>
      <div className="tools">
        <button onClick={() => act('temp files')}>Clear old temporary files</button>
        <button onClick={() => act('network')}>Reset the network name cache</button>
        <button onClick={() => act('storage')}>Open storage settings</button>
      </div>
    </div>
  )
}

export default function Stage({ show, command, token, accent, send }) {
  const { kind, data } = show
  if (kind === 'model') return <Suspense fallback={<p className="hint">Loading the viewer</p>}><Viewer model={data} command={command} token={token} accent={accent} /></Suspense>
  if (kind === 'plot') return <Plot data={data} />
  if (kind === 'money') return <Money data={data} />
  if (kind === 'diagnostics') return <Diagnostics d={data} send={send} />
  if (kind === 'scan') return <div className="scan"><img src={`data:image/jpeg;base64,${data.image}`} alt="Picture just taken by the camera" /><i /></div>
  if (kind === 'pairing') return <div className="pairing"><b>{data.code}</b><p>Send this code to your bot in Telegram. It works once, for five minutes.</p></div>
  return (
    <div className="brief">
      {Object.entries(data.cards).map(([title, text]) => <section key={title}><h3>{title}</h3>{text.split('\n').map((line, i) => <p key={i}>{line}</p>)}</section>)}
      {data.missing.length > 0 && <p className="hint">Not set up yet: {data.missing.join(', ')}. You can add them in Settings.</p>}
    </div>
  )
}
