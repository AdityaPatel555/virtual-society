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
      return {
        discussion: {
          ...state.discussion,
          status: nextStatus,
          error: nextStatus === "running" ? null : state.discussion.error,
        },
        typingHandles: isDiscussionRunning(nextStatus) ? state.typingHandles : [],
      };
    }

    case "paused": {
      const data = payload as Partial<PausedEventPayload>;
      return {
        discussion: {
          ...state.discussion,
          status: "paused_no_model",
          error:
            typeof data.error === "string" && data.error.trim().length > 0
              ? data.error
              : "No model is currently available.",
        },
        typingHandles: [],
      };
    }

    case "completed": {
      const data = payload as Partial<CompletedEventPayload>;
      const nextStatus: DiscussionStatus =
        data.status === "stopped" ? "stopped" : "completed";
      return {
        discussion: {
          ...state.discussion,
          status: nextStatus,
        },
        typingHandles: [],
      };
    }

    default:
      return state;
  }
}
