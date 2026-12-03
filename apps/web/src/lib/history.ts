import type { DiscussionListResponse } from "./types.ts";

export function removeDiscussionFromList(
  current: DiscussionListResponse | undefined,
  deletedId: string,
): DiscussionListResponse | undefined {
  if (!current) {
    return current;
  }
  const filtered = current.items.filter((item) => item.id !== deletedId);
  if (filtered.length === current.items.length) {
    return current;
  }
  return {
    ...current,
    items: filtered,
  };
}

export function isDeletingDiscussion(
  deletingId: string | null,
  discussionId: string,
): boolean {
  return deletingId === discussionId;
}
