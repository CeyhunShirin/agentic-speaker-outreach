import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://127.0.0.1',
    httpCredentials: {
      username: process.env.E2E_BASIC_AUTH_USER ?? 'admin',
      password: process.env.E2E_BASIC_AUTH_PASSWORD ?? 'e2e-secret',
    },
    channel: 'msedge',
    headless: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
})
