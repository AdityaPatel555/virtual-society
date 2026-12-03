import type {
  CompletedEventPayload,
  DiscussionDetail,
  DiscussionMessage,
  DiscussionStatus,
  NoticeEventPayload,
  PausedEventPayload,
  StatusEventPayload,
  TypingEventPayload,
} from "./types.ts";

export interface DiscussionStreamState {
  discussion: DiscussionDetail;
  typingHandles: string[];
}

export type StreamConnectionPhase = "connected" | "reconnecting" | "disconnected";

export interface StreamConnectionState {
  phase: StreamConnectionPhase;
  consecutiveErrors: number;
  message: string | null;
}

export const INITIAL_CONNECTION_STATE: StreamConnectionState = {
  phase: "connected",
  consecutiveErrors: 0,
  message: null,
};

export const MAX_TRANSIENT_STREAM_ERRORS = 3;

export interface DiscussionStatusBanner {
  kind: "paused_no_model" | "failed" | "interrupted" | "stopped";
  label: string;
  title: string;
  hint: string | null;
  showRetry: boolean;
}

export interface CommentThreadNode {
  message: DiscussionMessage;
  depth: number;
  children: CommentThreadNode[];
  descendantCount: number;
}

export function isDiscussionRunning(status: DiscussionStatus): boolean {
  return status === "running" || status === "queued";
}

function compareMessages(a: DiscussionMessage, b: DiscussionMessage): number {
  if (a.sequence_number !== b.sequence_number) {
    return a.sequence_number - b.sequence_number;
  }
  if (a.created_at !== b.created_at) {
    return a.created_at.localeCompare(b.created_at);
  }
  return a.id.localeCompare(b.id);
}

export function sortMessages(messages: readonly DiscussionMessage[]): DiscussionMessage[] {
  return [...messages].sort(compareMessages);
}

export function getVisibleComments(messages: readonly DiscussionMessage[]): DiscussionMessage[] {
  return sortMessages(messages.filter((message) => message.phase !== "question"));
}

/** Count all descendant replies in a comment thread subtree, guarded against cycles. */
export function countSubtreeDescendants(node: CommentThreadNode): number {
  const visited = new Set<string>([node.message.id]);
  let count = 0;
  const stack = [...node.children];

  while (stack.length > 0) {
    const current = stack.pop();
    if (!current || visited.has(current.message.id)) {
      continue;
    }
    visited.add(current.message.id);
    count += 1;
    for (const child of current.children) {
      stack.push(child);
    }
  }

  return count;
}

/**
 * Build a Reddit-style nested comment tree from flat discussion messages.
 *
 * Excludes `"question"` phase messages from top-level items, falls back orphaned or
 * question-targeted replies to top level, preserves deterministic chronological order
 * within each sibling list, and guards against malformed cycles via a visited set.
 */
export function buildCommentTree(
  messages: readonly DiscussionMessage[],
): CommentThreadNode[] {
  const sortedAll = sortMessages(messages);
  const questionIds = new Set<string>();
  const visibleById = new Map<string, DiscussionMessage>();

  for (const message of sortedAll) {
    if (message.phase === "question") {
      questionIds.add(message.id);
    } else {
      visibleById.set(message.id, message);
    }
  }

  const visible = sortMessages(Array.from(visibleById.values()));
  const roots: DiscussionMessage[] = [];
  const childrenByParent = new Map<string, DiscussionMessage[]>();

  for (const message of visible) {
    const rawParentId =
      typeof message.reply_to_message_id === "string"
        ? message.reply_to_message_id.trim()
        : "";
    const hasValidParent =
      rawParentId.length > 0 &&
      rawParentId !== message.id &&
      !questionIds.has(rawParentId) &&
      visibleById.has(rawParentId);

    if (!hasValidParent) {
      roots.push(message);
      continue;
    }

    const existing = childrenByParent.get(rawParentId);
    if (existing) {
      existing.push(message);
    } else {
      childrenByParent.set(rawParentId, [message]);
    }
  }

  const visited = new Set<string>();

  function buildNode(message: DiscussionMessage, depth: number): CommentThreadNode {
    visited.add(message.id);
    const childMessages = childrenByParent.get(message.id) ?? [];
    const children: CommentThreadNode[] = [];
    let descendantCount = 0;

    for (const child of childMessages) {
      if (visited.has(child.id)) {
        continue;
      }
      const childNode = buildNode(child, depth + 1);
      children.push(childNode);
      descendantCount += 1 + childNode.descendantCount;
    }

    return {
      message,
      depth,
      children,
      descendantCount,
    };
  }

  const tree: CommentThreadNode[] = [];
  for (const root of roots) {
    if (!visited.has(root.id)) {
      tree.push(buildNode(root, 0));
    }
  }

  // Fallback for disconnected cycles so no visible comments are dropped.
  for (const message of visible) {
    if (!visited.has(message.id)) {
      tree.push(buildNode(message, 0));
    }
  }

  tree.sort((a, b) => compareMessages(a.message, b.message));
  return tree;
}

