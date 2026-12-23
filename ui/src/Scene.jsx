// The room: an arc reactor with depth, a particle shell that moves with the voice, and a grid floor. Bloom makes it glow.
import { useEffect, useRef } from 'react'
import * as THREE from 'three'
import { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js'
import { OutputPass } from 'three/examples/jsm/postprocessing/OutputPass.js'
import { RenderPass } from 'three/examples/jsm/postprocessing/RenderPass.js'
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js'

export const ACCENT = { jarvis: '#48dbff', friday: '#be8cff' }
const ALARM = new THREE.Color('#ffe04a')
const colours = (accent, armour, edge, deep) => ({ accent: new THREE.Color(accent), armour: new THREE.Color(armour), edge: new THREE.Color(edge), deep: new THREE.Color(deep) })
const LOOK = { jarvis: colours(ACCENT.jarvis, '#0f3f70', '#a9dcff', '#04070d'), friday: colours(ACCENT.friday, '#4a1f80', '#7ff0c4', '#0a0613') }

const CORE_VERTEX = `
  uniform float uTime, uEnergy; varying vec3 vNormal, vView; varying float vWave;
  void main() {
    float wave = sin(position.x * 5.0 + uTime * 2.1) * sin(position.y * 6.0 - uTime * 1.7) * sin(position.z * 5.0 + uTime * 1.3);
    vWave = wave;
    vec3 p = position + normal * wave * (0.03 + uEnergy * 0.32);
    vec4 view = modelViewMatrix * vec4(p, 1.0);
    vNormal = normalize(normalMatrix * normal); vView = normalize(-view.xyz);
    gl_Position = projectionMatrix * view;
  }`
const CORE_FRAGMENT = `
  uniform vec3 uColor; uniform float uEnergy; varying vec3 vNormal, vView; varying float vWave;
  void main() {
    float facing = max(dot(vNormal, vView), 0.0);
    vec3 hot = mix(uColor, vec3(1.0), 0.75);
    vec3 color = mix(uColor * 0.9, hot, pow(facing, 2.5)) * (0.75 + uEnergy * 0.9) + uColor * smoothstep(0.1, 0.6, vWave) * 0.8;
    gl_FragColor = vec4(color, 1.0);
  }`
const SHELL_VERTEX = `
  uniform float uTime, uEnergy, uTight, uSize; attribute float aSeed; varying float vFade;
  void main() {
    float swell = sin(aSeed * 40.0 + uTime * 1.6) * 0.12 + sin(position.y * 3.0 + uTime * 2.4) * uEnergy * 0.55;
    vec3 p = position * (1.0 + swell) * uTight;
    float turn = uTime * (0.06 + aSeed * 0.05);
    p.xz = mat2(cos(turn), -sin(turn), sin(turn), cos(turn)) * p.xz;
    vec4 view = modelViewMatrix * vec4(p, 1.0);
    vFade = 0.35 + 0.65 * aSeed;
    gl_PointSize = uSize * (0.6 + aSeed) * (12.0 / -view.z);
    gl_Position = projectionMatrix * view;
  }`
const SHELL_FRAGMENT = `
  uniform vec3 uColor; uniform float uEnergy; varying float vFade;
  void main() {
    float d = length(gl_PointCoord - 0.5);
    if (d > 0.5) discard;
    gl_FragColor = vec4(uColor * (0.7 + uEnergy), smoothstep(0.5, 0.0, d) * vFade * 0.75);
  }`
const FLOOR_FRAGMENT = `
  uniform vec3 uColor; uniform float uTime; varying vec2 vUv;
  void main() {
    vec2 cell = vUv * vec2(60.0, 60.0) + vec2(0.0, uTime * 0.25);
    vec2 line = abs(fract(cell - 0.5) - 0.5) / fwidth(cell);
    float grid = 1.0 - min(min(line.x, line.y), 1.0);
    float fade = smoothstep(0.5, 0.05, distance(vUv, vec2(0.5)));
    gl_FragColor = vec4(uColor, grid * fade * 0.17);
  }`

const glass = (color, opacity) => new THREE.MeshBasicMaterial({ color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false })

export default function Scene({ live, performanceMode }) {
  const mount = useRef(null)

  useEffect(() => {
    const host = mount.current
    let renderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: performanceMode, powerPreference: 'high-performance' })
    } catch {
      return undefined // no WebGL: the HUD still works over the plain background
    }
    renderer.setPixelRatio(performanceMode ? 1 : Math.min(window.devicePixelRatio, 1.5))
    host.appendChild(renderer.domElement)
    const scene = new THREE.Scene()
    scene.background = LOOK.jarvis.deep.clone()
    scene.fog = new THREE.Fog(LOOK.jarvis.deep.clone(), 14, 42)
    const camera = new THREE.PerspectiveCamera(50, 1, 0.1, 120)

    const accent = new THREE.Color(ACCENT.jarvis)
    const uniforms = { uTime: { value: 0 }, uEnergy: { value: 0 }, uColor: { value: accent }, uTight: { value: 1 }, uSize: { value: 2.4 } }
    const tinted = [] // materials that follow the accent colour
    const tint = (opacity) => {
      const material = glass(accent.clone(), opacity)
      tinted.push(material)
      return material
    }

    const orb = new THREE.Group()
    scene.add(orb)
    orb.add(new THREE.Mesh(new THREE.SphereGeometry(0.82, 64, 48),
      new THREE.ShaderMaterial({ uniforms, vertexShader: CORE_VERTEX, fragmentShader: CORE_FRAGMENT })))

    // the reactor: ten coils in a housing, tilted back a little so it reads as a solid thing
    const reactor = new THREE.Group()
    const coil = new THREE.BoxGeometry(0.62, 0.34, 0.42)
    const edges = new THREE.EdgesGeometry(coil)
    const coils = []
    for (let i = 0; i < 10; i++) {
      const a = (i / 10) * Math.PI * 2
      const block = new THREE.Mesh(coil, tint(0.16))
      block.position.set(Math.cos(a) * 1.62, Math.sin(a) * 1.62, 0)
      block.rotation.z = a + Math.PI / 2
      const line = new THREE.LineSegments(edges, new THREE.LineBasicMaterial({ color: accent, transparent: true, opacity: 0.8 }))
      tinted.push(line.material)
      block.add(line)
      coils.push(block)
      reactor.add(block)
    }
    for (const [radius, tube, opacity] of [[1.24, 0.025, 0.9], [2.02, 0.035, 0.9], [2.12, 0.012, 0.5]]) {
      reactor.add(new THREE.Mesh(new THREE.TorusGeometry(radius, tube, 8, 128), tint(opacity)))
    }
    orb.add(reactor)

    // the iris: eight armour blades that close in when it listens, spin while it works and kick out with the voice
    const blade = new THREE.Shape()
    blade.absarc(0, 0, 3.05, 0.05, 0.62, false)
    blade.absarc(0, 0, 2.36, 0.74, 0.17, true)
    blade.closePath()
    const plate = new THREE.ExtrudeGeometry(blade, { depth: 0.16, bevelEnabled: false, curveSegments: 14 })
    const trim = new THREE.EdgesGeometry(plate, 30)
    const steel = new THREE.MeshBasicMaterial({ color: LOOK.jarvis.armour.clone(), transparent: true, opacity: 0.88 })
    const gold = new THREE.LineBasicMaterial({ color: LOOK.jarvis.edge.clone(), transparent: true, opacity: 0.95 })
    const iris = new THREE.Group()
    const blades = [...Array(8)].map((_, i) => {
      const hinge = new THREE.Group()
      hinge.rotation.z = (i / 8) * Math.PI * 2
      const b = new THREE.Mesh(plate, steel)
      b.add(new THREE.LineSegments(trim, gold))
      hinge.add(b)
      iris.add(hinge)
      return b
    })
    orb.add(iris)
    let shut = 0

    // Friday's heart is not a machine but a crystal: a lattice in a lattice, with three sparks around it
    const crystal = new THREE.Group()
    const lattices = [[1.95, 1], [1.4, 0]].map(([size, detail]) => {
      const lattice = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.IcosahedronGeometry(size, detail)), new THREE.LineBasicMaterial({ color: accent, transparent: true, opacity: 0.85 }))
      tinted.push(lattice.material)
      crystal.add(lattice)
      return lattice
    })
    const sparks = [0, 1, 2].map(() => {
      const spark = new THREE.Mesh(new THREE.OctahedronGeometry(0.17), new THREE.MeshBasicMaterial({ color: LOOK.friday.edge }))
      crystal.add(spark)
      return spark
    })
    orb.add(crystal)
    let change = live.current.persona === 'friday' ? 1 : 0 // 0 is Jarvis, 1 is Friday

    // three gimbal rings with tick marks, each turning on its own axis
    const rings = [[3.35, 96, [0.5, 0, 0.2]], [3.6, 60, [-0.4, 0.5, 0]], [3.9, 144, [1.25, 0.1, 0]]].map(([radius, ticks, tilt], n) => {
      const ring = new THREE.Group()
      ring.add(new THREE.Mesh(new THREE.TorusGeometry(radius, 0.01, 6, 160, Math.PI * (n === 1 ? 1.5 : 2)), tint(0.55)))
      const marks = new THREE.InstancedMesh(new THREE.BoxGeometry(0.012, 0.13, 0.012), tint(0.7), ticks)
      const at = new THREE.Object3D()
      for (let i = 0; i < ticks; i++) {
        const a = (i / ticks) * Math.PI * 2
        const long = i % 6 === 0 ? 1.9 : 1
        at.position.set(Math.cos(a) * (radius + 0.09 * long), Math.sin(a) * (radius + 0.09 * long), 0)
        at.rotation.z = a - Math.PI / 2
        at.scale.set(1, long, 1)
        at.updateMatrix()
        marks.setMatrixAt(i, at.matrix)
      }
      ring.add(marks)
      ring.rotation.set(...tilt)
      orb.add(ring)
      return ring
    })

    const wave = new THREE.Mesh(new THREE.RingGeometry(0.97, 1, 128), tint(0))
    orb.add(wave)

    if (!performanceMode) {
      const count = 3200
      const place = new Float32Array(count * 3)
      const seed = new Float32Array(count)
      for (let i = 0; i < count; i++) {
        const y = 1 - (2 * (i + 0.5)) / count
        const r = Math.sqrt(1 - y * y)
        const radius = 4.1 + Math.random() * 0.5
        place.set([Math.cos(i * 2.39996) * r * radius, y * radius, Math.sin(i * 2.39996) * r * radius], i * 3)
        seed[i] = Math.random()
      }
      const shell = new THREE.BufferGeometry()
      shell.setAttribute('position', new THREE.BufferAttribute(place, 3))
      shell.setAttribute('aSeed', new THREE.BufferAttribute(seed, 1))
      orb.add(new THREE.Points(shell, new THREE.ShaderMaterial({ uniforms, vertexShader: SHELL_VERTEX, fragmentShader: SHELL_FRAGMENT,
        transparent: true, depthWrite: false, blending: THREE.AdditiveBlending })))
      const dust = new Float32Array(700 * 3).map((_, i) => (i % 3 === 2 ? Math.random() * 36 - 32 : (Math.random() - 0.5) * [60, 34][i % 3]))
      const far = new THREE.BufferGeometry()
      far.setAttribute('position', new THREE.BufferAttribute(dust, 3))
      const motes = new THREE.PointsMaterial({ size: 0.05, color: accent, transparent: true, opacity: 0.5, depthWrite: false })
      tinted.push(motes)
      scene.add(new THREE.Points(far, motes))
    }
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(90, 90), new THREE.ShaderMaterial({ uniforms, transparent: true, depthWrite: false,
      vertexShader: 'varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
      fragmentShader: FLOOR_FRAGMENT }))
    floor.rotation.x = -Math.PI / 2
    floor.position.y = -6
    scene.add(floor)

    let composer
    if (!performanceMode) {
      composer = new EffectComposer(renderer)
      composer.addPass(new RenderPass(scene, camera))
      composer.addPass(new UnrealBloomPass(new THREE.Vector2(512, 512), 0.5, 0.35, 0.28))
      composer.addPass(new OutputPass())
    }

    const resize = () => {
      const { clientWidth: w, clientHeight: h } = host
      renderer.setSize(w, h)
      composer?.setSize(w, h)
      camera.aspect = w / Math.max(h, 1)
      camera.updateProjectionMatrix()
    }
    const observer = new ResizeObserver(resize)
    observer.observe(host)
    resize()

    const look = { x: 0, y: 0 }
    let moved = 0
    const move = (e) => {
      moved = performance.now()
      look.x = e.clientX / window.innerWidth - 0.5
      look.y = e.clientY / window.innerHeight - 0.5
    }
    window.addEventListener('pointermove', move)
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches

    let frame
    let energy = 0
    let spin = 0
    let back = 0
    let pulse = live.current.pulse
    let ripple = 1
    let frames = 0
    let late = 0
    let slow = 0
    let quality = 3 // steps down by itself on a PC that cannot keep up
    let last = performance.now()
    let since = last
    let due = 0
    const draw = () => {
      frame = requestAnimationFrame(draw)
      const now = performance.now()
      // A screen of 144 Hz would draw this 144 times a second for hours, and hearing and speaking need the same graphics card.
      const lively = ['listening', 'thinking', 'speaking'].includes(live.current.state) || live.current.busy || ripple < 1 || energy > 0.09 || now - moved < 2500
      if (document.hidden || now < due) return
      if (now - due > 25) late += 1
      due = Math.max(now, due + 1000 / (lively ? (performanceMode ? 24 : 40) : document.hasFocus() && !performanceMode ? 20 : 12))
      const dt = Math.min(0.1, (now - last) / 1000)
      last = now
      const { level, speech, state, busy, halted, persona, stage } = live.current
      const thinking = state === 'thinking' || busy
      const target = halted ? 0.05 : Math.max(state === 'speaking' ? 0.12 + speech : 0, state === 'listening' ? 0.12 + level : 0, thinking ? 0.22 : 0.05)
      energy += (target - energy) * Math.min(1, dt * 12)
      const pace = halted ? 0 : calm ? 0.15 : 0.35 + energy * 1.6 + (thinking ? 1.8 : 0)
      spin += dt * pace
      uniforms.uTime.value += dt * (halted ? 0.1 : calm ? 0.3 : 1)
      uniforms.uEnergy.value = energy
      uniforms.uTight.value += ((state === 'listening' ? 0.84 : 1) - uniforms.uTight.value) * Math.min(1, dt * 5)
      const style = LOOK[persona] || LOOK.jarvis
      accent.lerp(halted ? ALARM : style.accent, Math.min(1, dt * 3))
      scene.background.lerp(style.deep, Math.min(1, dt * 3))
      scene.fog.color.copy(scene.background)
      gold.color.lerp(style.edge, Math.min(1, dt * 3))
      change += ((persona === 'friday' ? 1 : 0) - change) * Math.min(1, dt * 4)
      reactor.visible = change < 0.98
      reactor.scale.setScalar(Math.max(0.001, 1 - change))
      crystal.visible = change > 0.02
      crystal.scale.setScalar(Math.max(0.001, change))
      lattices[0].rotation.set(spin * 0.5, spin * 0.8, 0)
      lattices[1].rotation.set(-spin * 0.9, 0, spin * 0.7)
      sparks.forEach((s, i) => {
        const a = spin * (1.5 + i * 0.35) + (i * Math.PI * 2) / 3
        s.position.set(Math.cos(a) * 2.15, Math.sin(a) * 2.15 * Math.cos(i * 1.1), Math.sin(a) * 2.15 * Math.sin(i * 1.1))
        s.scale.setScalar(1 + energy * 1.5)
      })
      tinted.forEach((m) => m.color.copy(accent))

      reactor.rotation.set(Math.sin(spin * 0.4) * 0.22, Math.cos(spin * 0.33) * 0.28, spin * 0.25)
      coils.forEach((c, i) => {
        const lit = thinking ? Math.max(0, Math.sin(spin * 3 - (i / 10) * Math.PI * 2)) : 0.25 + energy
        c.material.opacity = 0.1 + lit * 0.55
        c.scale.z = 1 + lit * 0.5
      })
      shut += ((state === 'listening' ? 1 : 0) - shut) * Math.min(1, dt * 9)
      steel.color.lerp(halted ? ALARM : style.armour, Math.min(1, dt * 3))
      iris.rotation.set(Math.sin(spin * 0.4) * 0.12, Math.cos(spin * 0.33) * 0.16, spin * 0.42 * (change * 2.4 - 1))
      blades.forEach((b, i) => {
        const kick = state === 'speaking' ? speech * 0.7 * (0.5 + 0.5 * Math.sin(uniforms.uTime.value * 9 + i * 2.4)) : thinking ? 0.12 + 0.12 * Math.sin(spin * 4 + i * 0.8) : 0.05
        const out = kick - shut * 0.24
        b.position.set(Math.cos(0.36) * out, Math.sin(0.36) * out, 0)
        b.rotation.z = shut * 0.3
        b.rotation.y = change * 0.95 // Friday's blades open like petals
      })
      rings[0].rotation.z = spin * 0.5
      rings[1].rotation.y = 0.5 + spin * 0.36
      rings[2].rotation.x = 1.25 + Math.sin(spin * 0.22) * 0.4
      rings[2].rotation.z = -spin * 0.2

      if (pulse !== live.current.pulse) { // woken up, or an alert: one ripple outwards
        pulse = live.current.pulse
        ripple = 0
      }
      ripple = Math.min(1, ripple + dt * 1.1)
      wave.scale.setScalar(1 + ripple * 9)
      wave.material.opacity = (1 - ripple) ** 2 * 0.9

      back += ((stage ? 1 : 0) - back) * Math.min(1, dt * 3) // make room when something is on the stage
      orb.position.set(0, 1.9 + back * 2.6, -back * 9)
      camera.position.set(camera.position.x + (look.x * 1.6 - camera.position.x) * 0.05, camera.position.y + (-look.y * 1.1 - camera.position.y) * 0.05, 13.5)
      camera.lookAt(0, 0, 0)
      if (composer && quality > 1) composer.render()
      else renderer.render(scene, camera)
      frames += 1
      if (now - since > 1000) {
        const fps = Math.round((frames * 1000) / (now - since))
        document.documentElement.dataset.fps = String(fps)
        slow = late > frames / 2 && now - since < 1500 ? slow + 1 : 0 // a longer gap means the window was asleep
        if (slow >= 4 && quality > 1) {
          quality -= 1
          slow = 0
          if (quality === 2) {
            document.documentElement.dataset.lite = 'on' // the frosted glass is the costliest part
            renderer.setPixelRatio(1)
            composer?.setPixelRatio(1)
            resize()
          }
        }
        frames = late = 0
        since = now
      }
    }
    draw()

    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      window.removeEventListener('pointermove', move)
      scene.traverse((o) => {
        o.geometry?.dispose()
        o.material?.dispose()
      })
      composer?.dispose()
      renderer.dispose()
      renderer.domElement.remove()
    }
  }, [live, performanceMode])

  return <div className="scene" ref={mount} aria-hidden="true" />
}
