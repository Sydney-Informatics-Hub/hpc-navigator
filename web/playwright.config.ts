import { defineConfig, devices } from '@playwright/test'

// The built pages served by the real API on the demo cluster (tools/demo_site.py), so the
// strict Content-Security-Policy and the server's own routes are part of every test.
export default defineConfig({
  testDir: './e2e',
  use: { baseURL: 'http://127.0.0.1:4173' },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: 'cd .. && uv run python tools/demo_site.py serve --port 4173 --web web/dist',
    url: 'http://127.0.0.1:4173/api/session',
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
})
