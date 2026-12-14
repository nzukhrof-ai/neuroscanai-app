import { defineConfig, devices } from "@playwright/test";

// Browser checks on the owner's machine, through Caddy, so pages carry their real security
// headers: the design-review screenshots and the live account check (E2E_LIVE=1). The mkcert
// certificate is trusted by the system, so HTTPS errors are not ignored. The CI suite against a
// fake API has its own configuration, playwright.ci.config.ts (e2e/app).
export default defineConfig({
  testDir: "e2e",
  testIgnore: ["app/**"],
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
