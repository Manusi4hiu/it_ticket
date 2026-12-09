# Frontend verification

Run from `frontend/`:

- `pnpm build`: production React Router SSR build and injected service worker.
- `pnpm typecheck`: route type generation and TypeScript checks.
- `node tests/pwa-browser.mjs`: production HTTP redirects, manifest/assets, service-worker scope migration and offline navigation. Starts and stops its own local production server; requires Playwright Chromium.
- `node tests/submit-browser.mjs`: production submit/tracking regression, mobile layout and service-worker cache/offline checks. Starts its own local frontend and isolated Flask/SQLite test backend; requires `backend/venv/bin/python` and Playwright Chromium.

Production frontend runs at domain root via `react-router-serve`, not Vite preview. A rendered app “Page Not Found” can have HTTP status 200, so check page content as well as status when testing navigation.
