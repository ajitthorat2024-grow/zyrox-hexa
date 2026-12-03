import { defineConfig, devices } from "@playwright/test";

/**
 * Sign in against the real API and database (everything else on the screens is still sample data).
 * Needs Postgres running and migrated: `make up migrate`.
 */
const WEB = 3200;
const API = 8100;

export default defineConfig({
  testDir: "./e2e-real",
  // One browser at a time: an authenticator code works once, and lockouts are per user.
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? "github" : "list",
  globalSetup: "./e2e-real/seed.ts",
  use: { baseURL: `http://localhost:${WEB}`, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `uv run uvicorn apps.api.main:app --port ${API}`,
      cwd: "../..",
      url: `http://localhost:${API}/healthz`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `pnpm exec next build && pnpm exec next start --port ${WEB}`,
      url: `http://localhost:${WEB}/login`,
      env: {
        NEXT_PUBLIC_API_MOCKING: "auth",
        API_ORIGIN: `http://localhost:${API}`,
        NEXT_TELEMETRY_DISABLED: "1",
      },
      reuseExistingServer: false,
      timeout: 240_000,
    },
  ],
});
