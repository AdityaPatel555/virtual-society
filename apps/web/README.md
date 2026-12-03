# Virtual Society — Web Frontend (`apps/web`)

Minimalist dark-mode React 19 + TypeScript + Vite + Tailwind CSS v4 application powered by TanStack Router and TanStack Query.

## Prerequisites & Installation

- **Node.js 22+**
- **pnpm** (`12.23.0` declared in [package.json](package.json))

```powershell
pnpm --dir apps/web install --frozen-lockfile
```

## Development Server

When developing the UI interactively against a running FastAPI backend:

```powershell
pnpm --dir apps/web dev
```

Vite serves on `http://127.0.0.1:5173` and proxies `/api/*` and `/health` requests to `http://127.0.0.1:8000` (configured in [vite.config.ts](vite.config.ts)).

## Production Build & FastAPI Serving

```powershell
pnpm --dir apps/web build
```

This outputs the production SPA bundle into `apps/web/dist/`. In unified V1.0 runtime (via `.\scripts\start.ps1` or `uvicorn virtual_society.api.main:app`), FastAPI automatically detects `apps/web/dist/index.html` and serves static assets plus SPA fallback for client routes (`/`, `/d/$discussionId`) from the same `http://127.0.0.1:8000` origin while keeping `/health` and `/api/*` authoritative.

## Tests & Type Checking

Run from the repository root:

```powershell
pnpm --dir apps/web test
pnpm --dir apps/web typecheck
```

`pnpm --dir apps/web test` executes Node's native test runner (`node --experimental-strip-types --test`) across all suites listed in [package.json](package.json): `commentTree.test.ts`, `discussionExport.test.ts`, `minimalClient.test.ts`, `societyLobby.test.ts`, and `viewerBackup.test.ts`.
