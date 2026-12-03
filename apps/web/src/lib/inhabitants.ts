import type { InhabitantCommunicationStyle, InhabitantProfile } from "./types.ts";

const EPISTEMIC_STYLE_LABELS: Readonly<Record<string, string>> = {
  empirical_evidence: "Empirical evidence",
  lived_experience: "Lived experience",
  institutional_authority: "Institutional authority",
  first_principles: "First principles",
  community_consensus: "Community consensus",
};

function capitalizeWord(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) {
    return "";
  }
  return trimmed.charAt(0).toUpperCase() + trimmed.slice(1);
}

export function formatEpistemicStyle(epistemicStyle: string): string {
  const normalized = epistemicStyle.trim().toLowerCase();
  if (normalized in EPISTEMIC_STYLE_LABELS) {
    return EPISTEMIC_STYLE_LABELS[normalized] ?? epistemicStyle;
  }
  return capitalizeWord(normalized.replace(/_/g, " "));
}

export function formatCommunicationMeta(style: InhabitantCommunicationStyle): string {
  const parts = [
    capitalizeWord(style.formality),
    `${style.typical_length.trim()} replies`,
    formatEpistemicStyle(style.epistemic_style),
  ].filter(Boolean);
  return parts.join(" · ");
}

export function findInhabitantByHandle(
  inhabitants: readonly InhabitantProfile[],
  handle: string | null,
): InhabitantProfile | null {
  if (!handle) {
    return null;
  }
  return inhabitants.find((item) => item.handle === handle) ?? null;
}

export function formatTopicLabel(topicKey: string): string {
  const cleaned = topicKey.trim().replace(/[-_]+/g, " ");
  if (!cleaned) {
    return "General";
  }
  return capitalizeWord(cleaned);
}

export function formatStanceLabel(stance: number): string {
  const signed = stance >= 0 ? `+${stance.toFixed(2)}` : stance.toFixed(2);
  if (stance > 0.2) {
    return `${signed} (Supportive)`;
  }
  if (stance < -0.2) {
    return `${signed} (Skeptical)`;
  }
  return `${signed} (Balanced)`;
}

export function formatUnitPercent(value: number): string {
  const clamped = Math.max(0, Math.min(1, value));
  return `${Math.round(clamped * 100)}%`;
}