export function mergeDiscussionMessage(
  messages: readonly DiscussionMessage[],
  incoming: DiscussionMessage,
): DiscussionMessage[] {
  const index = messages.findIndex((item) => item.id === incoming.id);
  if (index === -1) {
    return sortMessages([...messages, incoming]);
  }
  const updated = [...messages];
  updated[index] = incoming;
  return sortMessages(updated);
}

export function applyTypingEvent(
  typingHandles: readonly string[],
  payload: TypingEventPayload,
): string[] {
  const handle = payload.handle.trim().replace(/^@+/, "").replace(/^u\//, "");
  if (!handle) {
    return [...typingHandles];
  }
  if (payload.is_typing) {
    if (typingHandles.includes(handle)) {
      return [...typingHandles];
    }
    return [...typingHandles, handle];
  }
  return typingHandles.filter((item) => item !== handle);
}

export function extractKnownHandles(
  discussion: Pick<DiscussionDetail, "available_handles" | "messages"> | null | undefined,
): string[] {
  if (!discussion) {
    return [];
  }
  const seen = new Set<string>();
  const ordered: string[] = [];

  for (const raw of discussion.available_handles) {
    const clean = raw.trim().replace(/^@+/, "").replace(/^u\//, "");
    if (clean && clean !== "you" && !seen.has(clean)) {
      seen.add(clean);
      ordered.push(clean);
    }
  }

  for (const message of discussion.messages) {
    if (message.author_type !== "inhabitant") {
      continue;
    }
    const clean = message.author_handle.trim().replace(/^@+/, "").replace(/^u\//, "");
    if (clean && clean !== "you" && !seen.has(clean)) {
      seen.add(clean);
      ordered.push(clean);
    }
  }

  return ordered;
}

export function applyDiscussionSseEvent(
  state: DiscussionStreamState,
  eventType: string,
  payload: unknown,
): DiscussionStreamState {
  if (!payload || typeof payload !== "object") {
    return state;
  }

  switch (eventType) {
    case "typing": {
      const data = payload as Partial<TypingEventPayload>;
      if (typeof data.handle !== "string" || typeof data.is_typing !== "boolean") {
        return state;
      }
      return {
        ...state,
        typingHandles: applyTypingEvent(state.typingHandles, {
          handle: data.handle,
          is_typing: data.is_typing,
        }),
      };
    }

    case "message": {
      const message = payload as Partial<DiscussionMessage>;
      if (typeof message.id !== "string" || typeof message.content !== "string") {
        return state;
      }
      const nextMessages = mergeDiscussionMessage(
        state.discussion.messages,
        message as DiscussionMessage,
      );
      const nextTyping =
        typeof message.author_handle === "string"
          ? state.typingHandles.filter((h) => h !== message.author_handle)
          : state.typingHandles;
      return {
        discussion: {
          ...state.discussion,
          messages: nextMessages,
        },
        typingHandles: nextTyping,
      };
    }

    case "notice": {
      const data = payload as Partial<NoticeEventPayload>;
      return {
        ...state,
        discussion: {
          ...state.discussion,
          notice: typeof data.notice === "string" ? data.notice : null,
        },
      };
    }

    case "status": {
      const data = payload as Partial<StatusEventPayload>;
      if (typeof data.status !== "string") {
        return state;
      }
      const nextStatus = data.status as DiscussionStatus;
      let nextError = state.discussion.error;
      if (nextStatus === "running" || nextStatus === "completed") {
        nextError = null;
      } else if (typeof data.error === "string" && data.error.trim().length > 0) {
        nextError = data.error;
      }
      return {
        discussion: {
          ...state.discussion,
          status: nextStatus,
          error: nextError,
        },
        typingHandles: isDiscussionRunning(nextStatus) ? state.typingHandles : [],
      };
    }

    case "paused": {
      const data = payload as Partial<PausedEventPayload>;
      const explicitStatus =
        data.status === "paused_no_model" ||
        data.status === "failed" ||
        data.status === "stopped"
          ? data.status
          : null;
      const preservedTerminalStatus =
        state.discussion.status === "failed" || state.discussion.status === "stopped"
          ? state.discussion.status
          : null;
      const nextStatus: DiscussionStatus =
        explicitStatus ?? preservedTerminalStatus ?? "paused_no_model";
      const incomingError =
        typeof data.error === "string" && data.error.trim().length > 0
          ? data.error
          : null;
      const fallbackError =
        nextStatus === "failed"
          ? "Discussion failed due to an unexpected backend error."
          : "No model is currently available.";
      return {
        discussion: {
          ...state.discussion,
          status: nextStatus,
          error: incomingError ?? state.discussion.error ?? fallbackError,
        },
        typingHandles: [],
      };
    }

    case "completed": {
      const data = payload as Partial<CompletedEventPayload>;
      const nextStatus: DiscussionStatus =
        data.status === "stopped" ? "stopped" : "completed";
      const incomingError =
        nextStatus === "stopped" &&
        typeof data.error === "string" &&
        data.error.trim().length > 0
          ? data.error
          : null;
      return {
        discussion: {
          ...state.discussion,
          status: nextStatus,
          error:
            nextStatus === "completed"
              ? null
              : incomingError ?? state.discussion.error,
        },
        typingHandles: [],
      };
    }

    default:
      return state;
  }
}

export function resetStreamConnectionState(): StreamConnectionState {
  return { ...INITIAL_CONNECTION_STATE };
}

export function applyStreamConnectionError(
  current: StreamConnectionState,
  info: { isClosed: boolean },
): StreamConnectionState {
  const nextErrors = current.consecutiveErrors + 1;
  if (info.isClosed || nextErrors >= MAX_TRANSIENT_STREAM_ERRORS) {
    return {
      phase: "disconnected",
      consecutiveErrors: nextErrors,
      message:
        "Lost connection to the live discussion stream. Your loaded messages are preserved.",
    };
  }
  return {
    phase: "reconnecting",
    consecutiveErrors: nextErrors,
    message: "Connection interrupted. Reconnecting...",
  };
}

export function describeDiscussionStatusBanner(
  discussion: Pick<DiscussionDetail, "status" | "error">,
): DiscussionStatusBanner | null {
  if (discussion.status === "paused_no_model") {
    return {
      kind: "paused_no_model",
      label: "Paused",
      title:
        discussion.error ??
        "Discussion paused because no free or local model is currently available.",
      hint: "All messages above are preserved. Check that Ollama is running or configure a free provider, then retry.",
      showRetry: true,
    };
  }

  if (discussion.status === "failed") {
    return {
      kind: "failed",
      label: "Failed",
      title:
        discussion.error ??
        "The discussion stopped because of an unexpected backend error.",
      hint: "All messages above are preserved. You can retry the discussion or post a new comment.",
      showRetry: true,
    };
  }

  if (discussion.status === "stopped") {
    if (discussion.error) {
      return {
        kind: "interrupted",
        label: "Interrupted",
        title: discussion.error,
        hint: "All messages above are preserved. Click Retry to resume where the discussion left off.",
        showRetry: true,
      };
    }
    return {
      kind: "stopped",
      label: "Stopped",
      title: "Discussion stopped.",
      hint: null,
      showRetry: false,
    };
  }

  if (discussion.error) {
    return {
      kind: "failed",
      label: "Error",
      title: discussion.error,
      hint: "All messages above are preserved.",
      showRetry: true,
    };
  }

  return null;
}

export interface StreamSessionSubscribeOptions {
  lastEventId: string | number | null;
  onOpen: () => void;
  onEvent: (eventType: string, payload: unknown, eventId: string | null) => void;
  onError: (info: { readyState: number; isClosed: boolean }) => void;
}

export interface DiscussionStreamSessionOptions {
  discussionId: string;
  initialLastEventId?: string | number | null;
  subscribe: (
    discussionId: string,
    options: StreamSessionSubscribeOptions,
  ) => () => void;
  fetchDiscussion: (discussionId: string) => Promise<DiscussionDetail>;
  onStreamState: (
    updater: (current: DiscussionStreamState | null) => DiscussionStreamState | null,
  ) => void;
  onConnectionState: (state: StreamConnectionState) => void;
  onLastEventId?: (eventId: string | number | null) => void;
}

export interface DiscussionStreamSession {
  start: () => void;
  reconnect: () => Promise<void>;
  dispose: () => void;
  getLastEventId: () => string | number | null;
}

export function createDiscussionStreamSession(
  options: DiscussionStreamSessionOptions,
): DiscussionStreamSession {
  let disposed = false;
  let unsubscribe: (() => void) | null = null;
  let lastEventId: string | number | null = options.initialLastEventId ?? null;
  let connectionState: StreamConnectionState = resetStreamConnectionState();
  let reconnectInFlight = false;

  const setConnectionState = (next: StreamConnectionState) => {
    connectionState = next;
    options.onConnectionState(next);
  };

  const closeActiveStream = () => {
    if (unsubscribe) {
      const cleanup = unsubscribe;
      unsubscribe = null;
      cleanup();
    }
  };

  const start = () => {
    if (disposed || unsubscribe !== null) {
      return;
    }
    unsubscribe = options.subscribe(options.discussionId, {
      lastEventId,
      onOpen: () => {
        if (disposed) {
          return;
        }
        if (connectionState.phase !== "connected") {
          setConnectionState(resetStreamConnectionState());
        }
      },
      onEvent: (eventType, payload, eventId) => {
        if (disposed) {
          return;
        }
        if (eventId) {
          lastEventId = eventId;
          options.onLastEventId?.(eventId);
        }
        if (connectionState.phase !== "connected" || connectionState.consecutiveErrors > 0) {
          setConnectionState(resetStreamConnectionState());
        }
        options.onStreamState((current) =>
          current ? applyDiscussionSseEvent(current, eventType, payload) : current,
        );
      },
      onError: (info) => {
        if (disposed) {
          return;
        }
        const nextConnection = applyStreamConnectionError(connectionState, info);
        setConnectionState(nextConnection);
        if (nextConnection.phase === "disconnected") {
          closeActiveStream();
        }
      },
    });
  };

  const reconnect = async () => {
    if (disposed || reconnectInFlight) {
      return;
    }
    reconnectInFlight = true;
    closeActiveStream();
    setConnectionState({
      phase: "reconnecting",
      consecutiveErrors: 0,
      message: "Reconnecting to discussion stream...",
    });

    try {
      const detail = await options.fetchDiscussion(options.discussionId);
      if (disposed) {
        return;
      }
      if (typeof detail.last_event_seq === "number") {
        const currentNumeric =
          typeof lastEventId === "number"
            ? lastEventId
            : typeof lastEventId === "string"
              ? Number(lastEventId)
              : NaN;
        if (Number.isNaN(currentNumeric) || detail.last_event_seq > currentNumeric) {
          lastEventId = detail.last_event_seq;
          options.onLastEventId?.(lastEventId);
        }
      }
      options.onStreamState((current) => ({
        discussion: detail,
        typingHandles: isDiscussionRunning(detail.status)
          ? (current?.typingHandles ?? [])
          : [],
      }));
      setConnectionState(resetStreamConnectionState());
      if (isDiscussionRunning(detail.status)) {
        start();
      }
    } catch {
      if (disposed) {
        return;
      }
      setConnectionState({
        phase: "disconnected",
        consecutiveErrors: MAX_TRANSIENT_STREAM_ERRORS,
        message:
          "Unable to reconnect to the discussion stream. Your loaded messages are preserved.",
      });
    } finally {
      reconnectInFlight = false;
    }
  };

  const dispose = () => {
    if (disposed) {
      return;
    }
    disposed = true;
    closeActiveStream();
  };

  return {
    start,
    reconnect,
    dispose,
    getLastEventId: () => lastEventId,
  };
}
