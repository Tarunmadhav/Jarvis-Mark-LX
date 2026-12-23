// 3D schematics: STL, OBJ, GLB or the built-in reactor, as a hologram that turns, zooms, comes apart and can be cut open.
import { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { handEvents } from './hands.jsx'

// A CAD export is often one file holding many separate solids. Finding them is what lets a plain STL come apart.
export function solids(geometry) {
  const flat = geometry.index ? geometry.toNonIndexed() : geometry
  const points = flat.attributes.position
  const faces = points.count / 3
  if (faces > 250000) return [flat]
  const ids = new Map()
  const parent = []
  const root = (i) => {
    while (parent[i] !== i) i = parent[i] = parent[parent[i]]
    return i
  }
  const corner = new Uint32Array(points.count)
  for (let i = 0; i < points.count; i++) {
    const key = `${Math.round(points.getX(i) * 1e4)},${Math.round(points.getY(i) * 1e4)},${Math.round(points.getZ(i) * 1e4)}`
    let id = ids.get(key)
    if (id === undefined) {
      ids.set(key, (id = parent.length))
      parent.push(id)
    }
    corner[i] = id
  }
  for (let i = 0; i < points.count; i += 3) {
    parent[root(corner[i])] = root(corner[i + 1])
    parent[root(corner[i + 1])] = root(corner[i + 2])
  }
  const groups = new Map()
  for (let f = 0; f < faces; f++) {
    const r = root(corner[f * 3])
    if (!groups.has(r)) groups.set(r, [])
    groups.get(r).push(f)
  }
  if (groups.size < 2) return [flat]
  const sorted = [...groups.values()].sort((a, b) => b.length - a.length)
  const kept = sorted.length > 40 ? [...sorted.slice(0, 39), sorted.slice(39).flat()] : sorted
  return kept.map((list) => {
    const place = new Float32Array(list.length * 9)
    list.forEach((f, n) => place.set(points.array.subarray(f * 9, f * 9 + 9), n * 9))
    const part = new THREE.BufferGeometry()
    part.setAttribute('position', new THREE.BufferAttribute(place, 3))
    part.computeVertexNormals()
    return part
  })
}

function reactorParts() {
  const ring = (outer, inner, depth) => {
    const shape = new THREE.Shape().absarc(0, 0, outer, 0, Math.PI * 2)
    shape.holes.push(new THREE.Path().absarc(0, 0, inner, 0, Math.PI * 2, true))
    return new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false, curveSegments: 48 }).translate(0, 0, -depth / 2)
  }
  const triangle = new THREE.Shape()
  for (let i = 0; i < 3; i++) triangle[i ? 'lineTo' : 'moveTo'](Math.cos((i * 2 * Math.PI) / 3 + Math.PI / 2) * 0.62, Math.sin((i * 2 * Math.PI) / 3 + Math.PI / 2) * 0.62)
  const disc = (r, h) => new THREE.CylinderGeometry(r, r, h, 48).rotateX(Math.PI / 2)
  const parts = [['Housing', ring(2.1, 1.85, 0.7), [0, 0, 0]], ['Back plate', disc(1.95, 0.08), [0, 0, -2.6]], ['Core', disc(0.42, 0.5), [0, 0, 0.9]],
    ['Palladium triangle', new THREE.ExtrudeGeometry(triangle, { depth: 0.1, bevelEnabled: false }).translate(0, 0, 0.3), [0, 0, 1.9]],
    ['Inner ring', ring(0.95, 0.78, 0.45), [0, 0, -1.3]], ['Lens', disc(1.8, 0.05).translate(0, 0, 0.42), [0, 0, 3]]]
  for (let i = 0; i < 10; i++) {
    const a = (i / 10) * Math.PI * 2
    const coil = new THREE.BoxGeometry(0.5, 0.62, 0.5).rotateZ(a - Math.PI / 2).translate(Math.cos(a) * 1.38, Math.sin(a) * 1.38, 0)
    parts.push([i ? '' : 'Coil', coil, [Math.cos(a) * 1.5, Math.sin(a) * 1.5, 0]])
  }
  return parts.map(([name, geometry, way]) => ({ name, geometry, way: new THREE.Vector3(...way) }))
}

async function load(model, token) {
  if (model.kind === 'reactor') return reactorParts()
  const answer = await fetch(`/model/${encodeURIComponent(model.id)}?token=${encodeURIComponent(token)}`)
  if (!answer.ok) throw new Error('missing')
  const data = await answer.arrayBuffer()
  const found = []
  if (model.kind === 'stl') {
    const { STLLoader } = await import('three/examples/jsm/loaders/STLLoader.js')
    solids(new STLLoader().parse(data)).forEach((geometry) => found.push({ name: '', geometry }))
  } else {
    let scene
    if (model.kind === 'obj') {
      const { OBJLoader } = await import('three/examples/jsm/loaders/OBJLoader.js')
      scene = new OBJLoader().parse(new TextDecoder().decode(data))
    } else {
      const { GLTFLoader } = await import('three/examples/jsm/loaders/GLTFLoader.js')
      scene = (await new GLTFLoader().parseAsync(data, '')).scene
    }
    scene.updateMatrixWorld(true)
    scene.traverse((o) => o.isMesh && found.push({ name: o.name, geometry: o.geometry.clone().applyMatrix4(o.matrixWorld) }))
    if (found.length === 1) return solids(found[0].geometry).map((geometry) => ({ name: '', geometry }))
  }
  if (!found.length) throw new Error('empty')
  return found
}

