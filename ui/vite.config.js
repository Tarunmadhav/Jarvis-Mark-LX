import { cpSync } from 'node:fs'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The hand tracker loads its engine at run time; serve it from this PC, never from a CDN.
const handTracker = { name: 'hand-tracker', closeBundle() {
  for (const file of ['vision_wasm_internal.js', 'vision_wasm_internal.wasm']) cpSync(`node_modules/@mediapipe/tasks-vision/wasm/${file}`, `dist/mediapipe/${file}`)
} }

export default defineConfig({ plugins: [react(), handTracker], base: '/', build: { chunkSizeWarningLimit: 1500 } })
