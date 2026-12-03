import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { getDiscussion } from "../src/lib/api.ts";
import {
  VIEWER_BACKUP_FORMAT,
  VIEWER_BACKUP_VERSION,
  VIEWER_ID_STORAGE_KEY,
  buildViewerBackupFilename,
  createViewerIdentityBackup,
  getOrCreateViewerId,
  parseViewerIdentityBackup,
  readExistingViewerId,
  restoreViewerIdentityFromBackup,
  serializeViewerIdentityBackup,
} from "../src/lib/viewer.ts";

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

describe("B4 local viewer identity backup and restore", () => {
  it("serializes a minimal versioned identity backup without discussion contents", () => {
    const storage = makeMemoryStorage();
    storage.setItem(VIEWER_ID_STORAGE_KEY, "viewer-key-alpha-123");
    const fixedNow = new Date("2026-12-03T12:00:00Z");

    const obj = createViewerIdentityBackup(storage, fixedNow);
    assert.deepEqual(obj, {
      format: VIEWER_BACKUP_FORMAT,
      version: VIEWER_BACKUP_VERSION,
      exported_at: "2026-12-03T12:00:00.000Z",
      viewer_id: "viewer-key-alpha-123",
    });
    assert.deepEqual(Object.keys(obj).sort(), [
      "exported_at",
      "format",
      "version",
      "viewer_id",
    ]);

    const serialized = serializeViewerIdentityBackup(storage, fixedNow);
    assert.deepEqual(JSON.parse(serialized), obj);
    assert.equal(
      buildViewerBackupFilename(fixedNow),
      "virtual-society-identity-backup-2026-12-03.json",
    );
  });

  it("rejects invalid JSON, unsupported versions, and missing/invalid keys safely", () => {
    const storage = makeMemoryStorage();
    storage.setItem(VIEWER_ID_STORAGE_KEY, "existing-owner-key");

    const invalidInputs = [
      "",
      "not-json{",
      "[]",
      "null",
      JSON.stringify({ format: "wrong-format", version: 1, viewer_id: "abc" }),
      JSON.stringify({ format: VIEWER_BACKUP_FORMAT, version: 2, viewer_id: "abc" }),
      JSON.stringify({ format: VIEWER_BACKUP_FORMAT, version: "1", viewer_id: "abc" }),
      JSON.stringify({ format: VIEWER_BACKUP_FORMAT, version: 1 }),
      JSON.stringify({ format: VIEWER_BACKUP_FORMAT, version: 1, viewer_id: "   " }),
      JSON.stringify({ format: VIEWER_BACKUP_FORMAT, version: 1, viewer_id: "has space" }),
      JSON.stringify({
        format: VIEWER_BACKUP_FORMAT,
        version: 1,
        viewer_id: "x".repeat(129),
      }),
    ];

    for (const raw of invalidInputs) {
      const parsed = parseViewerIdentityBackup(raw);
      assert.equal(parsed.ok, false);
      const restoreResult = restoreViewerIdentityFromBackup(raw, {
        storage,
        confirmed: true,
      });
      assert.equal(restoreResult.status, "invalid");
      // Must preserve existing identity untouched when restore fails.
      assert.equal(storage.getItem(VIEWER_ID_STORAGE_KEY), "existing-owner-key");
    }

    // Must not accidentally mint a new identity when failing on empty storage.
    const emptyStorage = makeMemoryStorage();
    const failedEmpty = restoreViewerIdentityFromBackup("{bad json", {
      storage: emptyStorage,
      confirmed: true,
    });
    assert.equal(failedEmpty.status, "invalid");
    assert.equal(readExistingViewerId(emptyStorage), null);
    assert.equal(emptyStorage.getItem(VIEWER_ID_STORAGE_KEY), null);
  });

  it("requires confirmation before overwriting a different existing identity", () => {
    const storage = makeMemoryStorage();
    storage.setItem(VIEWER_ID_STORAGE_KEY, "current-identity");

    const backupJson = JSON.stringify({
      format: VIEWER_BACKUP_FORMAT,
      version: VIEWER_BACKUP_VERSION,
      exported_at: "2026-12-03T10:00:00Z",
      viewer_id: "restored-old-identity",
    });

    const unconfirmed = restoreViewerIdentityFromBackup(backupJson, { storage });
    assert.deepEqual(unconfirmed, {
      status: "confirmation_required",
      sameIdentity: false,
    });
    assert.equal(storage.getItem(VIEWER_ID_STORAGE_KEY), "current-identity");

    const confirmed = restoreViewerIdentityFromBackup(backupJson, {
      storage,
      confirmed: true,
    });
    assert.deepEqual(confirmed, {
      status: "restored",
      replacedExisting: true,
      sameIdentity: false,
    });
    assert.equal(getOrCreateViewerId(storage), "restored-old-identity");

    // Restoring matching key or into empty storage needs no overwrite confirmation.
    const repeat = restoreViewerIdentityFromBackup(backupJson, { storage });
    assert.deepEqual(repeat, {
      status: "restored",
      replacedExisting: false,
      sameIdentity: true,
    });

    const emptyStorage = makeMemoryStorage();
    const freshRestore = restoreViewerIdentityFromBackup(backupJson, {
      storage: emptyStorage,
    });
    assert.deepEqual(freshRestore, {
      status: "restored",
      replacedExisting: false,
      sameIdentity: false,
    });
    assert.equal(getOrCreateViewerId(emptyStorage), "restored-old-identity");
  });

  it("uses restored identity for subsequent API requests", async () => {
    const originalWindow = globalThis.window;
    const originalFetch = globalThis.fetch;
    const storage = makeMemoryStorage();
    storage.setItem(VIEWER_ID_STORAGE_KEY, "temp-browser-key");

    Object.defineProperty(globalThis, "window", {
      value: { localStorage: storage },
      configurable: true,
      writable: true,
    });

    const seenViewerHeaders: Array<string | null> = [];
    Object.defineProperty(globalThis, "fetch", {
      value: async (_input: string | URL | Request, init?: RequestInit) => {
        const headers = new Headers(init?.headers);
        seenViewerHeaders.push(headers.get("X-Viewer-Id"));
        return new Response(
          JSON.stringify({
            id: "priv-1",
            question: "Private question",
            visibility: "private",
            status: "completed",
            created_at: "2026-12-03T10:00:00Z",
            updated_at: "2026-12-03T10:01:00Z",
            notice: null,
            error: null,
            messages: [],
            available_handles: [],
          }),
          {
            status: 200,
            headers: { "Content-Type": "application/json" },
          },
        );
      },
      configurable: true,
      writable: true,
    });

    try {
      await getDiscussion("priv-1");
      assert.equal(seenViewerHeaders[0], "temp-browser-key");

      const backupJson = JSON.stringify({
        format: VIEWER_BACKUP_FORMAT,
        version: VIEWER_BACKUP_VERSION,
        exported_at: "2026-12-03T10:00:00Z",
        viewer_id: "original-alice-key",
      });
      const result = restoreViewerIdentityFromBackup(backupJson, { confirmed: true });
      assert.equal(result.status, "restored");

      await getDiscussion("priv-1");
      assert.equal(seenViewerHeaders[1], "original-alice-key");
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
