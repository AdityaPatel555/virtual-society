import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  ApiError,
  buildApiUrl,
  buildDiscussionStreamUrl,
  createDiscussion,
  deleteDiscussion,
  getApiBaseUrl,
  getDiscussion,
  listDiscussions,
  postComment,
  resumeDiscussion,
  stopDiscussion,
  subscribeToDiscussionStream,
  type EventSourceLike,
} from "../src/lib/api.ts";
import {
  DISCLOSURE_STORAGE_KEY,
  DISCLOSURE_TEXT,
  PRIVATE_VISIBILITY_NOTICE,
  PUBLIC_VISIBILITY_NOTICE,
} from "../src/lib/constants.ts";
import { removeDiscussionFromList } from "../src/lib/history.ts";
import {
  applyDiscussionSseEvent,
  createDiscussionStreamSession,
  describeDiscussionStatusBanner,
  extractKnownHandles,
  getVisibleComments,
  INITIAL_CONNECTION_STATE,
  MAX_TRANSIENT_STREAM_ERRORS,
  mergeDiscussionMessage,
  type DiscussionStreamState,
  type StreamConnectionState,
} from "../src/lib/discussionState.ts";
import { CANONICAL_INHABITANT_HANDLES } from "../src/lib/constants.ts";
import {
  applyMentionSuggestion,
  filterHandles,
  findMentionQuery,
  formatAuthorHandle,
  formatRelativeTime,
  formatVisibilityLabel,
} from "../src/lib/format.ts";
import {
  DEFAULT_MAX_MENTION_SUGGESTIONS,
  INITIAL_MENTION_STATE,
  getMentionSuggestions,
  moveMentionActiveIndex,
  selectMentionFromState,
  syncMentionState,
} from "../src/lib/mentions.ts";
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

class MockEventSource implements EventSourceLike {
  readonly url: string;
  readyState = 1;
  onopen: ((event: Event) => unknown) | null = null;
  onerror: ((event: Event) => unknown) | null = null;
  closed = false;
  readonly listeners = new Map<string, Set<(event: MessageEvent<string>) => void>>();

  constructor(url: string) {
    this.url = url;
  }

  addEventListener(type: string, listener: (event: MessageEvent<string>) => void): void {
    const existing = this.listeners.get(type) ?? new Set();
    existing.add(listener);
    this.listeners.set(type, existing);
  }

  removeEventListener(type: string, listener: (event: MessageEvent<string>) => void): void {
    this.listeners.get(type)?.delete(listener);
  }

  close(): void {
    this.closed = true;
    this.readyState = 2;
  }

  emitEvent(type: string, payload: unknown, lastEventId = ""): void {
    const event = {
      data: JSON.stringify(payload),
      lastEventId,
    } as MessageEvent<string>;
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
  }

  emitOpen(): void {
    this.readyState = 1;
    this.onopen?.(new Event("open"));
  }

  emitError(readyState = 0): void {
    this.readyState = readyState;
    this.onerror?.(new Event("error"));
  }

  totalListenerCount(): number {
    let total = 0;
    for (const set of this.listeners.values()) {
      total += set.size;
    }
    return total;
  }
}

