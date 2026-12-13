# NeuroScanAI frontend

Next.js (App Router, TypeScript strict), Tailwind CSS. Design rules: `../docs/DESIGN.md`.

```
npm ci              # install exact versions from package-lock.json
npm run dev         # http://localhost:3000
npm run lint        # eslint, zero warnings allowed
npm run typecheck   # TypeScript
npm test            # Vitest
npm run build       # production build
```

Next.js telemetry should be off on every machine: `npx next telemetry disable` (CI sets `NEXT_TELEMETRY_DISABLED=1`).
