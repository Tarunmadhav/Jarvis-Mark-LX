// Tokens per day and per AI service, and how many each may use.
import { useEffect, useState } from 'react'

const day = (d, how) => new Date(`${d}T12:00`).toLocaleDateString([], how)

export default function Usage({ usage, days, services, send }) {
  const [at, setAt] = useState(null)
  const [limits, setLimits] = useState({}) // being typed
  useEffect(() => { send('get_usage_days'); send('get_usage') }, [])
  const most = Math.max(...days.map((d) => d.tokens), 1)
  const shown = days[at ?? days.length - 1]
  const rows = [...usage, ...services.filter((s) => s.ready && !usage.some((u) => u.provider === s.id)).map((s) => ({ provider: s.id, label: s.label, today: 0, month: 0, calls_today: 0 }))]
  const save = (id) => {
    send('set_limit', { id, tokens: Number(limits[id]) || 0 })
    setLimits({ ...limits, [id]: undefined })
  }

  return (
    <>
      <p className="hint">Tokens are the small pieces of text an AI reads and writes, about four letters each. Free plans and prices are counted in them.</p>
      {shown && <>
        <p className="sums" role="status"><span>{at === null || at === days.length - 1 ? 'Today' : day(shown.day, { weekday: 'long', day: 'numeric', month: 'long' })} <b>{shown.tokens.toLocaleString()}</b> tokens in {shown.calls} request{shown.calls !== 1 && 's'}</span></p>
        <div className="days" role="group" aria-label="Tokens per day, the last two weeks" onPointerLeave={() => setAt(null)}>
          {days.map((d, i) => (
            <button key={d.day} className={i === (at ?? days.length - 1) ? 'on' : ''} aria-label={`${day(d.day, { day: 'numeric', month: 'long' })}: ${d.tokens.toLocaleString()} tokens`}
              onPointerEnter={() => setAt(i)} onFocus={() => setAt(i)} onBlur={() => setAt(null)}>
              <i><b style={{ height: `${(d.tokens / most) * 100}%` }} /></i>
              <span>{day(d.day, { day: 'numeric' })}</span>
            </button>
          ))}
        </div>
      </>}
      <div className="money"><table>
        <thead><tr><th>AI service</th><th>Today</th><th>Last 30 days</th><th>Most per day</th></tr></thead>
        <tbody>{rows.map((u) => {
          const service = services.find((s) => s.id === u.provider)
          const typed = limits[u.provider]
          return (
            <tr key={u.provider}>
              <td>{u.label[0].toUpperCase() + u.label.slice(1)}{service?.limit > 0 && u.today >= service.limit && <small className="bad"> limit reached</small>}</td>
              <td>{u.today.toLocaleString()}</td><td>{u.month.toLocaleString()}</td>
              <td>{!service ? 'removed' : service.id === 'ollama' ? 'free, on this PC' : (
                <form onSubmit={(e) => { e.preventDefault(); save(u.provider) }}>
                  <input type="number" min={0} step={1000} aria-label={`Tokens a day for ${u.label}`} placeholder="no limit" value={typed ?? (service.limit || '')}
                    onChange={(e) => setLimits({ ...limits, [u.provider]: e.target.value })} />
                  <button disabled={typed === undefined}>Set</button>
                </form>)}</td>
            </tr>
          )
        })}</tbody>
      </table></div>
      <p className="hint">When a service reaches its limit, the others take over until midnight. I count what the services report; what a request costs in money, only their own site knows.</p>
    </>
  )
}
