import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  ApiError,
  buildApiUrl,
  buildDiscussionStreamUrl,
  createDiscussion,
  getApiBaseUrl,
  getDiscussion,
  listDiscussions,
  postComment,
  resumeDiscussion,
  stopDiscussion,
} from "../src/lib/api.ts";
import {
  DISCLOSURE_STORAGE_KEY,
  DISCLOSURE_TEXT,
  PRIVATE_VISIBILITY_NOTICE,
  PUBLIC_VISIBILITY_NOTICE,
} from "../src/lib/constants.ts";
import {
  applyDiscussionSseEvent,
  extractKnownHandles,
  getVisibleComments,
  mergeDiscussionMessage,
  type DiscussionStreamState,
} from "../src/lib/discussionState.ts";
import {
  applyMentionSuggestion,
  filterHandles,
  findMentionQuery,
  formatAuthorHandle,
  formatRelativeTime,
  formatVisibilityLabel,
} from "../src/lib/format.ts";
import type { DiscussionDetail, DiscussionMessage } from "../src/lib/types.ts";
import { getOrCreateViewerId, VIEWER_ID_STORAGE_KEY } from "../src/lib/viewer.ts";

function makeMemoryStorage() {
  const store = new Map<string, string>();
  return {
    getItem(key: string) {
      return store.get(key) ?? null;
    },
    setItem(key: string, value: string) {
      store.set(key, value);
    },
  };
}

function makeMessage(
  overrides: Partial<DiscussionMessage> & Pick<DiscussionMessage, "id" | "sequence_number">,
): DiscussionMessage {
  return {
    discussion_id: "disc-1",
    author_handle: "maya_builds",
    author_type: "inhabitant",
    content: "Test comment",
    phase: "initial",
    created_at: "2026-11-28T10:00:00Z",
    ...overrides,
  };
}

function makeDiscussion(overrides: Partial<DiscussionDetail> = {}): DiscussionDetail {
  return {
    id: "disc-1",
    question: "Should universities allow AI in intro CS?",
    visibility: "public",
    status: "running",
    created_at: "2026-11-28T10:00:00Z",
    updated_at: "2026-11-28T10:00:00Z",
    notice: null,
    error: null,
    messages: [],
    available_handles: ["maya_builds", "hlindqvist_cs", "devon_sophomore"],
    ...overrides,
  };
}

describe("Minimal UI disclosure & copy constants", () => {
  it("preserves exact §4.6 disclosure key, text, and visibility sentences", () => {
    assert.equal(DISCLOSURE_STORAGE_KEY, "vs_disclosure_accepted_v1");
    assert.equal(
      DISCLOSURE_TEXT,
      "Virtual Society is a simulated society populated by fictional AI inhabitants. Each has an individual personality, knowledge, memories and evolving beliefs. Their discussions are AI-generated and are not conversations between real people.",
    );
    assert.equal(
      PUBLIC_VISIBILITY_NOTICE,
      "Public discussions become part of the shared society's history.",
    );
    assert.equal(
      PRIVATE_VISIBILITY_NOTICE,
      "Private discussions remain visible only to you and never alter shared society memories or beliefs.",
    );
  });
});

describe("Viewer identity persistence", () => {
  it("creates and reuses stable viewer_id under vs_viewer_id_v1", () => {
    const storage = makeMemoryStorage();
    const first = getOrCreateViewerId(storage);
    const second = getOrCreateViewerId(storage);

    assert.ok(first.length >= 16);
    assert.equal(first, second);
    assert.equal(storage.getItem(VIEWER_ID_STORAGE_KEY), first);
  });
});

describe("Formatting & @mention helpers", () => {
  it("formats author handles, visibility labels, and relative timestamps", () => {
    assert.equal(formatAuthorHandle("maya_builds"), "u/maya_builds");
    assert.equal(formatAuthorHandle("u/you"), "u/you");
    assert.equal(formatAuthorHandle("@kenji_oss"), "u/kenji_oss");
    assert.equal(formatVisibilityLabel("public"), "Public");
    assert.equal(formatVisibilityLabel("private"), "Private");

    const baseMs = Date.parse("2026-11-28T10:05:00Z");
    assert.equal(formatRelativeTime("2026-11-28T10:04:40Z", baseMs), "just now");
    assert.equal(formatRelativeTime("2026-11-28T10:03:00Z", baseMs), "2 min ago");
    assert.equal(formatRelativeTime("2026-11-28T08:05:00Z", baseMs), "2 hrs ago");
  });

  it("detects and applies @mention suggestions cleanly", () => {
    const match = findMentionQuery("Hello @may", 10);
    assert.deepEqual(match, { start: 6, end: 10, query: "may" });

    assert.equal(findMentionQuery("email test@example.com", 15), null);

    const filtered = filterHandles(["maya_builds", "hlindqvist_cs", "devon_sophomore"], "may");
    assert.deepEqual(filtered, ["maya_builds"]);

    assert.ok(match);
    const applied = applyMentionSuggestion("Hello @may", match, "maya_builds");
    assert.equal(applied.nextText, "Hello @maya_builds ");
    assert.equal(applied.nextCursorPos, "Hello @maya_builds ".length);
  });
});