describe("A4 truthful status handling and SSE connection recovery", () => {
  it("preserves failed status when followed by generic paused event and respects explicit status", () => {
    let state: DiscussionStreamState = {
      discussion: makeDiscussion({ status: "running" }),
      typingHandles: ["maya_builds"],
    };

    state = applyDiscussionSseEvent(state, "status", { status: "failed" });
    assert.equal(state.discussion.status, "failed");
    assert.deepEqual(state.typingHandles, []);

    state = applyDiscussionSseEvent(state, "paused", {
      error: "Paid endpoint 'openai' is forbidden.",
    });
    assert.equal(state.discussion.status, "failed");
    assert.equal(state.discussion.error, "Paid endpoint 'openai' is forbidden.");

    // Explicit status on paused payload is respected when present.
    state = applyDiscussionSseEvent(
      { discussion: makeDiscussion({ status: "running" }), typingHandles: [] },
      "paused",
      { status: "stopped", error: "Stopped cleanly." },
    );
    assert.equal(state.discussion.status, "stopped");
    assert.equal(state.discussion.error, "Stopped cleanly.");
  });

  it("preserves paused_no_model, stopped, completed, and A2 restart-recovery payloads", () => {
    let pausedState: DiscussionStreamState = {
      discussion: makeDiscussion({ status: "running" }),
      typingHandles: [],
    };
    pausedState = applyDiscussionSseEvent(pausedState, "status", { status: "paused_no_model" });
    pausedState = applyDiscussionSseEvent(pausedState, "paused", {
      error: "Ollama unreachable.",
    });
    assert.equal(pausedState.discussion.status, "paused_no_model");
    assert.equal(pausedState.discussion.error, "Ollama unreachable.");

    // Legitimate stopped status is preserved even if followed by paused or completed.
    let stoppedState: DiscussionStreamState = {
      discussion: makeDiscussion({ status: "running" }),
      typingHandles: [],
    };
    stoppedState = applyDiscussionSseEvent(stoppedState, "status", { status: "stopped" });
    stoppedState = applyDiscussionSseEvent(stoppedState, "paused", { error: "Stopped." });
    assert.equal(stoppedState.discussion.status, "stopped");

    // A2 restart-recovery events populate stopped + restart error cleanly.
    let restartState: DiscussionStreamState = {
      discussion: makeDiscussion({ status: "running" }),
      typingHandles: ["maya_builds"],
    };
    restartState = applyDiscussionSseEvent(restartState, "status", {
      status: "stopped",
      reason: "server_restart",
      error: "The application restarted while this discussion was running. You can resume it.",
    });
    restartState = applyDiscussionSseEvent(restartState, "completed", {
      status: "stopped",
      reason: "server_restart",
      error: "The application restarted while this discussion was running. You can resume it.",
    });
    assert.equal(restartState.discussion.status, "stopped");
    assert.match(restartState.discussion.error ?? "", /restarted/i);
    assert.deepEqual(restartState.typingHandles, []);

    const completedState = applyDiscussionSseEvent(
      {
        discussion: makeDiscussion({ status: "running", error: "stale" }),
        typingHandles: ["maya_builds"],
      },
      "completed",
      { status: "completed" },
    );
    assert.equal(completedState.discussion.status, "completed");
    assert.equal(completedState.discussion.error, null);
  });

  it("distinguishes paused_no_model, failed, interrupted, and stopped banners without misleading Ollama hints", () => {
    const pausedBanner = describeDiscussionStatusBanner({
      status: "paused_no_model",
      error: "No model responding.",
    });
    assert.equal(pausedBanner?.kind, "paused_no_model");
    assert.equal(pausedBanner?.showRetry, true);
    assert.match(pausedBanner?.hint ?? "", /Ollama/i);

    const failedBanner = describeDiscussionStatusBanner({
      status: "failed",
      error: "Paid endpoint forbidden.",
    });
    assert.equal(failedBanner?.kind, "failed");
    assert.equal(failedBanner?.showRetry, true);
    assert.doesNotMatch(failedBanner?.hint ?? "", /Ollama/i);

    const restartBanner = describeDiscussionStatusBanner({
      status: "stopped",
      error: "The application restarted while this discussion was running. You can resume it.",
    });
    assert.equal(restartBanner?.kind, "interrupted");
    assert.equal(restartBanner?.showRetry, true);
    assert.doesNotMatch(restartBanner?.hint ?? "", /Ollama/i);

    const stoppedBanner = describeDiscussionStatusBanner({
      status: "stopped",
      error: null,
    });
    assert.equal(stoppedBanner?.kind, "stopped");
    assert.equal(stoppedBanner?.showRetry, false);
  });

  it("handles transient disconnect -> recovery, persistent failure, manual reconnect without duplicates, and unmount cleanup", async () => {
    const createdSources: MockEventSource[] = [];
    let currentState: DiscussionStreamState | null = {
      discussion: makeDiscussion({
        status: "running",
        messages: [makeMessage({ id: "m-1", sequence_number: 1, content: "First message" })],
      }),
      typingHandles: [],
    };
    let connectionState: StreamConnectionState = { ...INITIAL_CONNECTION_STATE };
    let fetchCalls = 0;

    const session = createDiscussionStreamSession({
      discussionId: "disc-1",
      initialLastEventId: 4,
      subscribe: (id, opts) =>
        subscribeToDiscussionStream(id, {
          lastEventId: opts.lastEventId,
          onOpen: opts.onOpen,
          onEvent: opts.onEvent,
          onError: opts.onError,
          eventSourceFactory: (url) => {
            const source = new MockEventSource(url);
            createdSources.push(source);
            return source;
          },
        }),
      fetchDiscussion: async () => {
        fetchCalls += 1;
        return makeDiscussion({
          status: "running",
          last_event_seq: 9,
          messages: [
            makeMessage({ id: "m-1", sequence_number: 1, content: "First message" }),
            makeMessage({ id: "m-2", sequence_number: 2, content: "Caught up via refresh" }),
          ],
        });
      },
      onStreamState: (updater) => {
        currentState = updater(currentState);
      },
      onConnectionState: (next) => {
        connectionState = next;
      },
    });

    session.start();
    // Repeated start() does not open duplicate EventSource instances.
    session.start();
    assert.equal(createdSources.length, 1);
    const source1 = createdSources[0]!;
    assert.match(source1.url, /last_event_id=4/);
    assert.equal(source1.totalListenerCount(), 6);

    // 1. Transient error (readyState=0) -> reconnecting, discussion status remains running.
    source1.emitError(0);
    assert.equal(connectionState.phase, "reconnecting");
    assert.equal(currentState?.discussion.status, "running");
    assert.equal(source1.closed, false);

    // 1b. EventSource onopen clears transient reconnecting state cleanly.
    source1.emitOpen();
    assert.equal(connectionState.phase, "connected");
    assert.equal(connectionState.consecutiveErrors, 0);

    // 2. Receiving a valid event after another transient drop clears indicator and updates lastEventId.
    source1.emitError(0);
    assert.equal(connectionState.phase, "reconnecting");
    source1.emitEvent(
      "message",
      makeMessage({ id: "m-1b", sequence_number: 2, content: "Live recovered message" }),
      "7",
    );
    assert.equal(connectionState.phase, "connected");
    assert.equal(connectionState.consecutiveErrors, 0);
    assert.equal(session.getLastEventId(), "7");

    // 3. Repeated transient errors reaching threshold -> persistent disconnected state + closed source.
    for (let i = 0; i < MAX_TRANSIENT_STREAM_ERRORS; i += 1) {
      source1.emitError(0);
    }
    assert.equal(connectionState.phase, "disconnected");
    assert.match(connectionState.message ?? "", /Lost connection/i);
    assert.equal(source1.closed, true);
    assert.equal(source1.totalListenerCount(), 0);
    // Loaded messages and running status are preserved.
    assert.equal(currentState?.discussion.status, "running");
    assert.equal(currentState?.discussion.messages.length, 2);

    // 4. Manual reconnect refreshes state, preserves highest event ID, and opens ONE new EventSource.
    await session.reconnect();
    assert.equal(fetchCalls, 1);
    assert.equal(createdSources.length, 2);
    const source2 = createdSources[1]!;
    assert.match(source2.url, /last_event_id=9/);
    assert.equal(connectionState.phase, "connected");
    assert.equal(currentState?.discussion.messages.length, 2);

    // 5. Immediate EventSource.CLOSED (readyState=2) triggers persistent failure right away.
    source2.emitError(2);
    assert.equal(connectionState.phase, "disconnected");
    assert.equal(source2.closed, true);

    // Reconnect again -> opens source3, then dispose() (unmount/navigation) cleans everything up.
    await session.reconnect();
    assert.equal(createdSources.length, 3);
    const source3 = createdSources[2]!;
    assert.equal(source3.totalListenerCount(), 6);
    session.dispose();
    assert.equal(source3.closed, true);
    assert.equal(source3.totalListenerCount(), 0);
    assert.equal(source3.onopen, null);
    assert.equal(source3.onerror, null);

    // Late events after dispose() are ignored.
    source3.emitEvent("status", { status: "failed" }, "99");
    assert.equal(currentState?.discussion.status, "running");
  });
});

