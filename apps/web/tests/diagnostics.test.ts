import assert from "node:assert/strict";
import test from "node:test";
import {
  describeCloudProviders,
  describeDatabaseHealth,
  describeLocalInference,
  describePrivacyMode,
  formatLatencyMetric,
  formatTokenTotal,
} from "../src/lib/diagnostics.ts";
import type { RuntimeDiagnosticsInference } from "../src/lib/types.ts";

function makeInference(
  overrides: Partial<RuntimeDiagnosticsInference> = {},
): RuntimeDiagnosticsInference {
  return {
    local_status: "ready",
    ollama_reachable: true,
    configured_local_model: "qwen3.5:9b",
    configured_local_model_available: true,
    installed_local_models: ["qwen3.5:9b"],
    active_default_provider: "ollama",
    active_default_model: "qwen3.5:9b",
    configured_free_cloud_providers: [],
    cloud_keys_live_verified: false,
    zero_cost_enforced: true,
    troubleshooting_hint: null,
    ...overrides,
  };
}

test("describeDatabaseHealth classifies available, read_only, and unavailable states", () => {
  assert.equal(describeDatabaseHealth("available").label, "Available (writable)");
  assert.equal(describeDatabaseHealth("available").tone, "ready");

  const readOnly = describeDatabaseHealth("read_only");
  assert.equal(readOnly.label, "Read-only");
  assert.equal(readOnly.tone, "warning");

  const unavailable = describeDatabaseHealth("unavailable");
  assert.equal(unavailable.label, "Unavailable");
  assert.equal(unavailable.tone, "warning");
});

test("describeLocalInference distinguishes ready, model_missing, and unreachable states", () => {
  const ready = describeLocalInference(makeInference());
  assert.equal(ready.tone, "ready");
  assert.equal(ready.command, undefined);

  const missing = describeLocalInference(
    makeInference({
      local_status: "model_missing",
      configured_local_model_available: false,
      installed_local_models: ["gemma3:4b"],
    }),
  );
  assert.equal(missing.tone, "warning");
  assert.equal(missing.command, "ollama pull qwen3.5:9b");

  const unreachable = describeLocalInference(
    makeInference({
      local_status: "unreachable",
      ollama_reachable: false,
      configured_local_model_available: false,
      installed_local_models: [],
    }),
  );
  assert.equal(unreachable.tone, "warning");
  assert.equal(unreachable.command, "ollama serve");
});

test("describeCloudProviders clarifies key detection vs live verification", () => {
  const none = describeCloudProviders(makeInference());
  assert.equal(none.label, "None configured");

  const configured = describeCloudProviders(
    makeInference({
      configured_free_cloud_providers: ["openrouter", "groq"],
      cloud_keys_live_verified: false,
    }),
  );
  assert.equal(configured.label, "openrouter, groq");
  assert.match(configured.note, /not live-probed/i);
});

test("formatLatencyMetric, formatTokenTotal, and describePrivacyMode format edge cases cleanly", () => {
  assert.equal(formatLatencyMetric(null), "—");
  assert.equal(formatLatencyMetric(undefined), "—");
  assert.equal(formatLatencyMetric(420.4), "420 ms");
  assert.equal(formatLatencyMetric(2450), "2.45 s");
  assert.equal(formatTokenTotal(null), "0");
  assert.equal(formatTokenTotal(12345), "12,345");

  const localOnly = describePrivacyMode({
    allow_cloud_private: false,
    private_local_only_enforced: true,
    policy_summary: "Private discussions stay local-only.",
    telemetry_redacted: true,
  });
  assert.equal(localOnly.badge, "Local-only enforced");

  const cloudOptIn = describePrivacyMode({
    allow_cloud_private: true,
    private_local_only_enforced: false,
    policy_summary: "Cloud fallback enabled.",
    telemetry_redacted: true,
  });
  assert.equal(cloudOptIn.badge, "Cloud opt-in active");
});
