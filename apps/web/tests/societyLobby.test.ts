import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { listRecentPublicDiscussions } from "../src/lib/api.ts";
import { formatCommentCount } from "../src/lib/format.ts";

describe("Society Lobby helpers and recent-public API client", () => {
  it("formats singular, zero, and plural comment counts", () => {
    assert.equal(formatCommentCount(undefined), "0 comments");
    assert.equal(formatCommentCount(0), "0 comments");
    assert.equal(formatCommentCount(1), "1 comment");
    assert.equal(formatCommentCount(8), "8 comments");
    assert.equal(formatCommentCount(-3), "0 comments");
  });

  it("calls /api/v1/discussions/recent with limit clamped to 1..5", async () => {
    const requestedUrls: string[] = [];
    const originalFetch = globalThis.fetch;

    globalThis.fetch = (async (input: string | URL | Request) => {
      requestedUrls.push(String(input));
      return new Response(
        JSON.stringify({
          items: [
            {
              id: "pub-1",
              question: "Are we becoming too dependent on automation?",
              visibility: "public",
              status: "completed",
              created_at: "2026-11-29T10:00:00Z",
              updated_at: "2026-11-29T11:00:00Z",
              comment_count: 6,
            },
          ],
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        },
      );
    }) as typeof fetch;

    try {
      const defaultRes = await listRecentPublicDiscussions();
      assert.equal(defaultRes.items[0]?.comment_count, 6);

      await listRecentPublicDiscussions(25);
      await listRecentPublicDiscussions(0);

      assert.ok(requestedUrls[0]?.endsWith("/api/v1/discussions/recent?limit=5"));
      assert.ok(requestedUrls[1]?.endsWith("/api/v1/discussions/recent?limit=5"));
      assert.ok(requestedUrls[2]?.endsWith("/api/v1/discussions/recent?limit=5"));

      await listRecentPublicDiscussions(3);
      await listRecentPublicDiscussions(-2);
      assert.ok(requestedUrls[3]?.endsWith("/api/v1/discussions/recent?limit=3"));
      assert.ok(requestedUrls[4]?.endsWith("/api/v1/discussions/recent?limit=1"));
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