describe("Discussion stream state & SSE reducer", () => {
  it("filters out question phase, deduplicates messages, and preserves chronological order", () => {
    const mQuestion = makeMessage({
      id: "q-0",
      sequence_number: 0,
      author_handle: "you",
      author_type: "human",
      phase: "question",
      content: "Original question",
    });
    const m2 = makeMessage({ id: "m-2", sequence_number: 2, author_handle: "hlindqvist_cs" });
    const m1 = makeMessage({ id: "m-1", sequence_number: 1, author_handle: "maya_builds" });

    const merged = mergeDiscussionMessage(
      mergeDiscussionMessage([mQuestion, m2], m1),
      { ...m2, content: "Updated comment" },
    );

    const visible = getVisibleComments(merged);
    assert.deepEqual(
      visible.map((m) => m.id),
      ["m-1", "m-2"],
    );
    assert.equal(visible[1]?.content, "Updated comment");
  });

  it("applies typing, message, notice, status, paused, and completed SSE events accurately", () => {
    let state: DiscussionStreamState = {
      discussion: makeDiscussion(),
      typingHandles: [],
    };

    state = applyDiscussionSseEvent(state, "typing", {
      handle: "maya_builds",
      is_typing: true,
    });
    assert.deepEqual(state.typingHandles, ["maya_builds"]);

    state = applyDiscussionSseEvent(state, "notice", {
      notice: "Using local fallback model (gemma3:4b). Responses may be slower or less capable.",
    });
    assert.match(state.discussion.notice ?? "", /gemma3:4b/);

    const incoming = makeMessage({
      id: "m-10",
      sequence_number: 1,
      author_handle: "maya_builds",
      content: "AI scaffolding helps beginners debug syntax errors.",
    });
    state = applyDiscussionSseEvent(state, "message", incoming);
    assert.equal(state.discussion.messages.length, 1);
    assert.deepEqual(state.typingHandles, []);

    state = applyDiscussionSseEvent(state, "typing", {
      handle: "hlindqvist_cs",
      is_typing: true,
    });
    state = applyDiscussionSseEvent(state, "paused", {
      error: "No model is responding right now.",
    });
    assert.equal(state.discussion.status, "paused_no_model");
    assert.equal(state.discussion.error, "No model is responding right now.");
    assert.equal(state.discussion.messages.length, 1);
    assert.deepEqual(state.typingHandles, []);

    state = applyDiscussionSseEvent(state, "status", { status: "running" });
    assert.equal(state.discussion.status, "running");
    assert.equal(state.discussion.error, null);

    state = applyDiscussionSseEvent(state, "completed", { status: "completed" });
    assert.equal(state.discussion.status, "completed");
  });

  it("extracts unique inhabitant handles excluding 'you'", () => {
    const handles = extractKnownHandles(
      makeDiscussion({
        available_handles: ["maya_builds", "you", "hlindqvist_cs"],
        messages: [
          makeMessage({
            id: "m-1",
            sequence_number: 1,
            author_handle: "you",
            author_type: "human",
            phase: "human",
          }),
          makeMessage({
            id: "m-2",
            sequence_number: 2,
            author_handle: "devon_sophomore",
            author_type: "inhabitant",
          }),
        ],
      }),
    );
    assert.deepEqual(handles, ["maya_builds", "hlindqvist_cs", "devon_sophomore"]);
  });
});

describe("API URL & fetch client", () => {
  it("builds API and SSE URLs with viewer_id and last_event_id", () => {
    assert.equal(getApiBaseUrl("http://127.0.0.1:8000/"), "http://127.0.0.1:8000");
    assert.equal(
      buildApiUrl("/api/v1/discussions", "http://127.0.0.1:8000"),
      "http://127.0.0.1:8000/api/v1/discussions",
    );
    assert.equal(
      buildDiscussionStreamUrl("disc 1", {
        viewerId: "viewer-abc",
        lastEventId: 12,
        baseUrl: "",
      }),
      "/api/v1/discussions/disc%201/stream?viewer_id=viewer-abc&last_event_id=12",
    );
  });

  it("attaches X-Viewer-Id header and handles REST endpoints & error statuses", async () => {
    const originalFetch = globalThis.fetch;
    const calls: Array<{ url: string; method: string; headers: Headers; body?: string }> = [];

    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const headers = new Headers(init?.headers);
      calls.push({
        url,
        method: init?.method ?? "GET",
        headers,
        body: typeof init?.body === "string" ? init.body : undefined,
      });

      if (url.endsWith("/forbidden")) {
        return new Response(JSON.stringify({ detail: "Private discussion" }), {
          status: 403,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.endsWith("/api/v1/discussions") && (init?.method ?? "GET") === "GET") {
        return new Response(JSON.stringify({ items: [] }), { status: 200 });
      }

      if (url.endsWith("/stop")) {
        return new Response(JSON.stringify({ id: "disc-1", status: "stopped" }), { status: 200 });
      }

      if (url.endsWith("/comments")) {
        return new Response(
          JSON.stringify(
            makeMessage({
              id: "m-human",
              sequence_number: 5,
              author_handle: "you",
              author_type: "human",
              phase: "human",
              content: "@maya_builds hello",
            }),
          ),
          { status: 201 },
        );
      }

      return new Response(JSON.stringify(makeDiscussion()), { status: 201 });
    }) as typeof fetch;

    try {
      await createDiscussion({ question: "Test?", visibility: "private" });
      await listDiscussions();
      const comment = await postComment("disc-1", "@maya_builds hello");
      assert.equal(comment.author_handle, "you");
      const stopped = await stopDiscussion("disc-1");
      assert.equal(stopped.status, "stopped");
      await resumeDiscussion("disc-1");

      assert.equal(calls.length, 5);
      for (const call of calls) {
        assert.ok(call.headers.get("X-Viewer-Id"));
      }
      assert.equal(calls[0]?.method, "POST");
      assert.equal(calls[0]?.body, JSON.stringify({ question: "Test?", visibility: "private" }));

      await assert.rejects(
        () => getDiscussion("forbidden"),
        (err: unknown) =>
          err instanceof ApiError && err.status === 403 && err.message === "Private discussion",
      );
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
