import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { deleteDiscussion, listDiscussions } from "../lib/api";
import { downloadTextFile } from "../lib/download";
import { formatShortDate, formatVisibilityLabel } from "../lib/format";
import { removeDiscussionFromList } from "../lib/history";
import type { DiscussionListResponse } from "../lib/types";
import {
  buildViewerBackupFilename,
  restoreViewerIdentityFromBackup,
  serializeViewerIdentityBackup,
} from "../lib/viewer";
import { IconClose, IconTrash } from "./Icons";

interface HistoryDrawerProps {
  open: boolean;
  onClose: () => void;
  onSelectDiscussion: (discussionId: string) => void;
  activeDiscussionId?: string;
  onActiveDiscussionDeleted?: (discussionId: string) => void;
  onIdentityRestored?: () => void;
}

export function HistoryDrawer({
  open,
  onClose,
  onSelectDiscussion,
  activeDiscussionId,
  onActiveDiscussionDeleted,
  onIdentityRestored,
}: HistoryDrawerProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [identityOpen, setIdentityOpen] = useState(false);
  const [pendingRestore, setPendingRestore] = useState<{
    filename: string;
    rawJson: string;
  } | null>(null);
  const [identityStatus, setIdentityStatus] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);
  const deletingRef = useRef(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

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
      setConfirmDeleteId(null);
      setDeleteError(null);
      setPendingRestore(null);
      setIdentityStatus(null);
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
        if (pendingRestore !== null) {
          setPendingRestore(null);
          setIdentityStatus(null);
          return;
        }
        if (confirmDeleteId !== null) {
          if (!deletingRef.current) {
            setConfirmDeleteId(null);
            setDeleteError(null);
          }
          return;
        }
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose, confirmDeleteId, pendingRestore]);

  if (!open) {
    return null;
  }

  const items = data?.items ?? [];

  function handleExportIdentity() {
    setPendingRestore(null);
    const serialized = serializeViewerIdentityBackup();
    downloadTextFile(
      buildViewerBackupFilename(),
      serialized,
      "application/json;charset=utf-8",
    );
    setIdentityStatus({
      kind: "success",
      text: "Backup downloaded. Store this file securely — anyone with it can access private discussions created with this identity.",
    });
  }

  function applyRestoredIdentity(rawJson: string, confirmed: boolean, filename?: string) {
    const result = restoreViewerIdentityFromBackup(rawJson, { confirmed });
    if (result.status === "invalid") {
      setPendingRestore(null);
      setIdentityStatus({ kind: "error", text: result.error });
      return;
    }
    if (result.status === "confirmation_required") {
      setIdentityStatus(null);
      setPendingRestore({ filename: filename ?? "backup file", rawJson });
      return;
    }
    setPendingRestore(null);
    void queryClient.invalidateQueries({ queryKey: ["discussions"] });
    void refetch();
    onIdentityRestored?.();
    setIdentityStatus({
      kind: "success",
      text: result.sameIdentity
        ? "Backup verified: it matches your current local identity."
        : "Local identity restored. Subsequent requests and history now use this identity.",
    });
  }

  async function handleIdentityFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) {
      return;
    }
    try {
      const rawJson = await file.text();
      applyRestoredIdentity(rawJson, false, file.name);
    } catch {
      setPendingRestore(null);
      setIdentityStatus({
        kind: "error",
        text: "Could not read the selected backup file.",
      });
    }
  }

  async function handleConfirmDelete(discussionId: string) {
    if (deletingRef.current) {
      return;
    }
    deletingRef.current = true;
    setDeletingId(discussionId);
    setDeleteError(null);

    try {
      await deleteDiscussion(discussionId);
      queryClient.setQueryData<DiscussionListResponse>(
        ["discussions", "history"],
        (current) => removeDiscussionFromList(current, discussionId),
      );
      queryClient.setQueryData<DiscussionListResponse>(
        ["discussions", "recent-public"],
        (current) => removeDiscussionFromList(current, discussionId),
      );
      void queryClient.invalidateQueries({ queryKey: ["discussions"] });
      setConfirmDeleteId(null);

      if (discussionId === activeDiscussionId) {
        onClose();
        if (onActiveDiscussionDeleted) {
          onActiveDiscussionDeleted(discussionId);
        } else {
          void navigate({ to: "/", replace: true });
        }
      }
    } catch (err) {
      setDeleteError(
        err instanceof Error ? err.message : "Could not delete discussion.",
      );
    } finally {
      deletingRef.current = false;
      setDeletingId(null);
    }
  }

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
          {deleteError ? (
            <div
              role="alert"
              className="mb-2 rounded-xl border border-border-subtle bg-surface-elevated px-3 py-2 text-xs text-text-secondary"
            >
              {deleteError}
            </div>
          ) : null}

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
                const isConfirming = confirmDeleteId === item.id;
                const isDeletingThis = deletingId === item.id;
                const anyDeleting = deletingId !== null;
                return (
                  <li
                    key={item.id}
                    className={`rounded-xl transition-colors ${
                      isActive
                        ? "bg-surface-elevated text-text-primary"
                        : "hover:bg-surface-elevated/70 text-text-primary"
                    }`}
                  >
                    <div className="flex items-start gap-1">
                      <button
                        type="button"
                        onClick={() => {
                          onSelectDiscussion(item.id);
                          onClose();
                        }}
                        className="min-w-0 flex-1 px-3 py-2.5 text-left"
                      >
                        <p className="line-clamp-2 text-sm leading-snug text-text-primary">
                          {item.question}
                        </p>
                        <p className="mt-1 text-xs text-text-muted">
                          {formatShortDate(item.created_at)} ·{" "}
                          {formatVisibilityLabel(item.visibility)}
                        </p>
                      </button>

                      <button
                        type="button"
                        disabled={anyDeleting}
                        aria-label={`Delete discussion ${item.question}`}
                        onClick={() => {
                          setDeleteError(null);
                          setConfirmDeleteId((current) =>
                            current === item.id ? null : item.id,
                          );
                        }}
                        className="mt-2 mr-2 rounded-lg p-1.5 text-text-muted transition-colors hover:bg-bg-primary/60 hover:text-text-primary disabled:opacity-40"
                      >
                        <IconTrash className="h-3.5 w-3.5" />
                      </button>
                    </div>

                    {isConfirming ? (
                      <div className="border-t border-border-subtle/70 px-3 py-2.5">
                        <p className="text-xs leading-relaxed text-text-secondary">
                          Permanently delete this discussion and its messages? This cannot be undone.
                        </p>
                        <div className="mt-2 flex items-center justify-end gap-2">
                          <button
                            type="button"
                            disabled={isDeletingThis}
                            onClick={() => {
                              setConfirmDeleteId(null);
                              setDeleteError(null);
                            }}
                            className="rounded-lg border border-border-subtle px-2.5 py-1 text-xs text-text-secondary transition-colors hover:text-text-primary disabled:opacity-40"
                          >
                            Cancel
                          </button>
                          <button
                            type="button"
                            disabled={anyDeleting}
                            onClick={() => void handleConfirmDelete(item.id)}
                            className="rounded-lg bg-text-primary px-2.5 py-1 text-xs font-medium text-bg-primary transition-opacity hover:opacity-90 disabled:opacity-50"
                          >
                            {isDeletingThis ? "Deleting..." : "Delete permanently"}
                          </button>
                        </div>
                      </div>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="border-t border-border-subtle px-4 py-3">
          <button
            type="button"
            aria-expanded={identityOpen}
            aria-controls="local-identity-panel"
            onClick={() => setIdentityOpen((value) => !value)}
            className="flex w-full items-center justify-between text-left text-xs font-medium text-text-secondary transition-colors hover:text-text-primary"
          >
            <span>Local identity & key backup</span>
            <span className="text-text-muted">{identityOpen ? "Hide" : "Manage"}</span>
          </button>

          {identityOpen ? (
            <div id="local-identity-panel" className="mt-2.5 space-y-2.5">
              <p className="text-xs leading-relaxed text-text-muted">
                Discussions you create are tied to this browser&apos;s local identity key.
                Restoring the matching backup key regains access to its private discussions —
                another key cannot unlock a different identity&apos;s private data.
              </p>
              <p className="text-xs leading-relaxed text-text-secondary">
                Store backup files securely: anyone with the file can access private discussions
                associated with that identity.
              </p>

              <input
                ref={fileInputRef}
                type="file"
                accept=".json,application/json"
                aria-label="Restore local identity backup JSON file"
                onChange={(event) => void handleIdentityFileChange(event)}
                className="sr-only"
              />

              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={handleExportIdentity}
                  className="rounded-lg border border-border-subtle bg-bg-primary/60 px-2.5 py-1.5 text-xs font-medium text-text-primary transition-colors hover:bg-surface-elevated"
                >
                  Export backup
                </button>
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  className="rounded-lg border border-border-subtle px-2.5 py-1.5 text-xs text-text-secondary transition-colors hover:bg-surface-elevated hover:text-text-primary"
                >
                  Restore backup
                </button>
              </div>

              {pendingRestore ? (
                <div className="rounded-xl border border-border-subtle bg-bg-primary/60 p-2.5">
                  <p className="text-xs leading-relaxed text-text-secondary">
                    Replace your current local identity with the key from &ldquo;
                    {pendingRestore.filename}&rdquo;? Private discussions tied only to the current
                    identity will become inaccessible unless backed up.
                  </p>
                  <div className="mt-2 flex items-center justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setPendingRestore(null);
                        setIdentityStatus(null);
                      }}
                      className="rounded-lg border border-border-subtle px-2.5 py-1 text-xs text-text-secondary transition-colors hover:text-text-primary"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      onClick={() => applyRestoredIdentity(pendingRestore.rawJson, true)}
                      className="rounded-lg bg-text-primary px-2.5 py-1 text-xs font-medium text-bg-primary transition-opacity hover:opacity-90"
                    >
                      Replace identity
                    </button>
                  </div>
                </div>
              ) : null}

              {identityStatus ? (
                <p
                  role={identityStatus.kind === "error" ? "alert" : "status"}
                  className={`text-xs leading-relaxed ${
                    identityStatus.kind === "error"
                      ? "text-text-primary"
                      : "text-text-secondary"
                  }`}
                >
                  {identityStatus.text}
                </p>
              ) : null}
            </div>
          ) : null}
        </div>
      </aside>
    </div>
  );
}
