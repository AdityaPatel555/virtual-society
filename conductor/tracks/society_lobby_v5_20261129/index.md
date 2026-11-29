# Track: Society Lobby V5 (`society_lobby_v5_20261129`)

## Objective

Redesign the Virtual Society homepage from a chatbot-like centered input into an understated Society Lobby—with an editorial hero, restrained ambient visual, discussion composer with preserved visibility notices, and a live recent public discussions list backed by `GET /api/v1/discussions/recent?limit=5`.

## Scope

- **Backend:** Extend `DiscussionSummary` / `DiscussionSummaryOut` with `comment_count`, implement `list_recent_public_discussions(viewer_id, limit)` (strictly `visibility='public'`, scoped to `creator_id = viewer_id`, sorted by `updated_at DESC`, clamped `1..5`, counting non-question comments via SQL), and expose `GET /api/v1/discussions/recent`.
- **Frontend:** Add `listRecentPublicDiscussions(limit = 5)`, integrate TanStack Query on [HomePage.tsx](../../../apps/web/src/pages/HomePage.tsx), redesign homepage layout (minimal header, two-column hero + ambient roundtable SVG, composer card, recent public conversations with skeleton/empty/error states, "View history" wired to existing `HistoryDrawer`), keeping [DiscussionPage.tsx](../../../apps/web/src/pages/DiscussionPage.tsx) completely untouched.
- **Verification:** Add backend integration tests for recent public filtering, counts, viewer isolation, sorting, limit enforcement, and history compatibility; run desktop (`1440x900`) and mobile browser checks; run Ponytail simplification review; commit and push to `origin/main`.

## Status

- **State:** Completed (`[x]`)
- **Started:** 2026-11-29
- **Completed:** 2026-11-29
