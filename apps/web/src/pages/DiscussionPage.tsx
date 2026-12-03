import { Link, useNavigate } from "@tanstack/react-router";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { HistoryDrawer } from "../components/HistoryDrawer";
import { IconHistory, IconSend, IconStop } from "../components/Icons";
import { MentionSuggestionsList } from "../components/MentionSuggestionsList";
import {
  ApiError,
  exportDiscussion,
  getDiscussion,
  postComment,
  resumeDiscussion,
  stopDiscussion,
  subscribeToDiscussionStream,
} from "../lib/api";
import { downloadTextFile } from "../lib/download";
import type { DiscussionExportFormat } from "../lib/export";
import {
  buildCommentTree,
  createDiscussionStreamSession,
  describeDiscussionStatusBanner,
  extractKnownHandles,
  getVisibleComments,
  INITIAL_CONNECTION_STATE,
  isDiscussionRunning,
  mergeDiscussionMessage,
  type CommentThreadNode,
  type DiscussionStreamSession,
  type DiscussionStreamState,
  type StreamConnectionState,
} from "../lib/discussionState";
import {
  formatAuthorHandle,
  formatRelativeTime,
  formatVisibilityLabel,
} from "../lib/format";
import { useMentionAutocomplete } from "../lib/useMentionAutocomplete";
import type { DiscussionMessage } from "../lib/types";

interface DiscussionPageProps {
  discussionId: string;
}

interface ReplyTarget {
  id: string;
  author_handle: string;
  snippet?: string;
}

const MAX_VISUAL_INDENT_DEPTH = 4;

function buildReplySnippet(content: string): string | undefined {
  const collapsed = content.replace(/\s+/g, " ").trim();
  if (!collapsed) {
    return undefined;
  }
  return collapsed.length > 72 ? `${collapsed.slice(0, 69)}...` : collapsed;
}

function formatCollapsedToggleLabel(descendantCount: number): string {
  return `Show ${descendantCount} ${descendantCount === 1 ? "reply" : "replies"}`;
}

interface CommentThreadItemProps {
  node: CommentThreadNode;
  collapsedIds: Readonly<Record<string, boolean>>;
  onToggleCollapse: (messageId: string) => void;
  onReply: (message: DiscussionMessage) => void;
}

