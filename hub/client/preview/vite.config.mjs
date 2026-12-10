import { svelte } from '@sveltejs/vite-plugin-svelte'
import { defineConfig } from 'vite'
import { demoApi } from './demo-api.mjs'

export default defineConfig({
  plugins: [svelte(), {
    name: 'pianobox-demo-api',
    configureServer(server) {
      server.middlewares.use(demoApi())
    },
  }],
  server: { host: '127.0.0.1', port: 8767, strictPort: true },
})
