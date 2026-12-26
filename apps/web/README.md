# Web

The interface of PBO: React, TypeScript and Vite. The API serves the built pages.

```bash
npm ci
npm run dev      # http://localhost:5173, sends /api to localhost:8000
npm run build
npm test
```

- `src/views`: the pages; `src/setup`: the first-run wizard; `src/runs`: the window of a run.
- `src/styles/<style>`: what is specific to each of the four styles
  ([DESIGN.md](../../docs/DESIGN.md)).
- `src/i18n.ts`, `src/i18nDirect.ts`: every text, in English and French.
