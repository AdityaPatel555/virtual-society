import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useRef, useState } from "react";
import { DiagnosticsDrawer } from "../components/DiagnosticsDrawer";
import { HistoryDrawer } from "../components/HistoryDrawer";
import { IconHistory } from "../components/Icons";
import { InhabitantsDrawer } from "../components/InhabitantsDrawer";
import { MentionSuggestionsList } from "../components/MentionSuggestionsList";
import {
  createDiscussion,
  getProvidersStatus,
  listInhabitants,
  listRecentPublicDiscussions,
} from "../lib/api";
import {
  CANONICAL_INHABITANT_HANDLES,
  PRIVATE_VISIBILITY_NOTICE,
  PUBLIC_VISIBILITY_NOTICE,
} from "../lib/constants";
import { formatCommentCount, formatRelativeTime } from "../lib/format";
import { deriveProviderReadiness } from "../lib/readiness";
import { useMentionAutocomplete } from "../lib/useMentionAutocomplete";
import type { DiscussionVisibility } from "../lib/types";
import { useNavigate } from "@tanstack/react-router";

const RECENT_LIMIT = 5;

function SocietyAmbientVisual() {
  return (
    <div
      aria-hidden="true"
      className="relative hidden h-44 w-full overflow-hidden md:block lg:h-48"
    >
      <svg
        viewBox="0 0 420 220"
        className="h-full w-full"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <defs>
          <radialGradient id="lobby-lamp-glow" cx="50%" cy="22%" r="65%">
            <stop offset="0%" stopColor="#d8b98a" stopOpacity="0.24" />
            <stop offset="45%" stopColor="#a38a66" stopOpacity="0.08" />
            <stop offset="100%" stopColor="#0b0c0e" stopOpacity="0" />
          </radialGradient>
          <linearGradient id="lobby-table-top" x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor="#2a2824" stopOpacity="0.85" />
            <stop offset="100%" stopColor="#141619" stopOpacity="0.95" />
          </linearGradient>
        </defs>

        <rect width="420" height="220" fill="#0b0c0e" />
        <rect width="420" height="220" fill="url(#lobby-lamp-glow)" />

        {/* Quiet architectural shelving lines in far background */}
        <g opacity="0.16" stroke="#8b929e" strokeWidth="1">
          <rect x="28" y="34" width="76" height="106" rx="2" />
          <line x1="28" y1="68" x2="104" y2="68" />
          <line x1="28" y1="102" x2="104" y2="102" />
          <rect x="316" y="34" width="76" height="106" rx="2" />
          <line x1="316" y1="68" x2="392" y2="68" />
          <line x1="316" y1="102" x2="392" y2="102" />
        </g>

        {/* Pendant lamp */}
        <line x1="210" y1="0" x2="210" y2="28" stroke="#4a4e57" strokeWidth="1.5" />
        <path
          d="M188 44 C188 31, 232 31, 232 44 Z"
          fill="#1b1e23"
          stroke="#4f545e"
          strokeWidth="1"
        />
        <ellipse cx="210" cy="45" rx="14" ry="2.5" fill="#e5c899" fillOpacity="0.45" />

        {/* Back chairs around roundtable */}
        <rect x="148" y="106" width="24" height="28" rx="6" fill="#171a1f" stroke="#2c313a" />
        <rect x="198" y="100" width="24" height="28" rx="6" fill="#171a1f" stroke="#2c313a" />
        <rect x="248" y="106" width="24" height="28" rx="6" fill="#171a1f" stroke="#2c313a" />

        {/* Shared roundtable */}
        <ellipse
          cx="210"
          cy="144"
          rx="118"
          ry="24"
          fill="url(#lobby-table-top)"
          stroke="#363a42"
          strokeWidth="1"
        />
        <ellipse cx="210" cy="142" rx="74" ry="12" fill="#d8b98a" fillOpacity="0.09" />

        {/* Foreground chairs */}
        <rect x="92" y="132" width="24" height="34" rx="6" fill="#13161a" stroke="#282c34" />
        <rect x="304" y="132" width="24" height="34" rx="6" fill="#13161a" stroke="#282c34" />
        <rect x="142" y="158" width="28" height="38" rx="7" fill="#101216" stroke="#252930" />
        <rect x="250" y="158" width="28" height="38" rx="7" fill="#101216" stroke="#252930" />
      </svg>
      <div className="pointer-events-none absolute inset-0 bg-gradient-to-r from-bg-primary/60 via-transparent to-bg-primary/40" />
      <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-bg-primary/70 via-transparent to-transparent" />
    </div>
  );
}

