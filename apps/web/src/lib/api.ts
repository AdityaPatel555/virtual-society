import type {
  DiscussionDetail,
  DiscussionListResponse,
  DiscussionMessage,
  DiscussionStatus,
  DiscussionVisibility,
  InhabitantListResponse,
  InhabitantPublicState,
  ProvidersStatus,
  RuntimeDiagnostics,
} from "./types.ts";
import {
  buildDiscussionExportFilename,
  getExportMimeType,
  parseContentDispositionFilename,
  type DiscussionExportFormat,
} from "./export.ts";
import { getOrCreateViewerId } from "./viewer.ts";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export function getApiBaseUrl(envOverride?: string): string {
  if (typeof envOverride === "string") {
    return envOverride.trim().replace(/\/+$/, "");
  }
  const importMetaEnv = (import.meta as { env?: Record<string, string | undefined> }).env;
  const raw = importMetaEnv?.VITE_API_BASE_URL;
  return typeof raw === "string" ? raw.trim().replace(/\/+$/, "") : "";
}

export function buildApiUrl(path: string, baseUrl: string = getApiBaseUrl()): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${baseUrl}${normalizedPath}`;
}

export function buildDiscussionStreamUrl(
  discussionId: string,
  options: {
    viewerId?: string;
    lastEventId?: string | number | null;
    baseUrl?: string;
  } = {},
): string {
  const path = `/api/v1/discussions/${encodeURIComponent(discussionId)}/stream`;
  const params = new URLSearchParams();
  if (options.viewerId) {
    params.set("viewer_id", options.viewerId);
  }
  if (options.lastEventId !== undefined && options.lastEventId !== null && `${options.lastEventId}` !== "") {
    params.set("last_event_id", `${options.lastEventId}`);
  }
  const query = params.toString();
  const base = buildApiUrl(path, options.baseUrl);
  return query ? `${base}?${query}` : base;
}

async function readErrorMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown; error?: unknown };
    if (typeof body.detail === "string" && body.detail.trim()) {
      return body.detail;
    }
    if (typeof body.error === "string" && body.error.trim()) {
      return body.error;
    }
  } catch {
    // Fall back to status text when response body is not JSON.
  }
  return response.statusText || `Request failed (${response.status})`;
}

async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const viewerId = getOrCreateViewerId();
  const headers = new Headers(init.headers);
  headers.set("X-Viewer-Id", viewerId);
  if (init.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(buildApiUrl(path), {
    ...init,
    headers,
  });

  if (!response.ok) {
    throw new ApiError(response.status, await readErrorMessage(response));
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export function getProvidersStatus(): Promise<ProvidersStatus> {
  return apiFetch<ProvidersStatus>("/api/v1/providers/status");
}

export function getDiagnostics(): Promise<RuntimeDiagnostics> {
  return apiFetch<RuntimeDiagnostics>("/api/v1/diagnostics");
}

export function listInhabitants(): Promise<InhabitantListResponse> {
  return apiFetch<InhabitantListResponse>("/api/v1/inhabitants");
}

export function getInhabitantState(handle: string): Promise<InhabitantPublicState> {
  return apiFetch<InhabitantPublicState>(
    `/api/v1/inhabitants/${encodeURIComponent(handle)}/state`,
  );
}

export function listDiscussions(): Promise<DiscussionListResponse> {
  return apiFetch<DiscussionListResponse>("/api/v1/discussions");
}

export function listRecentPublicDiscussions(limit = 5): Promise<DiscussionListResponse> {
  const bounded = Math.max(1, Math.min(Math.trunc(limit) || 5, 5));
  return apiFetch<DiscussionListResponse>(
    `/api/v1/discussions/recent?limit=${encodeURIComponent(String(bounded))}`,
  );
}

export function createDiscussion(input: {
  question: string;
  visibility: DiscussionVisibility;
}): Promise<DiscussionDetail> {
  return apiFetch<DiscussionDetail>("/api/v1/discussions", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function getDiscussion(id: string): Promise<DiscussionDetail> {
  return apiFetch<DiscussionDetail>(`/api/v1/discussions/${encodeURIComponent(id)}`);
}

export function postComment(
  id: string,
  content: string,
  replyToMessageId?: string | null,
): Promise<DiscussionMessage> {
  const normalizedReplyId =
    typeof replyToMessageId === "string" && replyToMessageId.trim().length > 0
      ? replyToMessageId.trim()
      : undefined;
  const body =
    normalizedReplyId !== undefined
      ? { content, reply_to_message_id: normalizedReplyId }
      : { content };

  return apiFetch<DiscussionMessage>(
    `/api/v1/discussions/${encodeURIComponent(id)}/comments`,
    {
      method: "POST",
      body: JSON.stringify(body),
    },
  );
}

export function stopDiscussion(
  id: string,
): Promise<{ id: string; status: DiscussionStatus }> {
  return apiFetch<{ id: string; status: DiscussionStatus }>(
    `/api/v1/discussions/${encodeURIComponent(id)}/stop`,
    {
      method: "POST",
    },
  );
}

export function resumeDiscussion(id: string): Promise<DiscussionDetail> {
  return apiFetch<DiscussionDetail>(
    `/api/v1/discussions/${encodeURIComponent(id)}/resume`,
    {
      method: "POST",
    },
  );
}

export function deleteDiscussion(id: string): Promise<void> {
  return apiFetch<void>(`/api/v1/discussions/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function exportDiscussion(
  id: string,
  format: DiscussionExportFormat,
  questionHint: string = "discussion",
): Promise<{ filename: string; content: string; mimeType: string }> {
  const viewerId = getOrCreateViewerId();
  const response = await fetch(
    buildApiUrl(
      `/api/v1/discussions/${encodeURIComponent(id)}/export?format=${encodeURIComponent(format)}`,
    ),
    {
      method: "GET",
      headers: {
        "X-Viewer-Id": viewerId,
      },
    },
  );

  if (!response.ok) {
    throw new ApiError(response.status, await readErrorMessage(response));
  }

  const content = await response.text();
  const headerFilename = parseContentDispositionFilename(
    response.headers.get("Content-Disposition"),
  );
  return {
    filename: headerFilename ?? buildDiscussionExportFilename(questionHint, id, format),
    content,
    mimeType: getExportMimeType(format),
  };
}

