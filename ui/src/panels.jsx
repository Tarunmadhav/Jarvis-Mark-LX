// Glass panels. They start docked at the sides; drag one by its title (mouse, pinch, or arrow keys) and it floats where you leave it.
import { useCallback, useRef, useSyncExternalStore } from 'react'

const STORE = 'jarvis-layout'
const listeners = new Set()
let places = {}
try {
  places = JSON.parse(localStorage.getItem(STORE)) || {}
} catch {
  // a damaged layout only means starting from the default one
}
let top = 10

function put(next) {
  places = next
  try {
    localStorage.setItem(STORE, JSON.stringify(places))
  } catch {
    // private mode: the layout just is not remembered
  }
  listeners.forEach((f) => f())
}
const subscribe = (f) => {
  listeners.add(f)
  return () => listeners.delete(f)
}

export const resetLayout = () => put({})
export const useMoved = () => useSyncExternalStore(subscribe, () => Object.keys(places).length > 0)

// Places are fractions of the window, so they survive a resize.
export function movePanel(id, dx, dy) {
  const el = document.querySelector(`[data-panel="${id}"]`)
  if (!el) return
  const home = el.offsetParent?.getBoundingClientRect() || { x: 0, y: 0 }
  const shift = new DOMMatrix(getComputedStyle(el).transform) // the stage is centred with a transform
  const at = places[id] || { x: (home.x + el.offsetLeft + shift.m41) / innerWidth, y: (home.y + el.offsetTop) / innerHeight, w: el.offsetWidth, h: el.offsetHeight, z: ++top }
  const clamp = (v, max) => Math.min(Math.max(v, 0), max)
  put({ ...places, [id]: { ...at, x: clamp(at.x + dx / innerWidth, 1 - 80 / innerWidth), y: clamp(at.y + dy / innerHeight, 1 - 40 / innerHeight) } })
}
export const raisePanel = (id) => places[id] && put({ ...places, [id]: { ...places[id], z: ++top } })

export function Panel({ id, title, children, className = '', action }) {
  const place = useSyncExternalStore(subscribe, () => places[id])
  const from = useRef(null)
  const down = useCallback((e) => {
    if (e.button || e.target.closest('button')) return
    from.current = [e.clientX, e.clientY]
    raisePanel(id)
    const move = (m) => {
      movePanel(id, m.clientX - from.current[0], m.clientY - from.current[1])
      from.current = [m.clientX, m.clientY]
    }
    const up = () => {
      removeEventListener('pointermove', move)
      removeEventListener('pointerup', up)
    }
    addEventListener('pointermove', move)
    addEventListener('pointerup', up)
    e.preventDefault()
  }, [id])
  const key = (e) => {
    if (e.target !== e.currentTarget) return
    const step = e.shiftKey ? 4 : 32
    const by = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key]
    if (by) movePanel(id, ...by)
    else if (e.key === 'Home') put(Object.fromEntries(Object.entries(places).filter(([k]) => k !== id)))
    else return
    e.preventDefault()
  }
  // Floating panels turn to face the middle of the room.
  const lean = place ? (0.5 - (place.x + place.w / innerWidth / 2)) * 16 : 0
  const style = place && { position: 'fixed', left: `${place.x * 100}%`, top: `${place.y * 100}%`, width: place.w, zIndex: place.z,
    maxHeight: Math.max(place.h, 200), transform: `perspective(1200px) rotateY(${lean}deg)` }
  return (
    <section data-panel={id} className={`panel ${place ? 'floating' : ''} ${className}`} style={style || undefined} aria-label={title}>
      <h2 tabIndex={0} onPointerDown={down} onKeyDown={key} title="Drag to move. Arrow keys work too, and Home puts it back.">
        <span>{title}</span>{action}
      </h2>
      <div className="panel-body">{children}</div>
    </section>
  )
}
