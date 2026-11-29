import { useNavigate } from "@tanstack/react-router";
import { useRef, useState } from "react";
import { HistoryDrawer } from "../components/HistoryDrawer";
import { IconHistory, IconSend } from "../components/Icons";
import { createDiscussion } from "../lib/api";
import {
  PRIVATE_VISIBILITY_NOTICE,
  PUBLIC_VISIBILITY_NOTICE,
} from "../lib/constants";
import type { DiscussionVisibility } from "../lib/types";

export function HomePage() {
  const navigate = useNavigate();
  const [question, setQuestion] = useState("");
  const [visibility, setVisibility] = useState<DiscussionVisibility>("public");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  function resizeTextarea(element: HTMLTextAreaElement) {
    element.style.height = "auto";
    const maxHeight = 240;
    element.style.height = `${Math.min(element.scrollHeight, maxHeight)}px`;
    element.style.overflowY = element.scrollHeight > maxHeight ? "auto" : "hidden";
  }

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

    setValidationError(null);
    setSubmitError(null);
    setIsSubmitting(true);

    try {
      const created = await createDiscussion({
        question: trimmed,
        visibility,
      });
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
      <header className="flex items-center justify-end px-5 py-4">
        <button
          type="button"
          onClick={() => setHistoryOpen(true)}
          aria-label="Open discussion history"
          className="rounded-xl p-2 text-text-secondary transition-colors hover:bg-surface hover:text-text-primary"
        >
          <IconHistory className="h-4 w-4" />
        </button>
      </header>

      <main className="flex flex-1 items-center justify-center px-4 pb-20">
        <div className="w-full max-w-[680px]">
          <h1 className="text-center text-2xl font-medium tracking-tight text-text-primary">
            Virtual Society
          </h1>

          <form
            onSubmit={(event) => {
              event.preventDefault();
              void handleSubmit();
            }}
            className="mt-7"
          >
            <div className="rounded-2xl border border-border-subtle bg-surface p-3.5 transition-colors focus-within:border-accent">
              <label htmlFor="home-question-input" className="sr-only">
                Ask the society a question
              </label>
              <textarea
                ref={textareaRef}
                id="home-question-input"
                rows={3}
                value={question}
                onChange={(event) => {
                  setQuestion(event.target.value);
                  resizeTextarea(event.currentTarget);
                  if (validationError && event.target.value.trim()) {
                    setValidationError(null);
                  }
                }}
                onKeyDown={(event) => {
                  if (
                    event.key === "Enter" &&
                    !event.shiftKey &&
                    !event.nativeEvent.isComposing
                  ) {
                    event.preventDefault();
                    void handleSubmit();
                  }
                }}
                placeholder="Ask the society a question..."
                disabled={isSubmitting}
                className="min-h-[84px] w-full resize-none overflow-hidden bg-transparent text-[15px] leading-relaxed text-text-primary placeholder:text-text-muted focus:outline-none disabled:opacity-60"
              />
              <div className="mt-2 flex items-center justify-end">
                <button
                  type="submit"
                  disabled={isSubmitting}
                  aria-label="Start discussion"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-surface-elevated text-text-primary transition-colors hover:bg-border-subtle disabled:opacity-50"
                >
                  <IconSend className="h-4 w-4" />
                </button>
              </div>
            </div>

            {validationError ? (
              <p className="mt-2 text-center text-xs text-text-secondary">
                {validationError}
              </p>
            ) : null}

            {submitError ? (
              <p className="mt-2 text-center text-xs text-text-secondary">
                {submitError}
              </p>
            ) : null}
          </form>

          <div className="mt-5 flex flex-col items-center gap-3">
            <div
              role="radiogroup"
              aria-label="Discussion visibility"
              className="inline-flex rounded-xl border border-border-subtle bg-surface p-1"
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
                    className={`rounded-lg px-3.5 py-1.5 text-xs font-medium transition-colors ${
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

            <p className="text-center text-xs text-text-muted">
              {visibility === "public"
                ? PUBLIC_VISIBILITY_NOTICE
                : PRIVATE_VISIBILITY_NOTICE}
            </p>
          </div>
        </div>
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
    </div>
  );
}
