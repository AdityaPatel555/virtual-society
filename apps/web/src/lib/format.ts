export function formatAuthorHandle(handle: string): string {
  const cleaned = handle.trim().replace(/^@+/, "").replace(/^u\//, "");
  return cleaned ? `u/${cleaned}` : "u/unknown";
}

export function formatCommentCount(count: number | undefined): string {
  const safeCount = Math.max(0, Math.trunc(count ?? 0));
  return safeCount === 1 ? "1 comment" : `${safeCount} comments`;
}

export function formatVisibilityLabel(visibility: string): "Public" | "Private" {
  return visibility === "private" ? "Private" : "Public";
}

export function formatRelativeTime(isoString: string, nowMs: number = Date.now()): string {
  const parsedMs = Date.parse(isoString);
  if (Number.isNaN(parsedMs)) {
    return isoString;
  }

  const diffSeconds = Math.max(0, Math.floor((nowMs - parsedMs) / 1000));
  if (diffSeconds < 45) {
    return "just now";
  }

  const diffMinutes = Math.floor(diffSeconds / 60);
  if (diffMinutes < 60) {
    return `${diffMinutes} min ago`;
  }

  const diffHours = Math.floor(diffMinutes / 60);
  if (diffHours < 24) {
    return diffHours === 1 ? "1 hr ago" : `${diffHours} hrs ago`;
  }

  const diffDays = Math.floor(diffHours / 24);
  if (diffDays < 7) {
    return diffDays === 1 ? "1 day ago" : `${diffDays} days ago`;
  }

  return formatShortDate(isoString);
}

export function formatShortDate(isoString: string): string {
  const parsed = new Date(isoString);
  if (Number.isNaN(parsed.getTime())) {
    return isoString;
  }
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(parsed);
}

export interface MentionMatch {
  start: number;
  end: number;
  query: string;
}

export function findMentionQuery(text: string, cursorPos: number): MentionMatch | null {
  const clampedCursor = Math.max(0, Math.min(cursorPos, text.length));
  const prefix = text.slice(0, clampedCursor);
  const match = /(?:^|\s)@([a-zA-Z0-9_]*)$/.exec(prefix);
  if (!match) {
    return null;
  }

  const query = match[1] ?? "";
  const atIndex = clampedCursor - query.length - 1;
  if (atIndex < 0 || text[atIndex] !== "@") {
    return null;
  }

  return {
    start: atIndex,
    end: clampedCursor,
    query: query.toLowerCase(),
  };
}

export function filterHandles(handles: readonly string[], query: string): string[] {
  const normalized = query.trim().toLowerCase().replace(/^@+/, "");
  if (!normalized) {
    return [...handles];
  }
  const prefixMatches: string[] = [];
  const substringMatches: string[] = [];
  for (const handle of handles) {
    const lower = handle.toLowerCase();
    if (lower.startsWith(normalized)) {
      prefixMatches.push(handle);
    } else if (lower.includes(normalized)) {
      substringMatches.push(handle);
    }
  }
  return [...prefixMatches, ...substringMatches];
}

export function applyMentionSuggestion(
  text: string,
  match: MentionMatch,
  handle: string,
): { nextText: string; nextCursorPos: number } {
  const cleanHandle = handle.replace(/^@+/, "").replace(/^u\//, "");
  const before = text.slice(0, match.start);
  const after = text.slice(match.end);
  const needsTrailingSpace = after.length === 0 || !/^\s/.test(after);
  const inserted = `@${cleanHandle}${needsTrailingSpace ? " " : ""}`;
  const nextText = `${before}${inserted}${after}`;
  return {
    nextText,
    nextCursorPos: before.length + inserted.length,
  };
}
