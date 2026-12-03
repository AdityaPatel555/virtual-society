import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ApiError, exportDiscussion } from "../src/lib/api.ts";
import {
  buildDiscussionExportFilename,
  getExportMimeType,
  parseContentDispositionFilename,
} from "../src/lib/export.ts";
import { VIEWER_ID_STORAGE_KEY } from "../src/lib/viewer.ts";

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

describe("B5 discussion export helpers and API client", () => {
  it("builds sanitized filenames and parses Content-Disposition headers safely", () => {
    assert.equal(
      buildDiscussionExportFilename(
        "Should universities allow AI in intro CS?",
        "disc-12345678-abcd",
        "md",
      ),
      "should-universities-allow-ai-in-intro-cs-disc-123.md",
    );
    assert.equal(
      buildDiscussionExportFilename("日本語の質問 ✨", "disc9999", "json"),
      "discussion-disc9999.json",
    );
    assert.equal(getExportMimeType("md"), "text/markdown;charset=utf-8");
    assert.equal(getExportMimeType("json"), "application/json;charset=utf-8");

    assert.equal(
      parseContentDispositionFilename('attachment; filename="custom-export.md"'),
      "custom-export.md",
    );
    assert.equal(
      parseContentDispositionFilename("attachment; filename=bare-name.json"),
      "bare-name.json",
    );
    assert.equal(parseContentDispositionFilename(null), null);
  });

  it("downloads Markdown and JSON exports with X-Viewer-Id and propagates errors cleanly", async () => {
    const originalWindow = globalThis.window;
    const originalFetch = globalThis.fetch;
    const storage = makeMemoryStorage();
    storage.setItem(VIEWER_ID_STORAGE_KEY, "viewer-export-alice");

    Object.defineProperty(globalThis, "window", {
      value: { localStorage: storage },
      configurable: true,
      writable: true,
    });

    const captured: Array<{ url: string; viewerId: string | null }> = [];
    Object.defineProperty(globalThis, "fetch", {
      value: async (input: string | URL | Request, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        const headers = new Headers(init?.headers);
        captured.push({ url, viewerId: headers.get("X-Viewer-Id") });

        if (url.includes("/priv-denied/export")) {
          return new Response(
            JSON.stringify({ detail: "Not authorized to access this private discussion." }),
            { status: 403, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("format=json")) {
          return new Response('{"export_version":1,"messages":[]}\n', {
            status: 200,
            headers: {
              "Content-Type": "application/json; charset=utf-8",
              "Content-Disposition": 'attachment; filename="topic-json-1234.json"',
            },
          });
        }
        return new Response("# Topic\n", {
          status: 200,
          headers: {
            "Content-Type": "text/markdown; charset=utf-8",
            "Content-Disposition": 'attachment; filename="topic-md-1234.md"',
          },
        });
      },
      configurable: true,
      writable: true,
    });

    try {
      const mdResult = await exportDiscussion("disc-1", "md", "Topic");
      assert.equal(mdResult.filename, "topic-md-1234.md");
      assert.equal(mdResult.mimeType, "text/markdown;charset=utf-8");
      assert.equal(mdResult.content, "# Topic\n");
      assert.equal(captured[0]?.url, "/api/v1/discussions/disc-1/export?format=md");
      assert.equal(captured[0]?.viewerId, "viewer-export-alice");

      const jsonResult = await exportDiscussion("disc-1", "json", "Topic");
      assert.equal(jsonResult.filename, "topic-json-1234.json");
      assert.equal(jsonResult.mimeType, "application/json;charset=utf-8");
      assert.equal(jsonResult.content, '{"export_version":1,"messages":[]}\n');
      assert.equal(captured[1]?.url, "/api/v1/discussions/disc-1/export?format=json");

      await assert.rejects(
        () => exportDiscussion("priv-denied", "json", "Private"),
        (err: unknown) => err instanceof ApiError && err.status === 403,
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
});
