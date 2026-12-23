// Line chart for maths and simulations: crosshair, legend, and the same numbers as a table.
import { useMemo, useRef, useState } from 'react'

const HUES = ['#3987e5', '#d95926', '#199e70', '#c98500'] // checked for colour-blind separation on this background
const [W, H, L, R, T, B] = [720, 360, 56, 16, 14, 40]

export function ticks(lo, hi, count = 6) {
  const raw = (hi - lo) / count || 1
  const unit = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 5, 10].map((m) => m * unit).find((s) => s >= raw)
  const out = []
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) out.push(Number(v.toPrecision(12)))
  return out
}
const short = (v) => (v === null || v === undefined ? 'none' : Math.abs(v) >= 1e5 || (v && Math.abs(v) < 1e-3) ? v.toExponential(2) : String(Number(v.toPrecision(4))))

export function range(series) {
  const all = series.flatMap((s) => s.y.filter((v) => v !== null)).sort((a, b) => a - b)
  if (!all.length) return [-1, 1]
  // A pole such as 1/x would flatten everything else, so leave out the wildest 2% when they dwarf the rest.
  const [q1, q9] = [all[Math.floor(all.length * 0.02)], all[Math.ceil(all.length * 0.98) - 1]]
  const wild = all.at(-1) - all[0] > 8 * (q9 - q1 || 1)
  let [lo, hi] = wild ? [q1, q9] : [all[0], all.at(-1)]
  if (lo === hi) [lo, hi] = [lo - 1, hi + 1]
  const pad = (hi - lo) * 0.06
  return [lo - pad, hi + pad]
}

export default function Plot({ data }) {
  const [at, setAt] = useState(null)
  const [table, setTable] = useState(false)
  const box = useRef(null)
  const series = data.series.slice(0, HUES.length)
  const xs = series[0].x
  const { x, y, paths, xTicks, yTicks } = useMemo(() => {
    const [lo, hi] = range(series)
    const [x0, x1] = [xs[0], xs.at(-1)]
    const px = (v) => L + ((v - x0) / (x1 - x0)) * (W - L - R)
    const py = (v) => H - B - ((v - lo) / (hi - lo)) * (H - T - B)
    const lines = series.map((s) => {
      let pen = 'M'
      return s.y.map((v, i) => {
        if (v === null || v < lo || v > hi) {
          pen = 'M'
          return ''
        }
        const step = `${pen}${px(s.x[i]).toFixed(1)} ${py(v).toFixed(1)}`
        pen = 'L'
        return step
      }).join('')
    })
    return { x: px, y: py, paths: lines, xTicks: ticks(x0, x1, 8), yTicks: ticks(lo, hi) }
  }, [data])

  const point = (e) => {
    const r = box.current.getBoundingClientRect()
    const share = (((e.clientX - r.left) / r.width) * W - L) / (W - L - R)
    setAt(Math.round(Math.min(1, Math.max(0, share)) * (xs.length - 1)))
  }
  const key = (e) => {
    const step = { ArrowLeft: -4, ArrowRight: 4 }[e.key]
    if (step) setAt((i) => Math.min(xs.length - 1, Math.max(0, (i ?? 0) + step)))
  }
  const rows = xs.map((_, i) => i).filter((i) => i % Math.ceil(xs.length / 20) === 0)

  return (
    <div className="plot">
      <div className="legend">
        {series.map((s, i) => <span key={s.name}><i style={{ background: HUES[i] }} />{s.name}{at !== null && <b>{short(s.y[at])}</b>}</span>)}
        {at !== null && <span>{data.xlabel} <b>{short(xs[at])}</b></span>}
        <button onClick={() => setTable(!table)}>{table ? 'Show chart' : 'Show numbers'}</button>
      </div>
      {table ? (
        <div className="scroll"><table>
          <thead><tr><th>{data.xlabel}</th>{series.map((s) => <th key={s.name}>{s.name}</th>)}</tr></thead>
          <tbody>{rows.map((i) => <tr key={i}><td>{short(xs[i])}</td>{series.map((s) => <td key={s.name}>{short(s.y[i])}</td>)}</tr>)}</tbody>
        </table></div>
      ) : (
        <svg ref={box} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Chart of ${data.title}`} tabIndex={0}
          onPointerMove={point} onPointerLeave={() => setAt(null)} onKeyDown={key}>
          {yTicks.map((v) => <g key={v}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} className={v === 0 ? 'zero' : 'grid'} />
            <text x={L - 8} y={y(v) + 4} textAnchor="end">{short(v)}</text></g>)}
          {xTicks.map((v) => <text key={v} x={x(v)} y={H - B + 18} textAnchor="middle">{short(v)}</text>)}
          <text x={(L + W - R) / 2} y={H - 6} textAnchor="middle">{data.xlabel}</text>
          {paths.map((d, i) => <path key={series[i].name} d={d} stroke={HUES[i]} />)}
          {at !== null && <line x1={x(xs[at])} x2={x(xs[at])} y1={T} y2={H - B} className="cross" />}
          {at !== null && series.map((s, i) => s.y[at] !== null && y(s.y[at]) >= T && y(s.y[at]) <= H - B &&
            <circle key={s.name} cx={x(xs[at])} cy={y(s.y[at])} r="4.5" fill={HUES[i]} />)}
        </svg>
      )}
    </div>
  )
}
