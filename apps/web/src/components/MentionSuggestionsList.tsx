import { formatAuthorHandle } from "../lib/format";

interface MentionSuggestionsListProps {
  suggestions: readonly string[];
  activeIndex: number;
  onSelect: (handle: string) => void;
  displayNamesByHandle?: Readonly<Record<string, string>>;
  className?: string;
}

export function MentionSuggestionsList({
  suggestions,
  activeIndex,
  onSelect,
  displayNamesByHandle,
  className = "",
}: MentionSuggestionsListProps) {
  if (suggestions.length === 0) {
    return null;
  }

  return (
    <div
      role="listbox"
      aria-label="Mention suggestions"
      className={`overflow-hidden rounded-xl border border-border-subtle bg-surface p-1 ${className}`.trim()}
    >
      {suggestions.map((handle, index) => {
        const active = index === activeIndex;
        const displayName = displayNamesByHandle?.[handle];
        return (
          <button
            key={handle}
            type="button"
            role="option"
            aria-selected={active}
            onMouseDown={(event) => {
              event.preventDefault();
              onSelect(handle);
            }}
            className={`flex w-full items-center justify-between gap-2 rounded-lg px-3 py-1.5 text-left text-xs transition-colors ${
              active
                ? "bg-surface-elevated text-text-primary"
                : "text-text-secondary hover:bg-surface-elevated hover:text-text-primary"
            }`}
          >
            <span className="font-medium">{formatAuthorHandle(handle)}</span>
            {displayName ? (
              <span className="truncate text-text-muted">{displayName}</span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}