describe("shared mention autocomplete helpers", () => {
  it("provides the 10 unique canonical inhabitant handles as fallback", () => {
    assert.equal(CANONICAL_INHABITANT_HANDLES.length, 10);
    assert.equal(new Set(CANONICAL_INHABITANT_HANDLES).size, 10);
    assert.ok(CANONICAL_INHABITANT_HANDLES.includes("maya_builds"));
    assert.ok(CANONICAL_INHABITANT_HANDLES.includes("kenji_oss"));
  });

  it("ranks prefix matches ahead of substring matches case-insensitively", () => {
    const ranked = filterHandles(["alex_maya", "maya_builds", "omaya"], "MAYA");
    assert.deepEqual(ranked, ["maya_builds", "alex_maya", "omaya"]);
  });

  it("tracks cursor-aware mention queries including multiple mentions", () => {
    const firstState = syncMentionState("Ask @ma", 7);
    assert.deepEqual(firstState, {
      match: { query: "ma", start: 4, end: 7 },
      activeIndex: 0,
    });
    assert.deepEqual(
      getMentionSuggestions(CANONICAL_INHABITANT_HANDLES, firstState.match),
      ["maya_builds", "amara_a11y"],
    );

    const textWithSecond = "Ask @maya_builds and @ken about tradeoffs";
    const secondCursor = "Ask @maya_builds and @ken".length;
    const secondState = syncMentionState(textWithSecond, secondCursor);
    assert.deepEqual(secondState.match, {
      query: "ken",
      start: 21,
      end: 25,
    });
    assert.deepEqual(
      getMentionSuggestions(CANONICAL_INHABITANT_HANDLES, secondState.match),
      ["kenji_oss"],
    );

    // Caps suggestion list cleanly at DEFAULT_MAX_MENTION_SUGGESTIONS (6).
    const openState = syncMentionState("@", 1);
    assert.equal(
      getMentionSuggestions(CANONICAL_INHABITANT_HANDLES, openState.match).length,
      DEFAULT_MAX_MENTION_SUGGESTIONS,
    );
  });

  it("ignores non-mention tokens, punctuation boundaries, and null cursor", () => {
    assert.deepEqual(syncMentionState("Email test@example.com", 22), INITIAL_MENTION_STATE);
    assert.deepEqual(syncMentionState("Path foo/@bar", 13), INITIAL_MENTION_STATE);
    assert.deepEqual(syncMentionState("Double @@maya", 13), INITIAL_MENTION_STATE);
    assert.deepEqual(syncMentionState("Done @maya ", 11), INITIAL_MENTION_STATE);
    assert.deepEqual(syncMentionState("Punct @maya.", 12), INITIAL_MENTION_STATE);
    assert.deepEqual(syncMentionState("Ask @maya", null), INITIAL_MENTION_STATE);
  });

  it("navigates active index with wrap-around up and down", () => {
    assert.equal(moveMentionActiveIndex(0, 0, "down"), 0);
    assert.equal(moveMentionActiveIndex(0, 3, "down"), 1);
    assert.equal(moveMentionActiveIndex(2, 3, "down"), 0);
    assert.equal(moveMentionActiveIndex(0, 3, "up"), 2);
    assert.equal(moveMentionActiveIndex(2, 3, "up"), 1);
  });

  it("inserts selected handle mid-string and at end without corrupting text", () => {
    const midText = "Compare @maya and @ken later";
    const midCursor = "Compare @maya".length;
    const midState = syncMentionState(midText, midCursor);
    const midResult = selectMentionFromState(midText, midState, "maya_builds");
    assert.deepEqual(midResult, {
      nextText: "Compare @maya_builds and @ken later",
      nextCursorPos: "Compare @maya_builds".length,
      nextState: INITIAL_MENTION_STATE,
    });

    const endText = "Hello @ken";
    const endState = syncMentionState(endText, endText.length);
    const endResult = selectMentionFromState(endText, endState, "kenji_oss");
    assert.deepEqual(endResult, {
      nextText: "Hello @kenji_oss ",
      nextCursorPos: "Hello @kenji_oss ".length,
      nextState: INITIAL_MENTION_STATE,
    });

    assert.equal(selectMentionFromState("Hello", INITIAL_MENTION_STATE, "maya_builds"), null);
  });
});

