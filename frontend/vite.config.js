import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Public setting, baked into index.html. Same-origin by default, so no environment-specific build is needed.
process.env.VITE_API_BASE ??= '/api'

export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': process.env.DEV_API ?? 'http://localhost:8080' } },
})