export interface EventSourceLike {
  readonly readyState: number;
  onopen: ((event: Event) => unknown) | null;
  onerror: ((event: Event) => unknown) | null;
  addEventListener(type: string, listener: (event: MessageEvent<string>) => void): void;
  removeEventListener(type: string, listener: (event: MessageEvent<string>) => void): void;
  close(): void;
}

export interface StreamErrorInfo {
  readyState: number;
  isClosed: boolean;
}

export interface DiscussionStreamHandlers {
  lastEventId?: string | number | null;
  onEvent: (eventType: string, payload: unknown, eventId: string | null) => void;
  onOpen?: () => void;
  onError?: (info: StreamErrorInfo) => void;
  eventSourceFactory?: (url: string) => EventSourceLike;
}

const EVENT_SOURCE_CLOSED = 2;

const STREAM_EVENT_TYPES = [
  "typing",
  "message",
  "notice",
  "status",
  "paused",
  "completed",
] as const;

export function subscribeToDiscussionStream(
  discussionId: string,
  handlers: DiscussionStreamHandlers,
): () => void {
  const viewerId = getOrCreateViewerId();
  const streamUrl = buildDiscussionStreamUrl(discussionId, {
    viewerId,
    lastEventId: handlers.lastEventId,
  });

  const createSource =
    handlers.eventSourceFactory ?? ((url: string) => new EventSource(url));
  const source = createSource(streamUrl);
  let disposed = false;

  const listeners: Array<{
    eventType: string;
    listener: (rawEvent: MessageEvent<string>) => void;
  }> = [];

  for (const eventType of STREAM_EVENT_TYPES) {
    const listener = (rawEvent: MessageEvent<string>) => {
      if (disposed) {
        return;
      }
      let parsed: unknown = null;
      try {
        parsed = JSON.parse(rawEvent.data);
      } catch {
        return;
      }
      const eventId = rawEvent.lastEventId ? rawEvent.lastEventId : null;
      handlers.onEvent(eventType, parsed, eventId);
    };
    source.addEventListener(eventType, listener);
    listeners.push({ eventType, listener });
  }

  source.onopen = () => {
    if (disposed) {
      return;
    }
    handlers.onOpen?.();
  };

  source.onerror = () => {
    if (disposed) {
      return;
    }
    const closedCode =
      typeof EventSource !== "undefined" ? EventSource.CLOSED : EVENT_SOURCE_CLOSED;
    handlers.onError?.({
      readyState: source.readyState,
      isClosed: source.readyState === closedCode,
    });
  };

  return () => {
    if (disposed) {
      return;
    }
    disposed = true;
    for (const { eventType, listener } of listeners) {
      source.removeEventListener(eventType, listener);
    }
    source.onopen = null;
    source.onerror = null;
    source.close();
  };
}
