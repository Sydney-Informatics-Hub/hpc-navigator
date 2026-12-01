/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The built files ship inside the hpcnav Python package (WP1.9), so researchers never need Node.
export default defineConfig({
  plugins: [react()],
  // `npm run dev` next to `hpcnav serve`: the API answers on 127.0.0.1:8765
  server: {
    proxy: { '/api': { target: 'http://127.0.0.1:8765' } },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test-setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
