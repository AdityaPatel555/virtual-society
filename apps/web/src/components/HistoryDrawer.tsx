import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { listDiscussions } from "../lib/api";
import { formatShortDate, formatVisibilityLabel } from "../lib/format";
import { IconClose } from "./Icons";

interface HistoryDrawerProps {
  open: boolean;
  onClose: () => void;
  onSelectDiscussion: (discussionId: string) => void;
  activeDiscussionId?: string;
}

export function HistoryDrawer({
  open,
  onClose,
  onSelectDiscussion,
  activeDiscussionId,
}: HistoryDrawerProps) {
  const {
    data,
    isLoading,
    error,
    refetch,
  } = useQuery({
    queryKey: ["discussions", "history"],
    queryFn: listDiscussions,
    enabled: open,
  });

  useEffect(() => {
    if (!open) {
      return;
    }
    void refetch();
  }, [open, refetch]);

  useEffect(() => {
    if (!open) {
      return;
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  const items = data?.items ?? [];

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <div
        className="fixed inset-0 bg-black/60"
        aria-hidden="true"
        onClick={onClose}
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="Discussion history"
        className="relative z-10 flex h-full w-full max-w-sm flex-col border-l border-border-subtle bg-surface"
      >
        <div className="flex items-center justify-between border-b border-border-subtle px-5 py-4">
          <h2 className="text-sm font-medium text-text-primary">History</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close history"
            className="rounded-lg p-1.5 text-text-secondary transition-colors hover:bg-surface-elevated hover:text-text-primary"
          >
            <IconClose className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-3 py-3">
          {isLoading ? (
            <p className="px-2 py-4 text-sm text-text-muted">Loading discussions...</p>
          ) : error ? (
            <p className="px-2 py-4 text-sm text-text-secondary">
              {error instanceof Error ? error.message : "Could not load discussions."}
            </p>
          ) : items.length === 0 ? (
            <p className="px-2 py-4 text-sm text-text-muted">No discussions yet.</p>
          ) : (
            <ul className="space-y-1">
              {items.map((item) => {
                const isActive = item.id === activeDiscussionId;
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => {
                        onSelectDiscussion(item.id);
                        onClose();
                      }}
                      className={`w-full rounded-xl px-3 py-2.5 text-left transition-colors ${
                        isActive
                          ? "bg-surface-elevated text-text-primary"
                          : "hover:bg-surface-elevated/70 text-text-primary"
                      }`}
                    >
                      <p className="line-clamp-2 text-sm leading-snug text-text-primary">
                        {item.question}
                      </p>
                      <p className="mt-1 text-xs text-text-muted">
                        {formatShortDate(item.created_at)} · {formatVisibilityLabel(item.visibility)}
                      </p>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </aside>
    </div>
  );
}
