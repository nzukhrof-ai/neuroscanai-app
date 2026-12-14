import { defineConfig, devices } from "@playwright/test";

// Browser tests. For now only the design-review screenshots (M4 commit 3); the CI suite against a
// fake API follows in commit 5. Runs against the app through Caddy, so pages carry their real
// security headers. The mkcert certificate is trusted by the system, so HTTPS errors are not ignored.
export default defineConfig({
  testDir: "e2e",
  outputDir: "test-results",
  reporter: "list",
  fullyParallel: false,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "https://localhost:8443",
    trace: "off",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 },
    },
  ],
});
