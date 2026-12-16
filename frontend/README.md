# NeuroScanAI frontend

Next.js (App Router, TypeScript strict), Tailwind CSS. Design rules: `../docs/DESIGN.md`.

```
npm ci              # install exact versions from package-lock.json
npm run dev         # 127.0.0.1:3000; open it through Caddy at https://localhost:8443
npm run lint        # eslint, zero warnings allowed
npm run typecheck   # TypeScript
npm test            # Vitest
npm run build       # production build
npm run e2e         # Playwright suite against a fake API (after npm run build)
npm run screenshots # design screenshots, through Caddy
```

Browser tests: `e2e/app/` is the CI suite (`playwright.ci.config.ts`, fake API in
`e2e/support/fake-api.ts`); `e2e/screenshots.spec.ts` and the `e2e/live-*.spec.ts` checks run through Caddy
(`playwright.config.ts`).

Next.js telemetry should be off on every machine: `npx next telemetry disable` (CI sets `NEXT_TELEMETRY_DISABLED=1`).
