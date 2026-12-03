import { useCallback, useMemo, useState, type KeyboardEvent, type RefObject } from "react";
import {
  DEFAULT_MAX_MENTION_SUGGESTIONS,
  INITIAL_MENTION_STATE,
  getMentionSuggestions,
  moveMentionActiveIndex,
  selectMentionFromState,
  syncMentionState,
  type MentionAutocompleteState,
} from "./mentions";

export interface UseMentionAutocompleteOptions {
  value: string;
  onChangeValue: (nextValue: string) => void;
  handles: readonly string[];
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  onResize?: (element: HTMLTextAreaElement) => void;
  maxSuggestions?: number;
}

export function useMentionAutocomplete({
  value,
  onChangeValue,
  handles,
  textareaRef,
  onResize,
  maxSuggestions = DEFAULT_MAX_MENTION_SUGGESTIONS,
}: UseMentionAutocompleteOptions) {
  const [mentionState, setMentionState] = useState<MentionAutocompleteState>(
    INITIAL_MENTION_STATE,
  );

  const suggestions = useMemo(
    () => getMentionSuggestions(handles, mentionState.match, maxSuggestions),
    [handles, mentionState.match, maxSuggestions],
  );

  const activeIndex =
    suggestions.length > 0
      ? Math.min(mentionState.activeIndex, suggestions.length - 1)
      : 0;

  const dismiss = useCallback(() => {
    setMentionState(INITIAL_MENTION_STATE);
  }, []);

  const syncFromCursor = useCallback(
    (nextValue: string, cursorPos: number | null) => {
      setMentionState(syncMentionState(nextValue, cursorPos));
    },
    [],
  );

  const handleTextChange = useCallback(
    (nextValue: string, cursorPos: number | null) => {
      onChangeValue(nextValue);
      syncFromCursor(nextValue, cursorPos);
    },
    [onChangeValue, syncFromCursor],
  );

  const chooseMention = useCallback(
    (handle: string) => {
      const result = selectMentionFromState(value, mentionState, handle);
      if (!result) {
        return;
      }
      onChangeValue(result.nextText);
      setMentionState(result.nextState);
      window.requestAnimationFrame(() => {
        const element = textareaRef.current;
        if (!element) {
          return;
        }
        element.focus();
        element.setSelectionRange(result.nextCursorPos, result.nextCursorPos);
        onResize?.(element);
      });
    },
    [mentionState, onChangeValue, onResize, textareaRef, value],
  );

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLTextAreaElement>): boolean => {
      if (suggestions.length > 0) {
        if (event.key === "ArrowDown") {
          event.preventDefault();
          setMentionState((current) => ({
            ...current,
            activeIndex: moveMentionActiveIndex(
              current.activeIndex,
              suggestions.length,
              "down",
            ),
          }));
          return true;
        }
        if (event.key === "ArrowUp") {
          event.preventDefault();
          setMentionState((current) => ({
            ...current,
            activeIndex: moveMentionActiveIndex(
              current.activeIndex,
              suggestions.length,
              "up",
            ),
          }));
          return true;
        }
        if (event.key === "Escape") {
          event.preventDefault();
          dismiss();
          return true;
        }
        if (
          (event.key === "Enter" || event.key === "Tab") &&
          !event.shiftKey &&
          !event.nativeEvent.isComposing
        ) {
          const chosen = suggestions[activeIndex];
          if (chosen) {
            event.preventDefault();
            chooseMention(chosen);
            return true;
          }
        }
      } else if (mentionState.match !== null && event.key === "Escape") {
        event.preventDefault();
        dismiss();
        return true;
      }

      return false;
    },
    [activeIndex, chooseMention, dismiss, mentionState.match, suggestions],
  );

  const handleKeyUp = useCallback(
    (event: KeyboardEvent<HTMLTextAreaElement>) => {
      if (
        event.key === "ArrowDown" ||
        event.key === "ArrowUp" ||
        event.key === "Enter" ||
        event.key === "Escape" ||
        event.key === "Tab"
      ) {
        return;
      }
      syncFromCursor(event.currentTarget.value, event.currentTarget.selectionStart);
    },
    [syncFromCursor],
  );

  return {
    suggestions,
    activeIndex,
    isOpen: suggestions.length > 0,
    hasActiveQuery: mentionState.match !== null,
    dismiss,
    syncFromCursor,
    handleTextChange,
    chooseMention,
    handleKeyDown,
    handleKeyUp,
  };
}
