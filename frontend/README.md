# NeuroScanAI frontend

Next.js (App Router, TypeScript strict), Tailwind CSS. Design rules: `../docs/DESIGN.md`.

```
npm ci              # install exact versions from package-lock.json
npm run dev         # 127.0.0.1:3000; open it through Caddy at https://localhost:8443
npm run dev:fake    # the same pages on made-up data, without the backend (see below)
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

## Every page on made-up data

`npm run dev:fake` opens the real frontend in your installed Chrome, with live reload. The backend, worker, models and
Caddy are not needed: a fake API inside that browser window answers every call. For UI work only.

- It uses `npm run dev` if that already runs on port 3000 and leaves it running. Otherwise it starts it, and stops it
  at the end.
- Close the window to stop. Every change you made (deleted scans, approvals, uploads) is then forgotten.
- You are signed in as `clinician@example.com`. To see the Admin and Research pages, sign out and sign in as
  `admin@example.com` or `researcher@example.com`. The terminal shows the password and the authenticator code.
  These two accounts have no scans, so they also show the empty pages.
- The newest five analyses: still running (it never finishes), 3D tumor with report, uncertain 2D image, no tumor, not
  accepted. Older ones in the History: choosing series, an approved report, checks that disagree, a failed analysis, a
  study without T2, and more.
- An upload is not read. A 2D image, a 3D study and a whole examination each lead to a ready-made result.
- Not covered: creating an account, confirming an email address and resetting a password (the pages open, but sending
  the form gives "Not found."). The PDF and the data export are dummy files that do not open.

The data is made in `e2e/support/fake-app.ts`, the window is opened by `e2e/dev/fake.dev.ts` with
`playwright.dev.config.ts`. CI and the other test configurations do not run it.

Next.js telemetry should be off on every machine: `npx next telemetry disable` (CI sets `NEXT_TELEMETRY_DISABLED=1`).
