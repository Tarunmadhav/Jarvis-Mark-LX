// Hand gestures: pinch a panel's edge or title to carry it, pinch the 3D model to turn it, pinch with both hands to zoom.
// The picture comes from JARVIS on this PC, is read here, and is thrown away.
import { useEffect, useRef, useState } from 'react'
import { movePanel, raisePanel } from './panels.jsx'

export const handEvents = new EventTarget() // the model viewer listens for 'turn' and 'zoom'
const say = (name, detail) => handEvents.dispatchEvent(new CustomEvent(name, { detail }))
const far = (a, b) => Math.hypot(a.x - b.x, a.y - b.y)

// Pure, so it can be checked without a camera: landmarks in, screen positions and pinches out.
export function readHands(landmarks, before, width, height) {
  return landmarks.map((marks, i) => {
    const gap = far(marks[4], marks[8]) / Math.max(far(marks[0], marks[9]), 1e-4) // thumb to finger, relative to the palm
    const pinch = gap < (before[i]?.pinch ? 0.45 : 0.28) // a wider gap to let go, so it does not flicker
    const span = (v) => Math.min(1, Math.max(0, (v - 0.15) / 0.7)) // the edges of the picture are hard to reach
    const x = (1 - span((marks[4].x + marks[8].x) / 2)) * width // mirrored, like a mirror
    const y = span((marks[4].y + marks[8].y) / 2) * height
    const old = before[i]
    return { pinch, x: old ? old.x + (x - old.x) * 0.45 : x, y: old ? old.y + (y - old.y) * 0.45 : y }
  })
}

export default function Hands({ token, frames, onProblem }) {
  const [hands, setHands] = useState([])
  const [ready, setReady] = useState(false)
  const preview = useRef(null)

  useEffect(() => {
    let tracker
    let gone = false
    let busy = false
    let last = []
    let grab = null
    let stretch = 0
    const start = async () => {
      const { FilesetResolver, HandLandmarker } = await import('@mediapipe/tasks-vision')
      const files = await FilesetResolver.forVisionTasks('/mediapipe')
      const answer = await fetch(`/hands.task?token=${encodeURIComponent(token)}`)
      if (!answer.ok) throw new Error('no hand model')
      const modelAssetBuffer = new Uint8Array(await answer.arrayBuffer())
      const made = await HandLandmarker.createFromOptions(files, { baseOptions: { modelAssetBuffer, delegate: 'GPU' }, runningMode: 'VIDEO', numHands: 2 })
      if (gone) made.close()
      else {
        tracker = made
        setReady(true)
      }
    }
    start().catch(() => onProblem('Hand tracking could not start. You can still move panels with the mouse or the arrow keys.'))

    frames.current = async (base64) => {
      if (!tracker || busy) return // skip rather than fall behind
      busy = true
      try {
        const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0))
        const image = await createImageBitmap(new Blob([bytes], { type: 'image/jpeg' }))
        if (gone) return
        const found = tracker.detectForVideo(image, performance.now())
        const g = preview.current?.getContext('2d')
        if (g) {
          g.save()
          g.scale(-1, 1)
          g.drawImage(image, -160, 0, 160, 90)
          g.restore()
          g.fillStyle = '#fff'
          found.landmarks.flat().forEach((m) => g.fillRect((1 - m.x) * 160 - 1, m.y * 90 - 1, 2, 2))
        }
        image.close()
        const now = readHands(found.landmarks, last, innerWidth, innerHeight)
        act(now)
        last = now
        setHands(now)
      } finally {
        busy = false
      }
    }

    const act = (now) => {
      const [a, b] = now
      if (a?.pinch && b?.pinch) {
        const wide = Math.hypot(a.x - b.x, a.y - b.y)
        if (stretch) say('zoom', wide / stretch)
        stretch = wide
        grab = null
        return
      }
      stretch = 0
      const at = now.findIndex((h) => h.pinch)
      if (at < 0) {
        grab = null
        return
      }
      const hand = now[at]
      if (!grab) {
        const under = document.elementFromPoint(hand.x, hand.y)
        const panel = under?.closest('[data-panel]')
        grab = { x: hand.x, y: hand.y, model: Boolean(under?.closest('.viewer-canvas')), id: panel?.dataset.panel }
        if (grab.id) raisePanel(grab.id)
        return
      }
      const [dx, dy] = [hand.x - grab.x, hand.y - grab.y]
      if (grab.model) say('turn', { x: dx, y: dy })
      else if (grab.id) movePanel(grab.id, dx, dy)
      grab.x = hand.x
      grab.y = hand.y
    }

    return () => {
      gone = true
      frames.current = null
      tracker?.close()
    }
  }, [token, frames, onProblem])

  return (
    <>
      {hands.map((h, i) => <i key={i} className={`hand ${h.pinch ? 'pinch' : ''}`} style={{ transform: `translate(${h.x}px, ${h.y}px)` }} aria-hidden="true" />)}
      <figure className="preview">
        <canvas ref={preview} width="160" height="90" aria-label="What the camera sees" />
        <figcaption>{ready ? 'Pinch to grab' : 'Starting hand tracking'}</figcaption>
      </figure>
    </>
  )
}