export default function Viewer({ model, command, token, accent }) {
  const mount = useRef(null)
  const control = useRef(() => {})
  const [note, setNote] = useState('Loading the model')

  useEffect(() => {
    const host = mount.current
    let renderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
    } catch {
      setNote('This PC could not start 3D graphics.')
      return undefined
    }
    let gone = false
    renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5))
    renderer.localClippingEnabled = true
    host.appendChild(renderer.domElement)
    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(42, 1, 0.01, 200)
    camera.position.set(0, 1.2, 7.5)
    scene.add(new THREE.AmbientLight(0xffffff, 0.7))
    const lamp = new THREE.DirectionalLight(0xffffff, 2.2)
    lamp.position.set(3, 5, 6)
    scene.add(lamp)
    const orbit = new OrbitControls(camera, renderer.domElement)
    orbit.enableDamping = true
    orbit.minDistance = 1.5
    orbit.maxDistance = 30
    const body = new THREE.Group()
    scene.add(body)
    const knife = new THREE.Plane(new THREE.Vector3(-1, 0, 0), 10)
    const want = { explode: 0, cut: 0, yaw: 0, pitch: 0, zoom: 7.6, spin: true }
    const now = { explode: 0, cut: 0, yaw: 0, pitch: 0 }
    let zooming = false
    let parts = []

    load(model, token).then((found) => {
      if (gone) return
      const box = new THREE.Box3()
      found.forEach((p) => {
        p.geometry.computeBoundingBox()
        box.union(p.geometry.boundingBox)
      })
      const middle = box.getCenter(new THREE.Vector3())
      const size = box.getSize(new THREE.Vector3())
      const scale = 4 / (Math.max(size.x, size.y, size.z) || 1)
      body.scale.setScalar(scale)
      parts = found.map((p, i) => {
        p.geometry.translate(-middle.x, -middle.y, -middle.z)
        if (!p.geometry.attributes.normal) p.geometry.computeVertexNormals()
        const skin = new THREE.MeshPhongMaterial({ color: accent, emissive: accent, emissiveIntensity: 0.25, transparent: true, opacity: 0.32, side: THREE.DoubleSide,
          depthWrite: false, clippingPlanes: [knife] })
        const mesh = new THREE.Mesh(p.geometry, skin)
        const heavy = p.geometry.attributes.position.count > 600000
        if (!heavy) mesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(p.geometry, 24),
          new THREE.LineBasicMaterial({ color: accent, transparent: true, opacity: 0.85, clippingPlanes: [knife] })))
        body.add(mesh)
        const centre = p.geometry.boundingBox.clone().translate(middle.clone().negate()).getCenter(new THREE.Vector3())
        const away = p.way || (centre.lengthSq() > 1e-8 ? centre.clone().multiplyScalar(1.1) : new THREE.Vector3(0, (i ? 1 : 0) * size.y * 0.6, 0))
        const label = p.name && i < 16 ? document.createElement('span') : null
        if (label) {
          label.textContent = p.name.replaceAll('_', ' ')
          host.appendChild(label)
        }
        return { mesh, away, centre, label }
      })
      setNote(parts.length > 1 ? `${parts.length} parts` : 'One solid part, so there is nothing to pull apart')
    }).catch((e) => !gone && setNote(e.message === 'empty' ? 'That file has no 3D shapes in it.' : 'That model could not be read. It may be damaged.'))

    control.current = (operation, amount = '') => {
      const far = Number.parseFloat(amount)
      if (operation === 'rotate') {
        want.spin = false
        const turn = Number.isFinite(far) ? THREE.MathUtils.degToRad(far) : Math.PI / 4
        if (amount.includes('up')) want.pitch -= turn
        else if (amount.includes('down')) want.pitch += turn
        else want.yaw += amount.includes('left') ? -turn : turn
      } else if (operation.startsWith('zoom')) {
        want.zoom = Math.min(30, Math.max(1.5, camera.position.distanceTo(orbit.target) * (operation === 'zoom in' ? 0.68 : 1.45)))
        zooming = true
      } else if (operation === 'explode') {
        want.explode = want.explode ? Math.min(2, want.explode + 0.5) : 1
        want.zoom = Math.max(camera.position.distanceTo(orbit.target), 7.6 + want.explode * 3.4) // step back so it all fits
        zooming = true
      } else if (operation === 'assemble') {
        Object.assign(want, { explode: 0, cut: 0, zoom: 7.6 })
        zooming = true
      } else if (operation === 'section') want.cut = want.cut ? 0 : 1
      else if (operation === 'spin') want.spin = !want.spin
      else if (operation === 'reset') {
        Object.assign(want, { explode: 0, cut: 0, yaw: 0, pitch: 0, zoom: 7.6, spin: true })
        now.yaw %= Math.PI * 2
        orbit.reset()
        zooming = true
      }
    }
    const turn = (e) => {
      want.spin = false
      want.yaw += e.detail.x * 0.008
      want.pitch += e.detail.y * 0.008
    }
    const zoom = (e) => {
      want.zoom = Math.min(30, Math.max(1.5, camera.position.distanceTo(orbit.target) / Math.min(1.25, Math.max(0.8, e.detail))))
      zooming = true
    }
    handEvents.addEventListener('turn', turn)
    handEvents.addEventListener('zoom', zoom)

    const calm = matchMedia('(prefers-reduced-motion: reduce)').matches
    const spot = new THREE.Vector3()
    let frame
    let last = performance.now()
    const draw = (time) => {
      frame = requestAnimationFrame(draw)
      const dt = Math.min(0.05, Math.max(0, (time - last) / 1000))
      last = time
      const ease = Math.min(1, dt * 5)
      if (want.spin && !calm) want.yaw += dt * 0.35
      for (const k of ['explode', 'cut', 'yaw', 'pitch']) now[k] += (want[k] - now[k]) * ease
      body.rotation.set(now.pitch, now.yaw, 0)
      knife.constant = 4 - now.cut * 4 // slides from the edge to the middle
      parts.forEach((p) => p.mesh.position.copy(p.away).multiplyScalar(now.explode))
      if (zooming) {
        const reach = camera.position.distanceTo(orbit.target)
        const next = reach + (want.zoom - reach) * ease
        camera.position.sub(orbit.target).multiplyScalar(next / reach).add(orbit.target)
        zooming = Math.abs(next - want.zoom) > 0.02
      }
      orbit.update()
      renderer.render(scene, camera)
      parts.forEach((p) => {
        if (!p.label) return
        spot.copy(p.centre).add(p.mesh.position).applyMatrix4(body.matrixWorld)
        p.label.style.opacity = spot.x > knife.constant ? 0 : Math.max(0, now.explode * 2 - 1) // cut away, so no label either
        spot.project(camera)
        p.label.style.transform = `translate(${((spot.x + 1) / 2) * host.clientWidth}px, ${((1 - spot.y) / 2) * host.clientHeight}px)`
      })
    }
    const observer = new ResizeObserver(() => {
      renderer.setSize(host.clientWidth, host.clientHeight)
      camera.aspect = host.clientWidth / Math.max(host.clientHeight, 1)
      camera.updateProjectionMatrix()
    })
    observer.observe(host)
    frame = requestAnimationFrame(draw)
    host.viewer = { want, now, parts: () => parts.length } // read by the end-to-end check

    return () => {
      gone = true
      cancelAnimationFrame(frame)
      observer.disconnect()
      handEvents.removeEventListener('turn', turn)
      handEvents.removeEventListener('zoom', zoom)
      orbit.dispose()
      scene.traverse((o) => {
        o.geometry?.dispose()
        o.material?.dispose()
      })
      renderer.dispose()
      host.replaceChildren()
    }
  }, [model, token, accent])

  useEffect(() => {
    if (command) control.current(command.operation, command.amount)
  }, [command])

  const key = (e) => {
    const does = { ArrowLeft: ['rotate', 'left'], ArrowRight: ['rotate', 'right'], ArrowUp: ['rotate', 'up'], ArrowDown: ['rotate', 'down'], '+': ['zoom in'], '=': ['zoom in'],
      '-': ['zoom out'], e: ['explode'], a: ['assemble'], s: ['section'], r: ['reset'] }[e.key]
    if (!does) return
    control.current(...does)
    e.preventDefault()
  }
  return (
    <div className="viewer">
      <div className="viewer-canvas" ref={mount} tabIndex={0} role="application" onKeyDown={key}
        aria-label={`3D view of ${model.name}. Arrow keys turn it, plus and minus zoom, E explodes, S cuts, R resets.`} />
      <div className="tools">
        {[['Turn', 'rotate'], ['Zoom in', 'zoom in'], ['Zoom out', 'zoom out'], ['Explode', 'explode'], ['Assemble', 'assemble'], ['Section', 'section'], ['Reset', 'reset']]
          .map(([label, operation]) => <button key={operation} onClick={() => control.current(operation)}>{label}</button>)}
        <span className="hint">{note}</span>
      </div>
    </div>
  )
}
