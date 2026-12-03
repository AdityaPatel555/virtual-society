export const VIEWER_ID_STORAGE_KEY = "vs_viewer_id_v1";
export const VIEWER_BACKUP_FORMAT = "virtual-society-viewer-identity";
export const VIEWER_BACKUP_VERSION = 1 as const;

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export interface ViewerIdentityBackupV1 {
  format: typeof VIEWER_BACKUP_FORMAT;
  version: typeof VIEWER_BACKUP_VERSION;
  exported_at: string;
  viewer_id: string;
}

export type ParseViewerBackupResult =
  | { ok: true; backup: ViewerIdentityBackupV1 }
  | { ok: false; error: string };

export type RestoreViewerIdentityResult =
  | { status: "invalid"; error: string }
  | { status: "confirmation_required"; sameIdentity: false }
  | { status: "restored"; replacedExisting: boolean; sameIdentity: boolean };

function generateFallbackUuid(): string {
  const bytes = new Uint8Array(16);
  if (
    typeof globalThis.crypto !== "undefined" &&
    typeof globalThis.crypto.getRandomValues === "function"
  ) {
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
  if (
    typeof globalThis.crypto !== "undefined" &&
    typeof globalThis.crypto.randomUUID === "function"
  ) {
    return globalThis.crypto.randomUUID();
  }
  return generateFallbackUuid();
}

export function isValidViewerId(value: unknown): value is string {
  if (typeof value !== "string") {
    return false;
  }
  const trimmed = value.trim();
  if (trimmed !== value || trimmed.length < 1 || trimmed.length > 128) {
    return false;
  }
  return /^[\x21-\x7e]+$/.test(trimmed);
}

let inMemoryViewerId: string | null = null;

function resolveTargetStorage(storage?: StorageLike): StorageLike | undefined {
  return storage ?? (typeof window !== "undefined" ? window.localStorage : undefined);
}

export function readExistingViewerId(storage?: StorageLike): string | null {
  const targetStorage = resolveTargetStorage(storage);
  if (!targetStorage) {
    return inMemoryViewerId;
  }
  try {
    const existing = targetStorage.getItem(VIEWER_ID_STORAGE_KEY)?.trim();
    return existing && isValidViewerId(existing) ? existing : null;
  } catch {
    return inMemoryViewerId;
  }
}

export function getOrCreateViewerId(storage?: StorageLike): string {
  const targetStorage = resolveTargetStorage(storage);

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

export function createViewerIdentityBackup(
  storage?: StorageLike,
  now: Date = new Date(),
): ViewerIdentityBackupV1 {
  return {
    format: VIEWER_BACKUP_FORMAT,
    version: VIEWER_BACKUP_VERSION,
    exported_at: now.toISOString(),
    viewer_id: getOrCreateViewerId(storage),
  };
}

export function serializeViewerIdentityBackup(
  storage?: StorageLike,
  now: Date = new Date(),
): string {
  return JSON.stringify(createViewerIdentityBackup(storage, now), null, 2);
}

export function buildViewerBackupFilename(now: Date = new Date()): string {
  const datePart = now.toISOString().slice(0, 10);
  return `virtual-society-identity-backup-${datePart}.json`;
}

export function parseViewerIdentityBackup(rawJson: string): ParseViewerBackupResult {
  if (!rawJson.trim()) {
    return { ok: false, error: "Backup file is empty." };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawJson);
  } catch {
    return { ok: false, error: "Backup file is not valid JSON." };
  }

  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return {
      ok: false,
      error: "Invalid backup format: expected a JSON object.",
    };
  }

  const record = parsed as Record<string, unknown>;
  if (record.format !== VIEWER_BACKUP_FORMAT) {
    return {
      ok: false,
      error: "Unsupported backup file format.",
    };
  }

  if (record.version !== VIEWER_BACKUP_VERSION) {
    return {
      ok: false,
      error: "Unsupported backup version. Expected version 1.",
    };
  }

  if (!isValidViewerId(record.viewer_id)) {
    return {
      ok: false,
      error: "Backup file does not contain a valid local identity key.",
    };
  }

  const exportedAt =
    typeof record.exported_at === "string" && record.exported_at.trim().length > 0
      ? record.exported_at
      : new Date(0).toISOString();

  return {
    ok: true,
    backup: {
      format: VIEWER_BACKUP_FORMAT,
      version: VIEWER_BACKUP_VERSION,
      exported_at: exportedAt,
      viewer_id: record.viewer_id,
    },
  };
}

export function restoreViewerIdentityFromBackup(
  rawJson: string,
  options: { storage?: StorageLike; confirmed?: boolean } = {},
): RestoreViewerIdentityResult {
  const parsed = parseViewerIdentityBackup(rawJson);
  if (!parsed.ok) {
    return { status: "invalid", error: parsed.error };
  }

  const existing = readExistingViewerId(options.storage);
  const incomingKey = parsed.backup.viewer_id;
  const sameIdentity = existing === incomingKey;

  if (existing !== null && !sameIdentity && !options.confirmed) {
    return {
      status: "confirmation_required",
      sameIdentity: false,
    };
  }

  const targetStorage = resolveTargetStorage(options.storage);
  if (targetStorage) {
    try {
      targetStorage.setItem(VIEWER_ID_STORAGE_KEY, incomingKey);
    } catch {
      inMemoryViewerId = incomingKey;
    }
  } else {
    inMemoryViewerId = incomingKey;
  }

  return {
    status: "restored",
    replacedExisting: existing !== null && !sameIdentity,
    sameIdentity,
  };
}