describe("B3 discussion deletion API & history list cache helpers", () => {
  it("sends DELETE with X-Viewer-Id, accepts 204, and maps 403/404 to ApiError", async () => {
    const originalWindow = globalThis.window;
    const originalFetch = globalThis.fetch;
    const storage = makeMemoryStorage();

    Object.defineProperty(globalThis, "window", {
      value: { localStorage: storage },
      configurable: true,
      writable: true,
    });

    const requests: Array<{ url: string; method: string; viewerId: string | null }> = [];
    Object.defineProperty(globalThis, "fetch", {
      value: async (input: string | URL | Request, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        const headers = new Headers(init?.headers);
        requests.push({
          url,
          method: init?.method ?? "GET",
          viewerId: headers.get("X-Viewer-Id"),
        });

        if (url.endsWith("/disc-ok")) {
          return new Response(null, { status: 204 });
        }
        if (url.endsWith("/disc-forbidden")) {
          return new Response(JSON.stringify({ detail: "Only creator can delete." }), {
            status: 403,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(JSON.stringify({ detail: "Discussion not found." }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        });
      },
      configurable: true,
      writable: true,
    });

    try {
      await deleteDiscussion("disc-ok");
      assert.equal(requests.length, 1);
      assert.equal(requests[0].method, "DELETE");
      assert.equal(requests[0].url, "/api/v1/discussions/disc-ok");
      assert.ok(requests[0].viewerId && requests[0].viewerId.length > 0);

      await assert.rejects(
        () => deleteDiscussion("disc-forbidden"),
        (err: unknown) => err instanceof ApiError && err.status === 403,
      );
      await assert.rejects(
        () => deleteDiscussion("disc-missing"),
        (err: unknown) => err instanceof ApiError && err.status === 404,
      );
    } finally {
      Object.defineProperty(globalThis, "window", {
        value: originalWindow,
        configurable: true,
        writable: true,
      });
      Object.defineProperty(globalThis, "fetch", {
        value: originalFetch,
        configurable: true,
        writable: true,
      });
    }
  });

  it("removes deleted discussion cleanly from cached history & recent lists", () => {
    const initial = {
      items: [
        {
          id: "disc-1",
          question: "First",
          visibility: "public" as const,
          status: "completed" as const,
          created_at: "2026-12-03T10:00:00Z",
          updated_at: "2026-12-03T10:01:00Z",
        },
        {
          id: "disc-2",
          question: "Second",
          visibility: "private" as const,
          status: "completed" as const,
          created_at: "2026-12-03T11:00:00Z",
          updated_at: "2026-12-03T11:01:00Z",
        },
      ],
    };

    assert.equal(removeDiscussionFromList(undefined, "disc-1"), undefined);
    assert.strictEqual(removeDiscussionFromList(initial, "missing"), initial);

    const updated = removeDiscussionFromList(initial, "disc-1");
    assert.deepEqual(
      updated?.items.map((item) => item.id),
      ["disc-2"],
    );
  });
});
