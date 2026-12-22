// 3D memory graph: nodes are memories, edges are similarity. Drag to rotate, wheel to zoom, click a node.
import { useEffect, useRef } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'

export const COLORS = { fact: '#39d5ff', preference: '#ffb347', project: '#7dff9a', person: '#ff7bd5',
  recurring: '#c49bff', action: '#8aa0b8', summary: '#ffffff' }

// Small force layout: edges pull, all nodes push apart.
export function layout(nodes, edges, rounds = 120) {
  const points = nodes.map((_, i) => {
    const y = 1 - (2 * (i + 0.5)) / nodes.length
    const r = Math.sqrt(1 - y * y)
    return new THREE.Vector3(Math.cos(i * 2.4) * r, y, Math.sin(i * 2.4) * r).multiplyScalar(5)
  })
  const index = new Map(nodes.map((n, i) => [n.id, i]))
  const delta = new THREE.Vector3()
  for (let round = 0; round < rounds; round++) {
    const force = points.map((p) => p.clone().multiplyScalar(-0.01))
    for (let i = 0; i < points.length; i++) {
      for (let j = i + 1; j < points.length; j++) {
        delta.subVectors(points[i], points[j])
        const push = delta.multiplyScalar(0.6 / Math.max(delta.lengthSq(), 0.3))
        force[i].add(push)
        force[j].sub(push)
      }
    }
    for (const e of edges) {
      const a = index.get(e.a)
      const b = index.get(e.b)
      delta.subVectors(points[b], points[a]).multiplyScalar(0.03 * e.weight)
      force[a].add(delta)
      force[b].sub(delta)
    }
    points.forEach((p, i) => p.add(force[i].clampLength(0, 0.5)))
  }
  return points
}

export default function Graph({ graph, onPick }) {
  const mount = useRef(null)

  useEffect(() => {
    const host = mount.current
    let renderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
    } catch {
      return undefined
    }
    renderer.setSize(host.clientWidth, host.clientHeight)
    host.appendChild(renderer.domElement)
    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(50, host.clientWidth / Math.max(host.clientHeight, 1), 0.1, 200)
    camera.position.z = 16
    const controls = new OrbitControls(camera, renderer.domElement)
    controls.autoRotate = true
    controls.enableDamping = true

    const points = layout(graph.nodes, graph.edges)
    const sphere = new THREE.SphereGeometry(0.28, 16, 16)
    const meshes = graph.nodes.map((node, i) => {
      const mesh = new THREE.Mesh(sphere, new THREE.MeshBasicMaterial({ color: COLORS[node.type] || '#39d5ff' }))
      mesh.position.copy(points[i])
      mesh.userData = node
      scene.add(mesh)
      return mesh
    })
    const index = new Map(graph.nodes.map((n, i) => [n.id, i]))
    const lines = new THREE.BufferGeometry().setFromPoints(
      graph.edges.flatMap((e) => [points[index.get(e.a)], points[index.get(e.b)]]))
    scene.add(new THREE.LineSegments(lines, new THREE.LineBasicMaterial({ color: 0x39d5ff, transparent: true, opacity: 0.3 })))

    const ray = new THREE.Raycaster()
    let down = null
    const press = (e) => { down = [e.clientX, e.clientY] }
    const release = (e) => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4) return // that was a drag
      const box = renderer.domElement.getBoundingClientRect()
      ray.setFromCamera(new THREE.Vector2(((e.clientX - box.left) / box.width) * 2 - 1,
        -((e.clientY - box.top) / box.height) * 2 + 1), camera)
      const hit = ray.intersectObjects(meshes)[0]
      meshes.forEach((m) => m.scale.setScalar(m === hit?.object ? 1.8 : 1))
      controls.autoRotate = !hit
      onPick(hit ? hit.object.userData : null)
    }
    renderer.domElement.addEventListener('pointerdown', press)
    renderer.domElement.addEventListener('pointerup', release)

    let frame
    const draw = () => {
      frame = requestAnimationFrame(draw)
      controls.update()
      renderer.render(scene, camera)
    }
    draw()
    const observer = new ResizeObserver(() => {
      renderer.setSize(host.clientWidth, host.clientHeight)
      camera.aspect = host.clientWidth / Math.max(host.clientHeight, 1)
      camera.updateProjectionMatrix()
    })
    observer.observe(host)

    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      controls.dispose()
      scene.traverse((o) => { o.geometry?.dispose(); o.material?.dispose() })
      renderer.dispose()
      renderer.domElement.remove()
    }
  }, [graph, onPick])

  return <div className="graph-canvas" ref={mount} role="img" aria-label={`Memory graph with ${graph.nodes.length} memories`} />
}
