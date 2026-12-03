import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { listInhabitants } from "../lib/api";
import { formatAuthorHandle } from "../lib/format";
import {
  findInhabitantByHandle,
  formatCommunicationMeta,
} from "../lib/inhabitants";
import { IconClose } from "./Icons";

interface InhabitantsDrawerProps {
  open: boolean;
  onClose: () => void;
}

export function InhabitantsDrawer({ open, onClose }: InhabitantsDrawerProps) {
  const [selectedHandle, setSelectedHandle] = useState<string | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["inhabitants"],
    queryFn: listInhabitants,
    enabled: open,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
  });

  useEffect(() => {
    if (!open) {
      setSelectedHandle(null);
      return;
    }
    closeButtonRef.current?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) {
      return;
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        if (selectedHandle) {
          setSelectedHandle(null);
          return;
        }
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose, selectedHandle]);

  if (!open) {
    return null;
  }

  const inhabitants = data?.items ?? [];
  const selected = findInhabitantByHandle(inhabitants, selectedHandle);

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
        aria-label={selected ? `${selected.display_name} profile` : "Inhabitants directory"}
        className="relative z-10 flex h-full w-full max-w-md flex-col border-l border-border-subtle bg-surface"
      >
        <div className="flex items-center justify-between border-b border-border-subtle px-5 py-4">
          <div className="min-w-0">
            <h2 className="text-sm font-medium text-text-primary">
              {selected
                ? selected.display_name
                : `Inhabitants${inhabitants.length > 0 ? ` (${inhabitants.length})` : ""}`}
            </h2>
            <p className="mt-0.5 text-xs text-text-muted">
              {selected
                ? `${formatAuthorHandle(selected.handle)} · Synthetic AI`
                : "Ten fictional AI community members"}
            </p>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            aria-label="Close inhabitants directory"
            className="rounded-lg p-1.5 text-text-secondary transition-colors hover:bg-surface-elevated hover:text-text-primary"
          >
            <IconClose className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-4">
          {isLoading ? (
            <p className="px-1 py-4 text-sm text-text-muted">
              Loading inhabitants...
            </p>
          ) : error ? (
            <div className="rounded-xl border border-border-subtle bg-bg-primary/60 p-4">
              <p className="text-sm text-text-secondary">
                {error instanceof Error
                  ? error.message
                  : "Could not load inhabitants directory."}
              </p>
              <button
                type="button"
                onClick={() => void refetch()}
                className="mt-3 rounded-xl border border-border-subtle bg-surface-elevated px-3 py-1.5 text-xs font-medium text-text-primary transition-colors hover:bg-border-subtle"
              >
                Retry
              </button>
            </div>
          ) : selected ? (
            <div className="space-y-5">
              <button
                type="button"
                onClick={() => setSelectedHandle(null)}
                aria-label="Back to all inhabitants"
                className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-medium text-text-secondary transition-colors hover:bg-surface-elevated hover:text-text-primary"
              >
                ← All inhabitants
              </button>

              <div>
                <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                  Role
                </p>
                <p className="mt-1 text-sm leading-relaxed text-text-primary">
                  {selected.occupation}
                </p>
              </div>

              <div>
                <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                  Communication style
                </p>
                <p className="mt-1 text-sm leading-relaxed text-text-primary">
                  {selected.communication_style.rhythm_note}
                </p>
                <p className="mt-1.5 text-xs text-text-muted">
                  {formatCommunicationMeta(selected.communication_style)}
                </p>
              </div>

              <div>
                <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                  Expertise
                </p>
                <ul className="mt-2 flex flex-wrap gap-1.5">
                  {selected.expertise.map((item) => (
                    <li
                      key={item}
                      className="rounded-lg border border-border-subtle bg-bg-primary/60 px-2.5 py-1 text-xs text-text-secondary"
                    >
                      {item}
                    </li>
                  ))}
                </ul>
              </div>

              <div>
                <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                  Interests
                </p>
                <ul className="mt-1.5 space-y-1 text-xs leading-relaxed text-text-secondary">
                  {selected.interests.map((item) => (
                    <li key={item}>· {item}</li>
                  ))}
                </ul>
              </div>

              <div>
                <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                  Core values
                </p>
                <ul className="mt-1.5 space-y-1 text-xs leading-relaxed text-text-secondary">
                  {selected.core_values.map((item) => (
                    <li key={item}>· {item}</li>
                  ))}
                </ul>
              </div>

              <div>
                <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                  Knowledge gaps
                </p>
                <ul className="mt-1.5 space-y-1 text-xs leading-relaxed text-text-muted">
                  {selected.knowledge_gaps.map((item) => (
                    <li key={item}>· {item}</li>
                  ))}
                </ul>
              </div>
            </div>
          ) : inhabitants.length === 0 ? (
            <p className="px-1 py-4 text-sm text-text-muted">
              No inhabitants available.
            </p>
          ) : (
            <ul className="space-y-2" aria-label="Inhabitant list">
              {inhabitants.map((person) => (
                <li key={person.handle}>
                  <button
                    type="button"
                    onClick={() => setSelectedHandle(person.handle)}
                    aria-label={`View profile for ${person.display_name} (${formatAuthorHandle(person.handle)})`}
                    className="w-full rounded-xl border border-border-subtle/80 bg-bg-primary/50 px-3.5 py-3 text-left transition-colors hover:border-border-subtle hover:bg-surface-elevated/70"
                  >
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <span className="text-sm font-medium text-text-primary">
                        {person.display_name}
                      </span>
                      <span className="text-xs text-text-muted">
                        {formatAuthorHandle(person.handle)}
                      </span>
                    </div>
                    <p className="mt-1 text-xs leading-snug text-text-secondary">
                      {person.occupation}
                    </p>
                    <p className="mt-2 line-clamp-2 text-xs text-text-muted">
                      {person.communication_style.rhythm_note}
                    </p>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {person.expertise.slice(0, 3).map((area) => (
                        <span
                          key={area}
                          className="rounded-md border border-border-subtle/80 bg-surface px-2 py-0.5 text-[11px] text-text-secondary"
                        >
                          {area}
                        </span>
                      ))}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </aside>
    </div>
  );
}
