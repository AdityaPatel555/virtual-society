import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { getDiagnostics } from "../lib/api";
import {
  describeCloudProviders,
  describeDatabaseHealth,
  describeLocalInference,
  describePrivacyMode,
  formatLatencyMetric,
  formatTokenTotal,
} from "../lib/diagnostics";
import { formatShortDate } from "../lib/format";
import { IconClose } from "./Icons";

interface DiagnosticsDrawerProps {
  open: boolean;
  onClose: () => void;
}

export function DiagnosticsDrawer({ open, onClose }: DiagnosticsDrawerProps) {
  const closeButtonRef = useRef<HTMLButtonElement>(null);

  const { data, isLoading, isFetching, error, refetch } = useQuery({
    queryKey: ["runtime", "diagnostics"],
    queryFn: getDiagnostics,
    enabled: open,
    staleTime: 10_000,
    refetchOnWindowFocus: false,
  });

  useEffect(() => {
    if (!open) {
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
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  const dbSummary = data ? describeDatabaseHealth(data.application.database_status) : null;
  const localSummary = data ? describeLocalInference(data.inference) : null;
  const cloudSummary = data ? describeCloudProviders(data.inference) : null;
  const privacySummary = data ? describePrivacyMode(data.privacy) : null;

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
        aria-label="Runtime diagnostics"
        className="relative z-10 flex h-full w-full max-w-md flex-col border-l border-border-subtle bg-surface"
      >
        <div className="flex items-center justify-between border-b border-border-subtle px-5 py-4">
          <div className="min-w-0">
            <h2 className="text-sm font-medium text-text-primary">
              Runtime diagnostics
            </h2>
            <p className="mt-0.5 text-xs text-text-muted">
              Local service, inference, and aggregate usage
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void refetch()}
              disabled={isFetching}
              className="rounded-lg border border-border-subtle bg-surface-elevated px-2.5 py-1 text-xs font-medium text-text-secondary transition-colors hover:text-text-primary disabled:opacity-50"
            >
              {isFetching ? "Refreshing..." : "Refresh"}
            </button>
            <button
              ref={closeButtonRef}
              type="button"
              onClick={onClose}
              aria-label="Close diagnostics"
              className="rounded-lg p-1.5 text-text-secondary transition-colors hover:bg-surface-elevated hover:text-text-primary"
            >
              <IconClose className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-4">
          {isLoading ? (
            <div aria-label="Loading runtime diagnostics" className="space-y-3">
              {[0, 1, 2, 3].map((idx) => (
                <div
                  key={idx}
                  className="rounded-xl border border-border-subtle bg-bg-primary/50 px-4 py-3.5"
                >
                  <div className="h-3.5 w-32 rounded bg-surface-elevated" />
                  <div className="mt-2 h-3 w-48 rounded bg-surface-elevated/70" />
                </div>
              ))}
            </div>
          ) : error || !data ? (
            <div className="rounded-xl border border-border-subtle bg-bg-primary/40 p-4 text-center">
              <p className="text-xs text-text-secondary">
                Could not load runtime diagnostics right now.
              </p>
              <button
                type="button"
                onClick={() => void refetch()}
                className="mt-3 rounded-xl border border-border-subtle bg-surface-elevated px-3 py-1.5 text-xs font-medium text-text-primary transition-colors hover:bg-border-subtle"
              >
                Try again
              </button>
            </div>
          ) : (
            <div className="space-y-4">
              <section
                aria-label="Application status"
                className="rounded-xl border border-border-subtle bg-bg-primary/50 p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-[11px] font-medium uppercase tracking-[0.14em] text-text-muted">
                    Application
                  </h3>
                  <span className="text-[11px] font-medium text-text-secondary">
                    {data.application.runtime_status === "ready" ? "Ready" : "Degraded"}
                  </span>
                </div>
                <dl className="mt-3 space-y-2 text-xs">
                  <div className="flex items-center justify-between gap-3">
                    <dt className="text-text-muted">Backend version</dt>
                    <dd className="font-mono text-[11px] text-text-primary">
                      v{data.application.version}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <dt className="text-text-muted">SQLite database</dt>
                    <dd className="text-text-primary">{dbSummary?.label}</dd>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <dt className="text-text-muted">Bundled web UI</dt>
                    <dd className="text-text-primary">
                      {data.application.spa_dist_available
                        ? "Served cleanly"
                        : data.application.spa_serving_enabled
                          ? "Dist missing"
                          : "Disabled"}
                    </dd>
                  </div>
                </dl>
                {dbSummary && dbSummary.tone === "warning" ? (
                  <p className="mt-2.5 text-xs leading-relaxed text-text-secondary">
                    {dbSummary.detail}
                  </p>
                ) : null}
              </section>

              <section
                aria-label="Inference readiness"
                className="rounded-xl border border-border-subtle bg-bg-primary/50 p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-[11px] font-medium uppercase tracking-[0.14em] text-text-muted">
                    Inference
                  </h3>
                  <span className="text-[11px] text-text-secondary">
                    Zero-cost enforced
                  </span>
                </div>
                <dl className="mt-3 space-y-2 text-xs">
                  <div className="flex items-center justify-between gap-3">
                    <dt className="text-text-muted">Local Ollama</dt>
                    <dd className="text-text-primary">{localSummary?.label}</dd>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <dt className="text-text-muted">Active default</dt>
                    <dd className="font-mono text-[11px] text-text-primary">
                      {data.inference.active_default_provider && data.inference.active_default_model
                        ? `${data.inference.active_default_provider} · ${data.inference.active_default_model}`
                        : "None ready"}
                    </dd>
                  </div>
                  <div className="flex items-start justify-between gap-3">
                    <dt className="shrink-0 text-text-muted">Installed local models</dt>
                    <dd className="text-right font-mono text-[11px] text-text-secondary">
                      {data.inference.installed_local_models.length > 0
                        ? data.inference.installed_local_models.join(", ")
                        : "None reported"}
                    </dd>
                  </div>
                  <div className="flex items-start justify-between gap-3">
                    <dt className="shrink-0 text-text-muted">Free cloud keys</dt>
                    <dd className="text-right text-text-primary">
                      {cloudSummary?.label}
                    </dd>
                  </div>
                </dl>
                {cloudSummary ? (
                  <p className="mt-2 text-[11px] leading-relaxed text-text-muted">
                    {cloudSummary.note}
                  </p>
                ) : null}
                {localSummary && localSummary.tone === "warning" ? (
                  <div className="mt-3 rounded-lg border border-border-subtle bg-surface px-3 py-2.5">
                    <p className="text-xs leading-relaxed text-text-secondary">
                      {localSummary.detail}
                    </p>
                    {localSummary.command ? (
                      <code className="mt-2 inline-block rounded border border-border-subtle bg-bg-primary px-2 py-0.5 font-mono text-[11px] text-text-primary">
                        {localSummary.command}
                      </code>
                    ) : null}
                  </div>
                ) : null}
              </section>

              <section
                aria-label="Recent model usage"
                className="rounded-xl border border-border-subtle bg-bg-primary/50 p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-[11px] font-medium uppercase tracking-[0.14em] text-text-muted">
                    Recent usage
                  </h3>
                  <span className="text-[11px] text-text-muted">
                    Last {data.recent_usage.recent_window_limit} calls
                  </span>
                </div>
                {data.recent_usage.status === "unavailable" ? (
                  <p className="mt-2.5 text-xs text-text-secondary">
                    Usage metrics are unavailable while SQLite cannot be read.
                  </p>
                ) : data.recent_usage.total_calls === 0 ? (
                  <p className="mt-2.5 text-xs text-text-muted">
                    No inference calls recorded yet.
                  </p>
                ) : (
                  <>
                    <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
                      <div>
                        <dt className="text-text-muted">Calls (ok / failed)</dt>
                        <dd className="mt-0.5 font-mono text-[11px] text-text-primary">
                          {data.recent_usage.total_calls} ({data.recent_usage.ok_calls} /{" "}
                          {data.recent_usage.error_calls})
                        </dd>
                      </div>
                      <div>
                        <dt className="text-text-muted">Mean / median latency</dt>
                        <dd className="mt-0.5 font-mono text-[11px] text-text-primary">
                          {formatLatencyMetric(data.recent_usage.avg_latency_ms)} /{" "}
                          {formatLatencyMetric(data.recent_usage.median_latency_ms)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-text-muted">Max latency</dt>
                        <dd className="mt-0.5 font-mono text-[11px] text-text-primary">
                          {formatLatencyMetric(data.recent_usage.max_latency_ms)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-text-muted">Tokens (in / out)</dt>
                        <dd className="mt-0.5 font-mono text-[11px] text-text-primary">
                          {formatTokenTotal(data.recent_usage.total_input_tokens)} /{" "}
                          {formatTokenTotal(data.recent_usage.total_output_tokens)}
                        </dd>
                      </div>
                    </dl>
                    {data.recent_usage.by_provider.length > 0 ? (
                      <ul className="mt-3 divide-y divide-border-subtle/70 border-t border-border-subtle/70 pt-2">
                        {data.recent_usage.by_provider.map((row) => (
                          <li
                            key={row.provider}
                            className="flex items-center justify-between gap-3 py-1.5 text-xs"
                          >
                            <span className="font-medium text-text-primary">
                              {row.provider}
                            </span>
                            <span className="font-mono text-[11px] text-text-secondary">
                              {row.calls} calls · {formatLatencyMetric(row.avg_latency_ms)}
                            </span>
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </>
                )}
              </section>

              <section
                aria-label="Privacy and redaction policy"
                className="rounded-xl border border-border-subtle bg-bg-primary/50 p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-[11px] font-medium uppercase tracking-[0.14em] text-text-muted">
                    Privacy
                  </h3>
                  <span className="text-[11px] text-text-secondary">
                    {privacySummary?.badge}
                  </span>
                </div>
                <p className="mt-2.5 text-xs leading-relaxed text-text-secondary">
                  {privacySummary?.detail}
                </p>
                <p className="mt-2 text-[11px] leading-relaxed text-text-muted">
                  API keys, viewer IDs, prompts, and discussion contents are excluded from
                  diagnostics and structured logs.
                </p>
              </section>

              <p className="text-right text-[11px] text-text-muted">
                Checked {formatShortDate(data.generated_at)}
              </p>
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
