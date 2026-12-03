import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { getInhabitantState, listInhabitants } from "../lib/api";
import { formatAuthorHandle, formatShortDate } from "../lib/format";
import {
  findInhabitantByHandle,
  formatCommunicationMeta,
  formatStanceLabel,
  formatTopicLabel,
  formatUnitPercent,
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

  const stateQuery = useQuery({
    queryKey: ["inhabitant-state", selected?.handle ?? null],
    queryFn: () => getInhabitantState(selected!.handle),
    enabled: open && Boolean(selected),
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  });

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

              <div className="border-t border-border-subtle pt-4">
                <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                  Public evolution
                </p>
                <p className="mt-1 text-xs leading-relaxed text-text-muted">
                  Simulated state updated only by completed public discussions — private discussions
                  never appear here.
                </p>

                {stateQuery.isLoading ? (
                  <p className="mt-3 text-xs text-text-muted">Loading public state...</p>
                ) : stateQuery.isError ? (
                  <div className="mt-3 rounded-xl border border-border-subtle bg-bg-primary/60 p-3">
                    <p className="text-xs text-text-secondary">
                      {stateQuery.error instanceof Error
                        ? stateQuery.error.message
                        : "Could not load public inhabitant state."}
                    </p>
                    <button
                      type="button"
                      onClick={() => void stateQuery.refetch()}
                      className="mt-2 rounded-lg border border-border-subtle bg-surface-elevated px-2.5 py-1 text-xs text-text-primary transition-colors hover:bg-border-subtle"
                    >
                      Retry
                    </button>
                  </div>
                ) : stateQuery.data ? (
                  <div className="mt-4 space-y-5">
                    <div>
                      <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                        Beliefs ({stateQuery.data.beliefs.length})
                      </p>
                      {stateQuery.data.beliefs.length === 0 ? (
                        <p className="mt-1.5 text-xs text-text-muted">
                          No public beliefs recorded yet.
                        </p>
                      ) : (
                        <ul className="mt-2 space-y-2.5">
                          {stateQuery.data.beliefs.map((belief) => (
                            <li
                              key={belief.topic_key}
                              className="rounded-xl border border-border-subtle/80 bg-bg-primary/50 p-3"
                            >
                              <div className="flex flex-wrap items-baseline justify-between gap-1.5">
                                <span className="text-xs font-medium text-text-primary">
                                  {formatTopicLabel(belief.topic_key)}
                                </span>
                                <span className="text-[11px] text-text-muted">
                                  {belief.source === "baseline" ? "Baseline" : "Public discussion"}
                                </span>
                              </div>
                              <p className="mt-1 text-[11px] text-text-secondary">
                                {formatStanceLabel(belief.stance)} · Certainty{" "}
                                {formatUnitPercent(belief.certainty)}
                              </p>
                              <p className="mt-1.5 text-xs leading-relaxed text-text-secondary">
                                {belief.rationale}
                              </p>
                              <p className="mt-1.5 text-[11px] text-text-muted">
                                Updated {formatShortDate(belief.updated_at)}
                                {belief.evidence_count > 0
                                  ? ` · ${belief.evidence_count} public reference(s)`
                                  : ""}
                              </p>
                            </li>
                          ))}
                        </ul>
                      )}

                      {stateQuery.data.opinion_evolution.length > 0 ? (
                        <div className="mt-3 space-y-1.5">
                          <p className="text-[11px] font-medium text-text-muted">
                            Recent public stance updates
                          </p>
                          <ul className="space-y-1.5">
                            {stateQuery.data.opinion_evolution.slice(0, 5).map((entry, idx) => (
                              <li
                                key={`${entry.topic_key}-${entry.recorded_at}-${idx}`}
                                className="rounded-lg border border-border-subtle/60 bg-bg-primary/40 px-2.5 py-2 text-xs"
                              >
                                <div className="flex flex-wrap items-center justify-between gap-1">
                                  <span className="font-medium text-text-secondary">
                                    {formatTopicLabel(entry.topic_key)}
                                  </span>
                                  <span className="text-[11px] text-text-muted">
                                    {entry.previous_stance.toFixed(2)} →{" "}
                                    {entry.new_stance.toFixed(2)} ·{" "}
                                    {formatShortDate(entry.recorded_at)}
                                  </span>
                                </div>
                                <p className="mt-1 text-[11px] leading-relaxed text-text-muted">
                                  {entry.explanation}
                                </p>
                              </li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                    </div>

                    <div>
                      <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                        Public memories (
                        {stateQuery.data.episodic_memories.length +
                          stateQuery.data.semantic_memories.length}
                        )
                      </p>
                      {stateQuery.data.semantic_memories.length === 0 &&
                      stateQuery.data.episodic_memories.length === 0 ? (
                        <p className="mt-1.5 text-xs text-text-muted">
                          No consolidated public memories yet.
                        </p>
                      ) : (
                        <div className="mt-2 space-y-2.5">
                          {stateQuery.data.semantic_memories.map((sem) => (
                            <div
                              key={sem.semantic_id}
                              className="rounded-xl border border-border-subtle/80 bg-bg-primary/50 p-3"
                            >
                              <div className="flex items-baseline justify-between gap-2">
                                <span className="text-[11px] font-medium text-text-secondary">
                                  Takeaway · {formatTopicLabel(sem.topic_key)}
                                </span>
                                <span className="text-[11px] text-text-muted">
                                  {formatUnitPercent(sem.confidence)} confidence
                                </span>
                              </div>
                              <p className="mt-1 text-xs leading-relaxed text-text-primary">
                                {sem.conclusion}
                              </p>
                              <p className="mt-1 text-[11px] text-text-muted">
                                {sem.supporting_episode_count} episode(s) ·{" "}
                                {formatShortDate(sem.updated_at)}
                              </p>
                            </div>
                          ))}

                          {stateQuery.data.episodic_memories.map((ep) => (
                            <div
                              key={ep.memory_id}
                              className="rounded-xl border border-border-subtle/70 bg-bg-primary/40 p-3"
                            >
                              <p className="text-xs leading-relaxed text-text-secondary">
                                {ep.summary}
                              </p>
                              <p className="mt-1.5 text-[11px] text-text-muted">
                                {formatShortDate(ep.created_at)} ·{" "}
                                <Link
                                  to="/d/$discussionId"
                                  params={{ discussionId: ep.discussion_id }}
                                  onClick={onClose}
                                  className="underline underline-offset-2 hover:text-text-secondary"
                                >
                                  {ep.discussion_question}
                                </Link>
                              </p>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    <div>
                      <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                        Public relationships ({stateQuery.data.relationships.length})
                      </p>
                      {stateQuery.data.relationships.length === 0 ? (
                        <p className="mt-1.5 text-xs text-text-muted">
                          No public interaction history yet.
                        </p>
                      ) : (
                        <ul className="mt-2 space-y-2">
                          {stateQuery.data.relationships.map((rel) => (
                            <li
                              key={rel.target_handle}
                              className="rounded-xl border border-border-subtle/80 bg-bg-primary/50 p-3"
                            >
                              <div className="flex flex-wrap items-baseline justify-between gap-2">
                                <span className="text-xs font-medium text-text-primary">
                                  {formatAuthorHandle(rel.target_handle)}
                                </span>
                                <span className="text-[11px] text-text-muted">
                                  {rel.interaction_count} interaction(s) ·{" "}
                                  {formatShortDate(rel.last_interaction_at)}
                                </span>
                              </div>
                              <p className="mt-1 text-[11px] text-text-muted">
                                Trust {formatUnitPercent(rel.trust)} · Respect{" "}
                                {formatUnitPercent(rel.respect)} · Affinity{" "}
                                {formatUnitPercent(rel.affinity)}
                              </p>
                              {rel.notes.length > 0 ? (
                                <p className="mt-1 text-[11px] text-text-secondary">
                                  {rel.notes[rel.notes.length - 1]}
                                </p>
                              ) : null}
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  </div>
                ) : null}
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