function CommentThreadItem({
  node,
  collapsedIds,
  onToggleCollapse,
  onReply,
}: CommentThreadItemProps) {
  const isCollapsed = Boolean(collapsedIds[node.message.id]);
  const canToggleReplies = node.descendantCount >= 2;
  const hasChildren = node.children.length > 0;
  const shouldIndentChildren = node.depth < MAX_VISUAL_INDENT_DEPTH;

  return (
    <div className="min-w-0">
      <article className="min-w-0 space-y-1">
        <p className="text-xs text-text-secondary">
          {formatAuthorHandle(node.message.author_handle)} ·{" "}
          {formatRelativeTime(node.message.created_at)}
        </p>
        <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-text-primary">
          {node.message.content}
        </p>
        <div className="flex flex-wrap items-center gap-3 pt-0.5">
          <button
            type="button"
            onClick={() => onReply(node.message)}
            className="text-xs text-text-muted transition-colors hover:text-text-primary"
          >
            Reply
          </button>
          {canToggleReplies ? (
            <button
              type="button"
              aria-expanded={!isCollapsed}
              onClick={() => onToggleCollapse(node.message.id)}
              className="text-xs text-text-muted transition-colors hover:text-text-primary"
            >
              {isCollapsed
                ? formatCollapsedToggleLabel(node.descendantCount)
                : "Hide replies"}
            </button>
          ) : null}
        </div>
      </article>

      {hasChildren && !isCollapsed ? (
        <div
          className={
            shouldIndentChildren
              ? "mt-3 ml-1 min-w-0 space-y-3 border-l border-border-subtle pl-3 sm:ml-1.5 sm:pl-4"
              : "mt-3 min-w-0 space-y-3"
          }
        >
          {node.children.map((child) => (
            <CommentThreadItem
              key={child.message.id}
              node={child}
              collapsedIds={collapsedIds}
              onToggleCollapse={onToggleCollapse}
              onReply={onReply}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function DiscussionPage({ discussionId }: DiscussionPageProps) {
  const navigate = useNavigate();
  const [streamState, setStreamState] = useState<DiscussionStreamState | null>(
    null,
  );
  const [loadError, setLoadError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [historyOpen, setHistoryOpen] = useState(false);

  const [draft, setDraft] = useState("");
  const [replyTarget, setReplyTarget] = useState<ReplyTarget | null>(null);
  const [collapsedIds, setCollapsedIds] = useState<Record<string, boolean>>({});
  const [composerError, setComposerError] = useState<string | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [isStopping, setIsStopping] = useState(false);
  const [isRetrying, setIsRetrying] = useState(false);
  const [exportingFormat, setExportingFormat] =
    useState<DiscussionExportFormat | null>(null);
  const [exportFeedback, setExportFeedback] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);
  const [connectionState, setConnectionState] = useState<StreamConnectionState>(
    INITIAL_CONNECTION_STATE,
  );

  const [, setClockTick] = useState(0);

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const lastEventIdRef = useRef<string | number | null>(null);
  const isNearBottomRef = useRef(true);
  const streamSessionRef = useRef<DiscussionStreamSession | null>(null);

  const discussion = streamState?.discussion ?? null;
  const typingHandles = streamState?.typingHandles ?? [];

  const loadDiscussion = useCallback(async () => {
    setIsLoading(true);
    setLoadError(null);
    setStreamState(null);
    setReplyTarget(null);
    setCollapsedIds({});
    setExportFeedback(null);
    setConnectionState(INITIAL_CONNECTION_STATE);
    lastEventIdRef.current = null;
    isNearBottomRef.current = true;

    try {
      const detail = await getDiscussion(discussionId);
      setStreamState({ discussion: detail, typingHandles: [] });
      if (typeof detail.last_event_seq === "number") {
        lastEventIdRef.current = detail.last_event_seq;
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) {
        setLoadError("This private discussion is not accessible.");
      } else if (error instanceof ApiError && error.status === 404) {
        setLoadError("Discussion not found.");
      } else {
        setLoadError(
          error instanceof Error ? error.message : "Could not load discussion.",
        );
      }
    } finally {
      setIsLoading(false);
    }
  }, [discussionId]);

  useEffect(() => {
    void loadDiscussion();
  }, [loadDiscussion]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setClockTick((value) => value + 1);
    }, 30_000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    const updateNearBottom = () => {
      const doc = document.documentElement;
      const distanceFromBottom =
        doc.scrollHeight - (window.scrollY + window.innerHeight);
      isNearBottomRef.current = distanceFromBottom <= 160;
    };

    window.addEventListener("scroll", updateNearBottom, { passive: true });
    return () => window.removeEventListener("scroll", updateNearBottom);
  }, []);

  const activeDiscussionId = discussion?.id ?? null;
  const isRunning = discussion ? isDiscussionRunning(discussion.status) : false;

  useEffect(() => {
    if (!activeDiscussionId || !isRunning) {
      setConnectionState(INITIAL_CONNECTION_STATE);
      return;
    }

    const session = createDiscussionStreamSession({
      discussionId: activeDiscussionId,
      initialLastEventId: lastEventIdRef.current,
      subscribe: subscribeToDiscussionStream,
      fetchDiscussion: getDiscussion,
      onStreamState: setStreamState,
      onConnectionState: setConnectionState,
      onLastEventId: (eventId) => {
        lastEventIdRef.current = eventId;
      },
    });
    streamSessionRef.current = session;
    session.start();

    return () => {
      if (streamSessionRef.current === session) {
        streamSessionRef.current = null;
      }
      session.dispose();
    };
  }, [activeDiscussionId, isRunning]);

  const statusBanner = useMemo(
    () => (discussion ? describeDiscussionStatusBanner(discussion) : null),
    [discussion],
  );

  const commentTree = useMemo(
    () => (discussion ? buildCommentTree(discussion.messages) : []),
    [discussion],
  );
  const visibleCommentCount = useMemo(
    () => (discussion ? getVisibleComments(discussion.messages).length : 0),
    [discussion],
  );

  useEffect(() => {
    if (!isNearBottomRef.current) {
      return;
    }
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [visibleCommentCount, typingHandles.length]);

  const knownHandles = useMemo(() => extractKnownHandles(discussion), [discussion]);

  const resizeComposer = useCallback((element: HTMLTextAreaElement) => {
    element.style.height = "auto";
    const maxHeight = 160;
    element.style.height = `${Math.min(element.scrollHeight, maxHeight)}px`;
    element.style.overflowY = element.scrollHeight > maxHeight ? "auto" : "hidden";
  }, []);

  const handleDraftValueChange = useCallback(
    (nextValue: string) => {
      setDraft(nextValue);
      if (composerError && nextValue.trim()) {
        setComposerError(null);
      }
    },
    [composerError],
  );

  const mention = useMentionAutocomplete({
    value: draft,
    onChangeValue: handleDraftValueChange,
    handles: knownHandles,
    textareaRef,
    onResize: resizeComposer,
  });

  function handleToggleCollapse(messageId: string) {
    setCollapsedIds((current) => ({
      ...current,
      [messageId]: !current[messageId],
    }));
  }

  function handleReplySelect(message: DiscussionMessage) {
    setReplyTarget({
      id: message.id,
      author_handle: message.author_handle,
      snippet: buildReplySnippet(message.content),
    });
    setComposerError(null);
    window.requestAnimationFrame(() => {
      textareaRef.current?.focus({ preventScroll: true });
    });
  }

  async function handleSendComment() {
    if (!discussion || isSending) {
      return;
    }
    const trimmed = draft.trim();
    if (!trimmed) {
      setComposerError("Enter a message before sending.");
      textareaRef.current?.focus();
      return;
    }

    const targetId = replyTarget?.id ?? null;
    setComposerError(null);
    setIsSending(true);
    mention.dismiss();

    try {
      const created = await postComment(discussion.id, trimmed, targetId);
      setDraft("");
      setReplyTarget(null);
      if (!targetId) {
        isNearBottomRef.current = true;
      }
      if (textareaRef.current) {
        textareaRef.current.style.height = "auto";
        textareaRef.current.style.overflowY = "hidden";
      }
      setStreamState((current) => {
        if (!current) {
          return current;
        }
        return {
          ...current,
          discussion: {
            ...current.discussion,
            status: "running",
            error: null,
            messages: mergeDiscussionMessage(
              current.discussion.messages,
              created,
            ),
          },
        };
      });
      if (isRunning && connectionState.phase !== "connected") {
        void streamSessionRef.current?.reconnect();
      }
    } catch (error) {
      setComposerError(
        error instanceof Error ? error.message : "Could not send message.",
      );
    } finally {
      setIsSending(false);
    }
  }

  async function handleStop() {
    if (!discussion || isStopping) {
      return;
    }
    setIsStopping(true);
    try {
      const result = await stopDiscussion(discussion.id);
      const refreshed = await getDiscussion(discussion.id).catch(() => null);
      if (refreshed && typeof refreshed.last_event_seq === "number") {
        lastEventIdRef.current = refreshed.last_event_seq;
      }
      setStreamState((current) =>
        current
          ? {
              discussion: refreshed ?? {
                ...current.discussion,
                status: result.status,
              },
              typingHandles: [],
            }
          : current,
      );
    } catch (error) {
      setComposerError(
        error instanceof Error ? error.message : "Could not stop discussion.",
      );
    } finally {
      setIsStopping(false);
    }
  }

  async function handleRetry() {
    if (!discussion || isRetrying) {
      return;
    }
    setIsRetrying(true);
    setComposerError(null);
    try {
      const updated = await resumeDiscussion(discussion.id);
      if (typeof updated.last_event_seq === "number") {
        lastEventIdRef.current = updated.last_event_seq;
      }
      setStreamState({ discussion: updated, typingHandles: [] });
    } catch (error) {
      setComposerError(
        error instanceof Error ? error.message : "Could not retry discussion.",
      );
    } finally {
      setIsRetrying(false);
    }
  }

  async function handleExport(format: DiscussionExportFormat) {
    if (!discussion || exportingFormat !== null) {
      return;
    }
    setExportingFormat(format);
    setExportFeedback(null);
    try {
      const exported = await exportDiscussion(
        discussion.id,
        format,
        discussion.question,
      );
      downloadTextFile(exported.filename, exported.content, exported.mimeType);
      setExportFeedback({
        kind: "success",
        text: `Downloaded ${exported.filename}`,
      });
    } catch (error) {
      setExportFeedback({
        kind: "error",
        text:
          error instanceof Error
            ? error.message
            : "Could not export discussion.",
      });
    } finally {
      setExportingFormat(null);
    }
  }

  return (
    <div className="flex min-h-screen flex-col bg-bg-primary text-text-primary">
      <header className="sticky top-0 z-20 flex items-center justify-between border-b border-border-subtle bg-bg-primary px-5 py-3.5">
        <Link
          to="/"
          className="text-sm font-medium text-text-secondary transition-colors hover:text-text-primary"
        >
          Virtual Society
        </Link>

        <button
          type="button"
          onClick={() => setHistoryOpen(true)}
          aria-label="Open discussion history"
          className="rounded-xl p-2 text-text-secondary transition-colors hover:bg-surface hover:text-text-primary"
        >
          <IconHistory className="h-4 w-4" />
        </button>
      </header>

      <main className="mx-auto w-full max-w-[760px] flex-1 px-4 pb-36 pt-7">
        {isLoading ? (
          <p className="text-sm text-text-muted">Loading discussion...</p>
        ) : loadError || !discussion ? (
          <div className="rounded-2xl border border-border-subtle bg-surface p-6">
            <p className="text-sm text-text-secondary">
              {loadError ?? "Discussion unavailable."}
            </p>
            <Link
              to="/"
              className="mt-4 inline-block text-sm text-text-primary underline underline-offset-4 hover:text-text-secondary"
            >
              Return home
            </Link>
          </div>
        ) : (
          <>
            <section aria-label="Original post">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs text-text-secondary">
                  u/you · {formatRelativeTime(discussion.created_at)} ·{" "}
                  {formatVisibilityLabel(discussion.visibility)}
                </p>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={exportingFormat !== null}
                    onClick={() => void handleExport("md")}
                    aria-label="Export discussion as Markdown"
                    className="rounded-lg border border-border-subtle px-2.5 py-1 text-xs text-text-secondary transition-colors hover:bg-surface hover:text-text-primary disabled:opacity-50"
                  >
                    {exportingFormat === "md" ? "Exporting..." : "Export .md"}
                  </button>
                  <button
                    type="button"
                    disabled={exportingFormat !== null}
                    onClick={() => void handleExport("json")}
                    aria-label="Export discussion as JSON"
                    className="rounded-lg border border-border-subtle px-2.5 py-1 text-xs text-text-secondary transition-colors hover:bg-surface hover:text-text-primary disabled:opacity-50"
                  >
                    {exportingFormat === "json" ? "Exporting..." : "Export .json"}
                  </button>
                </div>
              </div>

              {exportFeedback ? (
                <p
                  role={exportFeedback.kind === "error" ? "alert" : "status"}
                  className="mt-1.5 text-xs text-text-muted"
                >
                  {exportFeedback.text}
                </p>
              ) : null}

              <div className="mt-2 rounded-2xl border border-border-subtle bg-surface-elevated px-4 py-3.5">
                <p className="whitespace-pre-wrap break-words text-[15px] leading-relaxed text-text-primary">
                  {discussion.question}
                </p>
              </div>
            </section>

            {discussion.notice ? (
              <p className="mt-3 text-xs text-text-muted">{discussion.notice}</p>
            ) : null}

            <section aria-label="Comments" className="mt-7 space-y-5">
              {commentTree.map((node) => (
                <CommentThreadItem
                  key={node.message.id}
                  node={node}
                  collapsedIds={collapsedIds}
                  onToggleCollapse={handleToggleCollapse}
                  onReply={handleReplySelect}
                />
              ))}

              {typingHandles.length > 0 ? (
                <div className="space-y-1 pt-1" aria-live="polite">
                  {typingHandles.map((handle) => (
                    <p key={handle} className="text-xs text-text-muted">
                      {formatAuthorHandle(handle)} is typing...
                    </p>
                  ))}
                </div>
              ) : null}

              {isRunning && connectionState.phase === "reconnecting" ? (
                <p role="status" className="pt-1 text-xs text-text-muted">
                  {connectionState.message ?? "Connection interrupted. Reconnecting..."}
                </p>
              ) : null}

              {isRunning && connectionState.phase === "disconnected" ? (
                <div
                  role="alert"
                  className="rounded-2xl border border-border-subtle bg-surface px-4 py-3.5"
                >
                  <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                    Disconnected
                  </p>
                  <p className="mt-1 text-sm text-text-primary">
                    {connectionState.message ??
                      "Lost connection to the live discussion stream."}
                  </p>
                  <p className="mt-1 text-xs text-text-muted">
                    Your loaded messages are preserved. The discussion may still be running on the server.
                  </p>
                  <button
                    type="button"
                    onClick={() => void streamSessionRef.current?.reconnect()}
                    className="mt-3 rounded-xl border border-border-subtle bg-surface-elevated px-3 py-1.5 text-xs font-medium text-text-primary transition-colors hover:bg-border-subtle"
                  >
                    Reconnect
                  </button>
                </div>
              ) : null}

              {statusBanner ? (
                statusBanner.kind === "stopped" ? (
                  <p role="status" className="pt-1 text-xs text-text-muted">
                    {statusBanner.title}
                  </p>
                ) : (
                  <div
                    role={statusBanner.kind === "failed" ? "alert" : "status"}
                    className="rounded-2xl border border-border-subtle bg-surface px-4 py-3.5"
                  >
                    <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-text-muted">
                      {statusBanner.label}
                    </p>
                    <p className="mt-1 text-sm text-text-primary">
                      {statusBanner.title}
                    </p>
                    {statusBanner.hint ? (
                      <p className="mt-1 text-xs text-text-muted">
                        {statusBanner.hint}
                      </p>
                    ) : null}
                    {statusBanner.showRetry ? (
                      <button
                        type="button"
                        onClick={() => void handleRetry()}
                        disabled={isRetrying}
                        className="mt-3 rounded-xl border border-border-subtle bg-surface-elevated px-3 py-1.5 text-xs font-medium text-text-primary transition-colors hover:bg-border-subtle disabled:opacity-50"
                      >
                        {isRetrying ? "Retrying..." : "Retry"}
                      </button>
                    ) : null}
                  </div>
                )
              ) : null}
            </section>
            <div ref={bottomRef} />
          </>
        )}
      </main>

      {discussion ? (
        <div className="fixed inset-x-0 bottom-0 z-10 bg-bg-primary pb-4 pt-2">
          <div className="relative mx-auto w-full max-w-[760px] px-4">
            <MentionSuggestionsList
              suggestions={mention.suggestions}
              activeIndex={mention.activeIndex}
              onSelect={mention.chooseMention}
              className="mb-2"
            />

            {replyTarget ? (
              <div
                role="status"
                aria-label={`Replying to ${formatAuthorHandle(replyTarget.author_handle)}`}
                className="mb-2 flex items-center justify-between gap-2 rounded-xl border border-border-subtle bg-surface px-3 py-1.5 text-xs text-text-secondary"
              >
                <div className="flex min-w-0 items-center gap-1.5">
                  <span className="shrink-0 text-text-primary">
                    Replying to {formatAuthorHandle(replyTarget.author_handle)}
                  </span>
                  {replyTarget.snippet ? (
                    <span className="hidden truncate text-text-muted sm:inline">
                      · {replyTarget.snippet}
                    </span>
                  ) : null}
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setReplyTarget(null);
                    textareaRef.current?.focus({ preventScroll: true });
                  }}
                  aria-label="Cancel reply"
                  className="inline-flex shrink-0 items-center rounded-md px-1.5 py-0.5 text-xs text-text-secondary transition-colors hover:bg-surface-elevated hover:text-text-primary"
                >
                  Cancel
                </button>
              </div>
            ) : null}

            <form
              onSubmit={(event) => {
                event.preventDefault();
                void handleSendComment();
              }}
              className="rounded-2xl border border-border-subtle bg-surface px-3.5 py-2.5 transition-colors focus-within:border-accent"
            >
              <label htmlFor="discussion-comment-input" className="sr-only">
                Reply or mention an inhabitant
              </label>
              <div className="flex items-end gap-2">
                <textarea
                  ref={textareaRef}
                  id="discussion-comment-input"
                  rows={1}
                  value={draft}
                  onChange={(event) => {
                    resizeComposer(event.currentTarget);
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
                    if (event.key === "Escape" && replyTarget) {
                      event.preventDefault();
                      setReplyTarget(null);
                      return;
                    }

                    if (
                      event.key === "Enter" &&
                      !event.shiftKey &&
                      !event.nativeEvent.isComposing
                    ) {
                      event.preventDefault();
                      void handleSendComment();
                    }
                  }}
                  placeholder={
                    replyTarget
                      ? `Reply to ${formatAuthorHandle(replyTarget.author_handle)}...`
                      : "Reply or @mention someone..."
                  }
                  disabled={isSending}
                  className="max-h-40 min-h-[24px] flex-1 resize-none overflow-hidden bg-transparent py-1 text-sm leading-relaxed text-text-primary placeholder:text-text-muted focus:outline-none disabled:opacity-60"
                />

                {isRunning ? (
                  <button
                    type="button"
                    onClick={() => void handleStop()}
                    disabled={isStopping}
                    aria-label="Stop discussion"
                    className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-xl border border-border-subtle bg-surface-elevated px-2.5 text-xs text-text-secondary transition-colors hover:text-text-primary disabled:opacity-50"
                  >
                    <IconStop className="h-3 w-3" />
                    <span>Stop</span>
                  </button>
                ) : null}

                <button
                  type="submit"
                  disabled={isSending}
                  aria-label="Send message"
                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-surface-elevated text-text-primary transition-colors hover:bg-border-subtle disabled:opacity-50"
                >
                  <IconSend className="h-4 w-4" />
                </button>
              </div>
            </form>

            {composerError ? (
              <p className="mt-1.5 px-1 text-xs text-text-secondary">
                {composerError}
              </p>
            ) : null}
          </div>
        </div>
      ) : null}

      <HistoryDrawer
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        activeDiscussionId={discussionId}
        onSelectDiscussion={(id) => {
          void navigate({
            to: "/d/$discussionId",
            params: { discussionId: id },
          });
        }}
        onActiveDiscussionDeleted={() => {
          streamSessionRef.current?.dispose();
          streamSessionRef.current = null;
          setStreamState(null);
          setLoadError(null);
          lastEventIdRef.current = null;
          void navigate({ to: "/", replace: true });
        }}
        onIdentityRestored={() => {
          streamSessionRef.current?.dispose();
          streamSessionRef.current = null;
          void loadDiscussion();
        }}
      />
    </div>
  );
}
