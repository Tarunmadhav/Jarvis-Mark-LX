// Full-screen background: particle field, drifting wireframe geometry and the arc-reactor orb.
import { useEffect, useRef } from 'react'
import * as THREE from 'three'

const CYAN = 0x39d5ff

function glow(color) {
  const c = document.createElement('canvas')
  c.width = c.height = 128
  const g = c.getContext('2d')
  const fade = g.createRadialGradient(64, 64, 0, 64, 64, 64)
  fade.addColorStop(0, 'rgba(255,255,255,1)')
  fade.addColorStop(0.2, color)
  fade.addColorStop(1, 'rgba(0,0,0,0)')
  g.fillStyle = fade
  g.fillRect(0, 0, 128, 128)
  return new THREE.CanvasTexture(c)
}

const additive = (opacity, color = CYAN) =>
  ({ color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false })

export default function Scene({ live, performanceMode }) {
  const mount = useRef(null)

  useEffect(() => {
    const host = mount.current
    let renderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: !performanceMode, alpha: true, powerPreference: 'high-performance' })
    } catch {
      return undefined // no WebGL: the HUD still works over the plain background
    }
    renderer.setPixelRatio(performanceMode ? 1 : Math.min(window.devicePixelRatio, 2))
    host.appendChild(renderer.domElement)
    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(55, 1, 0.1, 200)
    camera.position.z = 14

    // orb: core, halo, segmented rings and spokes
    const orb = new THREE.Group()
    const core = new THREE.Mesh(new THREE.SphereGeometry(0.75, 32, 32), new THREE.MeshBasicMaterial(additive(0.9, 0xbdf3ff)))
    const halo = new THREE.Sprite(new THREE.SpriteMaterial({ map: glow('rgba(57,213,255,0.55)'), ...additive(0.9, 0xffffff) }))
    halo.scale.setScalar(6)
    orb.add(core, halo)
    const rings = [[1.25, 0.05, 12, 0.72], [1.75, 0.02, 3, 0.9], [2.2, 0.09, 24, 0.55], [2.75, 0.015, 5, 0.8]]
      .map(([radius, tube, segments, fill]) => {
        const ring = new THREE.Group()
        for (let i = 0; i < segments; i++) {
          const arc = new THREE.Mesh(new THREE.TorusGeometry(radius, tube, 8, 48, (Math.PI * 2 * fill) / segments),
            new THREE.MeshBasicMaterial(additive(0.75)))
          arc.rotation.z = (i / segments) * Math.PI * 2
          ring.add(arc)
        }
        orb.add(ring)
        return ring
      })
    scene.add(orb)

    const drifting = []
    let particles
    if (!performanceMode) {
      const count = 1800
      const positions = new Float32Array(count * 3)
      for (let i = 0; i < count; i++) {
        positions.set([(Math.random() - 0.5) * 50, (Math.random() - 0.5) * 30, (Math.random() - 0.5) * 30 - 4], i * 3)
      }
      const geometry = new THREE.BufferGeometry()
      geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3))
      particles = new THREE.Points(geometry, new THREE.PointsMaterial({ size: 0.06, ...additive(0.6) }))
      scene.add(particles)
      const shapes = [new THREE.IcosahedronGeometry(1.6, 0), new THREE.OctahedronGeometry(1.2, 0),
        new THREE.TorusKnotGeometry(0.9, 0.25, 48, 6), new THREE.DodecahedronGeometry(1.3, 0)]
      const spots = [[-10, 4, -6], [10, -3, -5], [-8, -5, -8], [9, 5, -9]]
      shapes.forEach((shape, i) => {
        const mesh = new THREE.LineSegments(new THREE.WireframeGeometry(shape), new THREE.LineBasicMaterial(additive(0.18)))
        mesh.position.set(...spots[i])
        drifting.push(mesh)
        scene.add(mesh)
      })
    }

    const resize = () => {
      const { clientWidth: w, clientHeight: h } = host
      renderer.setSize(w, h)
      camera.aspect = w / Math.max(h, 1)
      camera.updateProjectionMatrix()
    }
    const observer = new ResizeObserver(resize)
    observer.observe(host)
    resize()

    let frame
    let energy = 0
    let frames = 0
    let since = performance.now()
    const clock = new THREE.Clock()
    const draw = () => {
      frame = requestAnimationFrame(draw)
      const t = clock.getElapsedTime()
      const { level, state, busy, halted } = live.current
      const target = Math.max(level, state === 'speaking' ? 0.35 + 0.25 * Math.abs(Math.sin(t * 9)) : 0,
        state === 'thinking' || busy ? 0.3 : 0, state === 'listening' ? 0.2 : 0)
      energy += (target - energy) * 0.15
      const color = halted ? 0xff4747 : CYAN
      core.material.color.set(halted ? 0xff8a8a : 0xbdf3ff)
      halo.material.color.set(halted ? 0xff5555 : 0xffffff)
      core.scale.setScalar(1 + energy * 0.7 + Math.sin(t * 2) * 0.04)
      halo.scale.setScalar(5.5 + energy * 5)
      rings.forEach((ring, i) => {
        ring.rotation.z = (i % 2 ? -1 : 1) * t * (0.15 + i * 0.07 + energy)
        ring.rotation.x = Math.sin(t * 0.3 + i) * 0.25
        ring.children.forEach((arc) => arc.material.color.set(color))
      })
      drifting.forEach((mesh, i) => {
        mesh.rotation.x = t * 0.08 * (i + 1)
        mesh.rotation.y = t * 0.06
        mesh.position.y += Math.sin(t * 0.4 + i) * 0.003
      })
      if (particles) particles.rotation.y = t * 0.012
      renderer.render(scene, camera)
      frames += 1
      if (performance.now() - since > 1000) {
        document.documentElement.dataset.fps = String(frames)
        frames = 0
        since = performance.now()
      }
    }
    draw()

    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      scene.traverse((o) => {
        o.geometry?.dispose()
        o.material?.map?.dispose()
        o.material?.dispose()
      })
      renderer.dispose()
      renderer.domElement.remove()
    }
  }, [live, performanceMode])

  return <div className="scene" ref={mount} aria-hidden="true" />
}