export function HomePage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [question, setQuestion] = useState("");
  const [visibility, setVisibility] = useState<DiscussionVisibility>("public");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [inhabitantsOpen, setInhabitantsOpen] = useState(false);
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const {
    data: recentData,
    isLoading: isRecentLoading,
    error: recentError,
    refetch: refetchRecent,
  } = useQuery({
    queryKey: ["discussions", "recent", RECENT_LIMIT],
    queryFn: () => listRecentPublicDiscussions(RECENT_LIMIT),
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  });

  const {
    data: providerStatus,
    isLoading: isProviderLoading,
    isError: isProviderError,
    isFetching: isProviderFetching,
    refetch: refetchProviderStatus,
  } = useQuery({
    queryKey: ["providers", "status"],
    queryFn: getProvidersStatus,
    staleTime: 15_000,
    refetchOnWindowFocus: true,
    retry: 1,
  });

  const readiness = deriveProviderReadiness({
    visibility,
    status: providerStatus,
    isLoading: isProviderLoading,
    isError: isProviderError,
  });

  const { data: inhabitantsData } = useQuery({
    queryKey: ["inhabitants"],
    queryFn: listInhabitants,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
  });

  const inhabitantHandles = useMemo(
    () =>
      inhabitantsData?.items.map((item) => item.handle) ??
      CANONICAL_INHABITANT_HANDLES,
    [inhabitantsData],
  );

  const displayNamesByHandle = useMemo(() => {
    const map: Record<string, string> = {};
    for (const item of inhabitantsData?.items ?? []) {
      map[item.handle] = item.display_name;
    }
    return map;
  }, [inhabitantsData]);

  const recentDiscussions = (recentData?.items ?? []).slice(0, RECENT_LIMIT);

  const resizeTextarea = useCallback((element: HTMLTextAreaElement) => {
    element.style.height = "auto";
    const maxHeight = 220;
    element.style.height = `${Math.min(element.scrollHeight, maxHeight)}px`;
    element.style.overflowY = element.scrollHeight > maxHeight ? "auto" : "hidden";
  }, []);

  const handleQuestionValueChange = useCallback(
    (nextValue: string) => {
      setQuestion(nextValue);
      if (validationError && nextValue.trim()) {
        setValidationError(null);
      }
    },
    [validationError],
  );

  const mention = useMentionAutocomplete({
    value: question,
    onChangeValue: handleQuestionValueChange,
    handles: inhabitantHandles,
    textareaRef,
    onResize: resizeTextarea,
  });

  async function handleSubmit() {
    const trimmed = question.trim();
    if (!trimmed) {
      setValidationError("Enter a question to start a discussion.");
      textareaRef.current?.focus();
      return;
    }
    if (isSubmitting) {
      return;
    }

    mention.dismiss();
    setValidationError(null);
    setSubmitError(null);
    setIsSubmitting(true);

    try {
      const created = await createDiscussion({
        question: trimmed,
        visibility,
      });
      void queryClient.invalidateQueries({ queryKey: ["discussions", "recent"] });
      void queryClient.invalidateQueries({ queryKey: ["discussions", "history"] });
      await navigate({
        to: "/d/$discussionId",
        params: { discussionId: created.id },
      });
    } catch (error) {
      setSubmitError(
        error instanceof Error ? error.message : "Could not start discussion.",
      );
      setIsSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col bg-bg-primary text-text-primary">
      <header className="border-b border-border-subtle/70">
        <div className="mx-auto flex w-full max-w-[920px] items-center justify-between px-5 py-3.5">
          <span className="font-serif text-[17px] tracking-tight text-text-primary">
            Virtual Society
          </span>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setDiagnosticsOpen(true)}
              aria-label="Open runtime diagnostics"
              className="rounded-xl px-2.5 py-1.5 text-xs font-medium text-text-secondary transition-colors hover:bg-surface hover:text-text-primary"
            >
              Diagnostics
            </button>
            <button
              type="button"
              onClick={() => setInhabitantsOpen(true)}
              aria-label="Open inhabitants directory"
              className="rounded-xl px-2.5 py-1.5 text-xs font-medium text-text-secondary transition-colors hover:bg-surface hover:text-text-primary"
            >
              Inhabitants
            </button>
            <button
              type="button"
              onClick={() => setHistoryOpen(true)}
              aria-label="Open discussion history"
              className="rounded-xl p-2 text-text-secondary transition-colors hover:bg-surface hover:text-text-primary"
            >
              <IconHistory className="h-4 w-4" />
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-[920px] flex-1 px-5 pb-16 pt-8 sm:pt-10">
        <section
          aria-label="Society overview"
          className="grid gap-6 md:grid-cols-[1.15fr_0.85fr] md:items-center md:gap-8"
        >
          <div>
            <div className="flex items-center gap-3">
              <span className="text-[11px] font-medium uppercase tracking-[0.16em] text-text-muted">
                The Society
              </span>
              <span className="h-px w-8 bg-border-subtle" aria-hidden="true" />
            </div>

            <h1 className="mt-3 font-serif text-[30px] leading-[1.14] font-normal tracking-tight text-text-primary sm:text-[38px]">
              A place for ideas, people and perspectives.
            </h1>

            <p className="mt-3.5 max-w-[46ch] text-sm leading-relaxed text-text-secondary sm:text-[15px]">
              Ten individual inhabitants. Different experiences, beliefs and
              interests. Join an existing conversation or start something new with
              the society.
            </p>
          </div>

          <SocietyAmbientVisual />
        </section>

        <section aria-labelledby="start-discussion-heading" className="mt-8">
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void handleSubmit();
            }}
            className="rounded-2xl border border-border-subtle bg-surface p-4 sm:p-5"
          >
            <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-text-muted">
              Start a discussion
            </p>
            <h2
              id="start-discussion-heading"
              className="mt-1.5 font-serif text-lg font-normal text-text-primary sm:text-[20px]"
            >
              What would you like to discuss with the society?
            </h2>

            <div className="mt-3.5 rounded-xl border border-border-subtle/90 bg-bg-primary/65 px-3.5 py-2.5 transition-colors focus-within:border-accent">
              <label htmlFor="home-question-input" className="sr-only">
                What would you like to discuss with the society?
              </label>
              <textarea
                ref={textareaRef}
                id="home-question-input"
                rows={2}
                value={question}
                onChange={(event) => {
                  resizeTextarea(event.currentTarget);
                  mention.handleTextChange(
                    event.target.value,
                    event.currentTarget.selectionStart,
                  );
                }}
                onClick={(event) => {
                  mention.syncFromCursor(
                    event.currentTarget.value,
                    event.currentTarget.selectionStart,
                  );
                }}
                onBlur={() => mention.dismiss()}
                onKeyUp={mention.handleKeyUp}
                onKeyDown={(event) => {
                  if (mention.handleKeyDown(event)) {
                    return;
                  }
                  if (
                    event.key === "Enter" &&
                    !event.shiftKey &&
                    !event.nativeEvent.isComposing
                  ) {
                    event.preventDefault();
                    void handleSubmit();
                  }
                }}
                placeholder="Start a conversation, share a question, or type @ to mention an inhabitant..."
                disabled={isSubmitting}
                className="min-h-[60px] w-full resize-none overflow-hidden bg-transparent text-[15px] leading-relaxed text-text-primary placeholder:text-text-muted focus:outline-none disabled:opacity-60"
              />
            </div>

            <MentionSuggestionsList
              suggestions={mention.suggestions}
              activeIndex={mention.activeIndex}
              onSelect={mention.chooseMention}
              displayNamesByHandle={displayNamesByHandle}
              className="mt-2"
            />

            <div className="mt-3.5 flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3">
                <div
                  role="radiogroup"
                  aria-label="Discussion visibility"
                  className="inline-flex rounded-xl border border-border-subtle bg-bg-primary/60 p-0.5"
                >
                  {(["public", "private"] as const).map((option) => {
                    const selected = visibility === option;
                    const label = option === "public" ? "Public" : "Private";
                    return (
                      <button
                        key={option}
                        type="button"
                        role="radio"
                        aria-checked={selected}
                        onClick={() => setVisibility(option)}
                        className={`rounded-lg px-3 py-1 text-xs font-medium transition-colors ${
                          selected
                            ? "bg-surface-elevated text-text-primary"
                            : "text-text-muted hover:text-text-secondary"
                        }`}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>

                <p className="text-xs text-text-muted">
                  {visibility === "public"
                    ? PUBLIC_VISIBILITY_NOTICE
                    : PRIVATE_VISIBILITY_NOTICE}
                </p>
              </div>

              <button
                type="submit"
                disabled={isSubmitting}
                aria-label="Start discussion"
                className="inline-flex items-center gap-1.5 rounded-xl bg-text-primary px-4 py-2 text-xs font-medium text-bg-primary transition-colors hover:bg-text-primary/90 disabled:opacity-50"
              >
                <span>{isSubmitting ? "Starting..." : "Start discussion →"}</span>
              </button>
            </div>

            {validationError ? (
              <p className="mt-2.5 text-xs text-text-secondary">
                {validationError}
              </p>
            ) : null}

            {submitError ? (
              <p className="mt-2.5 text-xs text-text-secondary">{submitError}</p>
            ) : null}
          </form>

          {readiness.kind === "ready" && readiness.subtleText ? (
            <p className="mt-2.5 px-1 text-xs text-text-muted">
              {readiness.subtleText}
            </p>
          ) : null}

          {readiness.title ? (
            <div
              role="status"
              aria-live="polite"
              className="mt-3 rounded-2xl border border-border-subtle bg-surface px-4 py-3"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-medium text-text-primary">
                    {readiness.title}
                  </p>
                  {readiness.detail ? (
                    <p className="mt-1 text-xs leading-relaxed text-text-secondary">
                      {readiness.detail}
                    </p>
                  ) : null}
                  {readiness.command ? (
                    <code className="mt-2 inline-block rounded-lg border border-border-subtle bg-bg-primary/70 px-2.5 py-1 font-mono text-[11px] text-text-primary">
                      {readiness.command}
                    </code>
                  ) : null}
                </div>

                {readiness.showCheckAgain ? (
                  <button
                    type="button"
                    onClick={() => void refetchProviderStatus()}
                    disabled={isProviderFetching}
                    className="shrink-0 rounded-xl border border-border-subtle bg-surface-elevated px-3 py-1.5 text-xs font-medium text-text-primary transition-colors hover:bg-border-subtle disabled:opacity-50"
                  >
                    {isProviderFetching ? "Checking..." : "Check again"}
                  </button>
                ) : null}
              </div>
            </div>
          ) : null}
        </section>

        <section aria-labelledby="recent-conversations-heading" className="mt-9">
          <div className="flex items-center justify-between gap-3">
            <h2
              id="recent-conversations-heading"
              className="font-serif text-lg font-normal text-text-primary sm:text-[19px]"
            >
              Recent conversations
            </h2>

            <button
              type="button"
              onClick={() => setHistoryOpen(true)}
              className="text-xs font-medium text-text-secondary transition-colors hover:text-text-primary"
            >
              View history →
            </button>
          </div>

          <div className="mt-3 overflow-hidden rounded-2xl border border-border-subtle bg-surface">
            {isRecentLoading ? (
              <div
                aria-label="Loading recent conversations"
                className="divide-y divide-border-subtle/70"
              >
                {[0, 1, 2].map((idx) => (
                  <div key={idx} className="px-4 py-3.5 sm:px-5">
                    <div className="h-4 w-3/4 rounded bg-surface-elevated" />
                    <div className="mt-2.5 h-3 w-40 rounded bg-surface-elevated/70" />
                  </div>
                ))}
              </div>
            ) : recentError ? (
              <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-5">
                <p className="text-sm text-text-secondary">
                  {recentError instanceof Error
                    ? recentError.message
                    : "Could not load recent public discussions."}
                </p>
                <button
                  type="button"
                  onClick={() => void refetchRecent()}
                  className="rounded-xl border border-border-subtle bg-surface-elevated px-3 py-1.5 text-xs font-medium text-text-primary transition-colors hover:bg-border-subtle"
                >
                  Retry
                </button>
              </div>
            ) : recentDiscussions.length === 0 ? (
              <div className="px-4 py-6 sm:px-5">
                <p className="text-sm font-medium text-text-primary">
                  No public conversations yet.
                </p>
                <p className="mt-1 text-xs text-text-muted">
                  Start the first discussion and give the society something to think
                  about.
                </p>
              </div>
            ) : (
              <ul className="divide-y divide-border-subtle/80">
                {recentDiscussions.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => {
                        void navigate({
                          to: "/d/$discussionId",
                          params: { discussionId: item.id },
                        });
                      }}
                      className="block w-full px-4 py-3.5 text-left transition-colors hover:bg-surface-elevated/60 sm:px-5"
                    >
                      <p className="line-clamp-2 text-[14px] font-medium leading-snug text-text-primary sm:text-[15px]">
                        {item.question}
                      </p>
                      <p className="mt-1.5 text-xs text-text-muted">
                        Public · {formatCommentCount(item.comment_count)} ·{" "}
                        {formatRelativeTime(item.updated_at)}
                      </p>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </main>

      <HistoryDrawer
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        onSelectDiscussion={(discussionId) => {
          void navigate({
            to: "/d/$discussionId",
            params: { discussionId },
          });
        }}
      />

      <InhabitantsDrawer
        open={inhabitantsOpen}
        onClose={() => setInhabitantsOpen(false)}
      />

      <DiagnosticsDrawer
        open={diagnosticsOpen}
        onClose={() => setDiagnosticsOpen(false)}
      />
    </div>
  );
}
