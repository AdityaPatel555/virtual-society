import type {
  DatabaseHealthStatus,
  RuntimeDiagnosticsInference,
  RuntimeDiagnosticsPrivacy,
} from "./types.ts";

export interface DiagnosticSummaryLine {
  label: string;
  detail: string;
  tone: "ready" | "warning" | "muted";
  command?: string;
}

export function describeDatabaseHealth(status: DatabaseHealthStatus): DiagnosticSummaryLine {
  if (status === "available") {
    return {
      label: "Available (writable)",
      detail: "SQLite storage is reachable and accepting writes.",
      tone: "ready",
    };
  }
  if (status === "read_only") {
    return {
      label: "Read-only",
      detail: "Existing discussions remain readable, but new writes cannot be saved.",
      tone: "warning",
    };
  }
  return {
    label: "Unavailable",
    detail: "SQLite database could not be accessed. Verify VIRTUAL_SOCIETY_DB_PATH permissions.",
    tone: "warning",
  };
}

export function describeLocalInference(
  inference: RuntimeDiagnosticsInference,
): DiagnosticSummaryLine {
  const model = inference.configured_local_model?.trim() || "qwen3.5:9b";
  if (inference.local_status === "ready") {
    return {
      label: `Ready (${model})`,
      detail: "Ollama is running and the configured local model is installed.",
      tone: "ready",
    };
  }
  if (inference.local_status === "model_missing") {
    return {
      label: `Model missing (${model})`,
      detail:
        inference.troubleshooting_hint ||
        `Ollama is reachable, but configured model '${model}' is not installed.`,
      tone: "warning",
      command: `ollama pull ${model}`,
    };
  }
  return {
    label: "Unreachable",
    detail:
      inference.troubleshooting_hint ||
      `Ollama is not responding on localhost. Start Ollama and ensure '${model}' is installed.`,
    tone: "warning",
    command: `ollama serve`,
  };
}

export function describeCloudProviders(inference: RuntimeDiagnosticsInference): {
  label: string;
  note: string;
} {
  if (inference.configured_free_cloud_providers.length === 0) {
    return {
      label: "None configured",
      note: "No free-tier cloud API keys detected in environment.",
    };
  }
  const names = inference.configured_free_cloud_providers.join(", ");
  return {
    label: names,
    note: inference.cloud_keys_live_verified
      ? "Verified active."
      : "Detected from configured API keys only (not live-probed).",
  };
}

export function formatLatencyMetric(latencyMs: number | null | undefined): string {
  if (latencyMs === null || latencyMs === undefined || Number.isNaN(latencyMs)) {
    return "—";
  }
  if (latencyMs >= 1000) {
    return `${(latencyMs / 1000).toFixed(2)} s`;
  }
  return `${Math.round(latencyMs)} ms`;
}

export function formatTokenTotal(tokens: number | null | undefined): string {
  if (tokens === null || tokens === undefined || Number.isNaN(tokens)) {
    return "0";
  }
  return Math.max(0, Math.trunc(tokens)).toLocaleString("en-US");
}

export function describePrivacyMode(privacy: RuntimeDiagnosticsPrivacy): {
  badge: string;
  detail: string;
} {
  if (privacy.private_local_only_enforced) {
    return {
      badge: "Local-only enforced",
      detail: privacy.policy_summary,
    };
  }
  return {
    badge: "Cloud opt-in active",
    detail: privacy.policy_summary,
  };
}
