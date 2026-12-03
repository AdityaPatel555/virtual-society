import type { DiscussionVisibility, ProvidersStatus } from "./types.ts";

export type ProviderReadinessKind =
  | "checking"
  | "ready"
  | "cloud_fallback"
  | "model_missing"
  | "ollama_unavailable"
  | "check_failed";

export interface ProviderReadinessView {
  kind: ProviderReadinessKind;
  subtleText: string | null;
  title: string | null;
  detail: string | null;
  command: string | null;
  showCheckAgain: boolean;
}

export interface DeriveReadinessInput {
  visibility: DiscussionVisibility;
  status: ProvidersStatus | undefined;
  isLoading: boolean;
  isError: boolean;
}

export function deriveProviderReadiness(
  input: DeriveReadinessInput,
): ProviderReadinessView {
  if (input.isError && !input.status) {
    return {
      kind: "check_failed",
      subtleText: null,
      title: "Could not verify model readiness.",
      detail:
        "The provider status check failed. Local Ollama or configured free providers may still work when you submit.",
      command: null,
      showCheckAgain: true,
    };
  }

  if (input.isLoading || !input.status) {
    return {
      kind: "checking",
      subtleText: null,
      title: null,
      detail: null,
      command: null,
      showCheckAgain: false,
    };
  }

  const { status, visibility } = input;
  const ollamaReachable = status.ollama_reachable ?? status.local_available;
  const configuredModel = status.configured_local_model?.trim() || "qwen3.5:9b";
  const localModelReady =
    status.configured_local_model_available ?? status.local_available;
  const cloudPrivateAllowed = status.cloud_private_allowed === true;
  const eligibleCloudProviders =
    visibility === "public" || cloudPrivateAllowed
      ? status.free_cloud_providers
      : [];
  const hasCloudFallback = eligibleCloudProviders.length > 0;

  if (localModelReady) {
    return {
      kind: "ready",
      subtleText: `Ready · local ${configuredModel}`,
      title: null,
      detail: null,
      command: null,
      showCheckAgain: false,
    };
  }

  if (hasCloudFallback) {
    const providerList = eligibleCloudProviders.join(", ");
    const title = ollamaReachable
      ? `Local model ${configuredModel} is not installed; a free cloud fallback is configured.`
      : "Ollama is not running; a free cloud fallback is configured.";
    const localSetup = ollamaReachable
      ? `Run \`ollama pull ${configuredModel}\` to install the local model.`
      : "Start Ollama to run locally without relying on external quotas.";
    return {
      kind: "cloud_fallback",
      subtleText: null,
      title,
      detail: `Configured free cloud fallback (${visibility}): ${providerList}. Availability and free-tier quota are not live-verified here. ${localSetup}`,
      command: ollamaReachable ? `ollama pull ${configuredModel}` : "ollama serve",
      showCheckAgain: true,
    };
  }

  const privateBlockedNotice =
    visibility === "private" &&
    status.free_cloud_providers.length > 0 &&
    !cloudPrivateAllowed;

  if (ollamaReachable) {
    return {
      kind: "model_missing",
      subtleText: null,
      title: `Ollama is running, but ${configuredModel} is not installed.`,
      detail: privateBlockedNotice
        ? "Pull the configured local model to run private discussions. Free cloud fallbacks are intentionally unavailable for private discussions under your current privacy settings."
        : "Pull the configured local model so discussions have a local inference provider.",
      command: `ollama pull ${configuredModel}`,
      showCheckAgain: true,
    };
  }

  return {
    kind: "ollama_unavailable",
    subtleText: null,
    title: "Ollama is not running or cannot be reached.",
    detail: privateBlockedNotice
      ? "Start local Ollama to run private discussions. Configured free cloud providers are intentionally disabled for private discussions under your current privacy settings."
      : "Start local Ollama (default http://127.0.0.1:11434) before starting a discussion.",
    command: "ollama serve",
    showCheckAgain: true,
  };
}
