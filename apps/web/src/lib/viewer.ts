export const VIEWER_ID_STORAGE_KEY = "vs_viewer_id_v1";

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

function generateFallbackUuid(): string {
  const bytes = new Uint8Array(16);
  if (typeof globalThis.crypto !== "undefined" && typeof globalThis.crypto.getRandomValues === "function") {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  bytes[6] = ((bytes[6] ?? 0) & 0x0f) | 0x40;
  bytes[8] = ((bytes[8] ?? 0) & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0"));
  return `${hex.slice(0, 4).join("")}-${hex.slice(4, 6).join("")}-${hex.slice(6, 8).join("")}-${hex.slice(8, 10).join("")}-${hex.slice(10, 16).join("")}`;
}

export function createViewerId(): string {
  if (typeof globalThis.crypto !== "undefined" && typeof globalThis.crypto.randomUUID === "function") {
    return globalThis.crypto.randomUUID();
  }
  return generateFallbackUuid();
}

let inMemoryViewerId: string | null = null;

export function getOrCreateViewerId(storage?: StorageLike): string {
  const targetStorage =
    storage ??
    (typeof window !== "undefined" ? window.localStorage : undefined);

  if (!targetStorage) {
    if (!inMemoryViewerId) {
      inMemoryViewerId = createViewerId();
    }
    return inMemoryViewerId;
  }

  try {
    const existing = targetStorage.getItem(VIEWER_ID_STORAGE_KEY)?.trim();
    if (existing) {
      return existing;
    }
    const created = createViewerId();
    targetStorage.setItem(VIEWER_ID_STORAGE_KEY, created);
    return created;
  } catch {
    if (!inMemoryViewerId) {
      inMemoryViewerId = createViewerId();
    }
    return inMemoryViewerId;
  }
}
