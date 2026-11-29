# V5 Society Lobby Plan

- [x] Add `comment_count` and `list_recent_public_discussions` in SQLite repository, service, and `GET /api/v1/discussions/recent` route.
- [x] Add backend integration tests covering public-only filtering, viewer isolation, `updated_at` order, 5-item cap, comment counts, empty state, and `GET /api/v1/discussions` compatibility.
- [x] Add `listRecentPublicDiscussions` + types in `apps/web/src/lib/` and update `apps/web/tests/`.
- [x] Redesign `apps/web/src/pages/HomePage.tsx` as Society Lobby (minimal header, editorial hero + ambient SVG, composer card, recent public conversations list with loading/empty/error states, View history trigger).
- [x] Verify desktop (`1440x900`) & mobile browser rendering, run full checks + Ponytail review, update track `[x]`, commit, and push cleanly.
