import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  getInhabitantState,
  getProvidersStatus,
  listInhabitants,
  listRecentPublicDiscussions,
} from "../src/lib/api.ts";
import { formatCommentCount } from "../src/lib/format.ts";
import {
  findInhabitantByHandle,
  formatCommunicationMeta,
  formatEpistemicStyle,
  formatStanceLabel,
  formatTopicLabel,
  formatUnitPercent,
} from "../src/lib/inhabitants.ts";
import { deriveProviderReadiness } from "../src/lib/readiness.ts";
import type { InhabitantProfile, ProvidersStatus } from "../src/lib/types.ts";

function makeProviderStatus(overrides: Partial<ProvidersStatus> = {}): ProvidersStatus {
  return {
    local_available: false,
    local_models: [],
    free_cloud_providers: [],
    active_default_model: null,
    fallback_active: false,
    fallback_notice: null,
    zero_cost_enforced: true,
    ollama_reachable: false,
    configured_local_model: "qwen3.5:9b",
    configured_local_model_available: false,
    cloud_private_allowed: false,
    ...overrides,
  };
}

describe("Society Lobby helpers and recent-public API client", () => {
  it("formats singular, zero, and plural comment counts", () => {
    assert.equal(formatCommentCount(undefined), "0 comments");
    assert.equal(formatCommentCount(0), "0 comments");
    assert.equal(formatCommentCount(1), "1 comment");
    assert.equal(formatCommentCount(8), "8 comments");
    assert.equal(formatCommentCount(-3), "0 comments");
  });

  it("calls /api/v1/discussions/recent with limit clamped to 1..5", async () => {
    const requestedUrls: string[] = [];
    const originalFetch = globalThis.fetch;

    globalThis.fetch = (async (input: string | URL | Request) => {
      requestedUrls.push(String(input));
      return new Response(
        JSON.stringify({
          items: [
            {
              id: "pub-1",
              question: "Are we becoming too dependent on automation?",
              visibility: "public",
              status: "completed",
              created_at: "2026-11-29T10:00:00Z",
              updated_at: "2026-11-29T11:00:00Z",
              comment_count: 6,
            },
          ],
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        },
      );
    }) as typeof fetch;

    try {
      const defaultRes = await listRecentPublicDiscussions();
      assert.equal(defaultRes.items[0]?.comment_count, 6);

      await listRecentPublicDiscussions(25);
      await listRecentPublicDiscussions(0);

      assert.ok(requestedUrls[0]?.endsWith("/api/v1/discussions/recent?limit=5"));
      assert.ok(requestedUrls[1]?.endsWith("/api/v1/discussions/recent?limit=5"));
      assert.ok(requestedUrls[2]?.endsWith("/api/v1/discussions/recent?limit=5"));

      await listRecentPublicDiscussions(3);
      await listRecentPublicDiscussions(-2);
      assert.ok(requestedUrls[3]?.endsWith("/api/v1/discussions/recent?limit=3"));
      assert.ok(requestedUrls[4]?.endsWith("/api/v1/discussions/recent?limit=1"));
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("fetches /api/v1/providers/status and derives visibility-aware readiness accurately", async () => {
    const originalFetch = globalThis.fetch;
    const payload = makeProviderStatus({
      ollama_reachable: true,
      local_models: ["gemma3:4b"],
      configured_local_model: "qwen3.5:9b",
      configured_local_model_available: false,
      free_cloud_providers: ["openrouter"],
      cloud_private_allowed: false,
    });

    globalThis.fetch = (async () =>
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })) as typeof fetch;

    try {
      const fetched = await getProvidersStatus();
      assert.equal(fetched.configured_local_model, "qwen3.5:9b");
      assert.equal(fetched.configured_local_model_available, false);
    } finally {
      globalThis.fetch = originalFetch;
    }

    // 1. Ollama unreachable + no cloud fallback.
    const down = deriveProviderReadiness({
      visibility: "public",
      status: makeProviderStatus({ ollama_reachable: false }),
      isLoading: false,
      isError: false,
    });
    assert.equal(down.kind, "ollama_unavailable");
    assert.match(down.title ?? "", /not running/i);
    assert.equal(down.command, "ollama serve");
    assert.equal(down.showCheckAgain, true);

    // 2. Healthy: Ollama reachable with configured model installed -> subtle indicator only.
    const ready = deriveProviderReadiness({
      visibility: "private",
      status: makeProviderStatus({
        ollama_reachable: true,
        local_available: true,
        local_models: ["qwen3.5:9b"],
        configured_local_model: "qwen3.5:9b",
        configured_local_model_available: true,
        active_default_model: "qwen3.5:9b",
      }),
      isLoading: false,
      isError: false,
    });
    assert.equal(ready.kind, "ready");
    assert.equal(ready.title, null);
    assert.equal(ready.showCheckAgain, false);
    assert.match(ready.subtleText ?? "", /qwen3\.5:9b/);

    // 3 & 4. Ollama reachable, different model installed, configured model missing.
    const missing = deriveProviderReadiness({
      visibility: "public",
      status: makeProviderStatus({
        ollama_reachable: true,
        local_available: false,
        local_models: ["gemma3:4b"],
        configured_local_model: "qwen3.5:9b",
        configured_local_model_available: false,
      }),
      isLoading: false,
      isError: false,
    });
    assert.equal(missing.kind, "model_missing");
    assert.match(missing.title ?? "", /Ollama is running.*qwen3\.5:9b/i);
    assert.equal(missing.command, "ollama pull qwen3.5:9b");

    // 5, 6, 8. Visibility switching with configured cloud fallback + override disabled.
    const cloudOnlyStatus = makeProviderStatus({
      ollama_reachable: false,
      free_cloud_providers: ["openrouter"],
      cloud_private_allowed: false,
    });
    const publicCloud = deriveProviderReadiness({
      visibility: "public",
      status: cloudOnlyStatus,
      isLoading: false,
      isError: false,
    });
    assert.equal(publicCloud.kind, "cloud_fallback");
    assert.match(publicCloud.detail ?? "", /openrouter/i);
    assert.match(publicCloud.detail ?? "", /not live-verified/i);

    const privateBlocked = deriveProviderReadiness({
      visibility: "private",
      status: cloudOnlyStatus,
      isLoading: false,
      isError: false,
    });
    assert.equal(privateBlocked.kind, "ollama_unavailable");
    assert.match(privateBlocked.detail ?? "", /privacy settings/i);

    // 7. Private with explicit override enabled allows cloud fallback.
    const privateOptIn = deriveProviderReadiness({
      visibility: "private",
      status: makeProviderStatus({
        ollama_reachable: false,
        free_cloud_providers: ["groq"],
        cloud_private_allowed: true,
      }),
      isLoading: false,
      isError: false,
    });
    assert.equal(privateOptIn.kind, "cloud_fallback");
    assert.match(privateOptIn.detail ?? "", /groq/i);

    // 10. Status API error -> check_failed, never falsely reports Ollama offline.
    const checkFailed = deriveProviderReadiness({
      visibility: "public",
      status: undefined,
      isLoading: false,
      isError: true,
    });
    assert.equal(checkFailed.kind, "check_failed");
    assert.doesNotMatch(checkFailed.title ?? "", /Ollama is not running/i);
    assert.equal(checkFailed.showCheckAgain, true);
  });

  it("fetches /api/v1/inhabitants and formats inhabitant profile summaries accurately", async () => {
    const sampleInhabitants: InhabitantProfile[] = [
      {
        handle: "maya_builds",
        display_name: "Maya Deshmukh",
        occupation: "Self-taught full-stack developer and career-changer mentor",
        is_synthetic_ai: true,
        expertise: ["web application debugging", "developer onboarding"],
        interests: ["adult technical education"],
        core_values: ["accessible entry points"],
        knowledge_gaps: ["formal curriculum accreditation"],
        communication_style: {
          formality: "conversational",
          typical_length: "medium",
          rhythm_note: "Warm, encouraging, grounds points in beginner moments.",
          epistemic_style: "lived_experience",
        },
      },
      {
        handle: "tessa_k_ops",
        display_name: "Tessa Kowalski",
        occupation: "Site reliability engineer",
        is_synthetic_ai: true,
        expertise: ["incident response", "capacity planning"],
        interests: ["postmortem engineering"],
        core_values: ["operational clarity"],
        knowledge_gaps: ["early childhood pedagogy"],
        communication_style: {
          formality: "terse",
          typical_length: "terse",
          rhythm_note: "Blunt, one or two crisp sentences, zero small talk or filler.",
          epistemic_style: "empirical_evidence",
        },
      },
    ];

    const originalFetch = globalThis.fetch;
    const requestedUrls: string[] = [];
    globalThis.fetch = (async (input: string | URL | Request) => {
      requestedUrls.push(String(input));
      return new Response(JSON.stringify({ items: sampleInhabitants }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    try {
      const res = await listInhabitants();
      assert.ok(requestedUrls[0]?.endsWith("/api/v1/inhabitants"));
      assert.equal(res.items.length, 2);
      assert.equal(res.items[0]?.display_name, "Maya Deshmukh");
    } finally {
      globalThis.fetch = originalFetch;
    }

    assert.equal(formatEpistemicStyle("empirical_evidence"), "Empirical evidence");
    assert.equal(formatEpistemicStyle("first_principles"), "First principles");
    assert.equal(formatEpistemicStyle("custom_style"), "Custom style");

    assert.equal(
      formatCommunicationMeta(sampleInhabitants[0]!.communication_style),
      "Conversational · medium replies · Lived experience",
    );

    assert.equal(
      findInhabitantByHandle(sampleInhabitants, "tessa_k_ops")?.display_name,
      "Tessa Kowalski",
    );
    assert.equal(findInhabitantByHandle(sampleInhabitants, "missing"), null);
    assert.equal(findInhabitantByHandle(sampleInhabitants, null), null);
  });

  it("fetches /api/v1/inhabitants/{handle}/state and formats public cognitive evolution", async () => {
    const originalFetch = globalThis.fetch;
    const urls: string[] = [];

    globalThis.fetch = (async (input: string | URL | Request) => {
      urls.push(String(input));
      if (String(input).includes("missing")) {
        return new Response(JSON.stringify({ detail: "Inhabitant not found." }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(
        JSON.stringify({
          handle: "maya_builds",
          display_name: "Maya Deshmukh",
          is_synthetic_ai: true,
          beliefs: [
            {
              topic_key: "public-transit",
              stance: 0.42,
              certainty: 0.72,
              rationale: "Signal priority pays off faster than fleet swaps.",
              source: "public_discussion",
              evidence_count: 2,
              updated_at: "2026-12-03T12:00:00Z",
            },
          ],
          opinion_evolution: [],
          episodic_memories: [],
          semantic_memories: [],
          relationships: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }) as typeof fetch;

    try {
      const state = await getInhabitantState("maya_builds");
      assert.ok(urls[0]?.endsWith("/api/v1/inhabitants/maya_builds/state"));
      assert.equal(state.beliefs.length, 1);
      assert.equal(formatTopicLabel("public-transit"), "Public transit");
      assert.equal(formatStanceLabel(0.42), "+0.42 (Supportive)");
      assert.equal(formatStanceLabel(-0.35), "-0.35 (Skeptical)");
      assert.equal(formatStanceLabel(0.05), "+0.05 (Balanced)");
      assert.equal(formatUnitPercent(0.724), "72%");
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
