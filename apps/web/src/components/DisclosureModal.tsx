import { useEffect, useRef, useState } from "react";
import { DISCLOSURE_STORAGE_KEY, DISCLOSURE_TEXT } from "../lib/constants";

export function hasAcceptedDisclosure(): boolean {
  try {
    return (
      typeof window !== "undefined" &&
      window.localStorage.getItem(DISCLOSURE_STORAGE_KEY) === "1"
    );
  } catch {
    return false;
  }
}

export function acceptDisclosure(): void {
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(DISCLOSURE_STORAGE_KEY, "1");
    }
  } catch {
    // Ignore storage write failures in restricted browser modes.
  }
}

export function DisclosureModal() {
  const [open, setOpen] = useState<boolean>(() => !hasAcceptedDisclosure());
  const buttonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (open) {
      buttonRef.current?.focus();
    }
  }, [open]);

  if (!open) {
    return null;
  }

  function handleDismiss() {
    acceptDisclosure();
    setOpen(false);
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="vs-disclosure-title"
      aria-describedby="vs-disclosure-body"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
    >
      <div className="w-full max-w-md rounded-2xl border border-border-subtle bg-surface p-6">
        <h2
          id="vs-disclosure-title"
          className="text-base font-medium text-text-primary"
        >
          Virtual Society
        </h2>
        <p
          id="vs-disclosure-body"
          className="mt-3 text-sm leading-relaxed text-text-secondary"
        >
          {DISCLOSURE_TEXT}
        </p>
        <div className="mt-6 flex justify-end">
          <button
            ref={buttonRef}
            type="button"
            onClick={handleDismiss}
            className="rounded-xl border border-border-subtle bg-surface-elevated px-4 py-2 text-sm font-medium text-text-primary transition-colors hover:bg-border-subtle"
          >
            Continue
          </button>
        </div>
      </div>
    </div>
  );
}
