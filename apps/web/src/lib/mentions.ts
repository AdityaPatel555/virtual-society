import {
  applyMentionSuggestion,
  filterHandles,
  findMentionQuery,
  type MentionMatch,
} from "./format.ts";

export const DEFAULT_MAX_MENTION_SUGGESTIONS = 6;

export interface MentionAutocompleteState {
  match: MentionMatch | null;
  activeIndex: number;
}

export const INITIAL_MENTION_STATE: MentionAutocompleteState = {
  match: null,
  activeIndex: 0,
};

export function getMentionSuggestions(
  handles: readonly string[],
  match: MentionMatch | null,
  maxSuggestions: number = DEFAULT_MAX_MENTION_SUGGESTIONS,
): string[] {
  if (!match) {
    return [];
  }
  return filterHandles(handles, match.query).slice(0, Math.max(1, maxSuggestions));
}

export function syncMentionState(
  text: string,
  cursorPos: number | null,
): MentionAutocompleteState {
  if (cursorPos === null) {
    return INITIAL_MENTION_STATE;
  }
  return {
    match: findMentionQuery(text, cursorPos),
    activeIndex: 0,
  };
}

export function moveMentionActiveIndex(
  currentIndex: number,
  suggestionCount: number,
  direction: "up" | "down",
): number {
  if (suggestionCount <= 0) {
    return 0;
  }
  const clamped = Math.max(0, Math.min(currentIndex, suggestionCount - 1));
  if (direction === "down") {
    return (clamped + 1) % suggestionCount;
  }
  return (clamped - 1 + suggestionCount) % suggestionCount;
}

export function selectMentionFromState(
  text: string,
  state: MentionAutocompleteState,
  handle: string,
): {
  nextText: string;
  nextCursorPos: number;
  nextState: MentionAutocompleteState;
} | null {
  if (!state.match) {
    return null;
  }
  const { nextText, nextCursorPos } = applyMentionSuggestion(
    text,
    state.match,
    handle,
  );
  return {
    nextText,
    nextCursorPos,
    nextState: INITIAL_MENTION_STATE,
  };
}
