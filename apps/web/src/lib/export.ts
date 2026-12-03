export type DiscussionExportFormat = "md" | "json";

export function getExportMimeType(format: DiscussionExportFormat): string {
  return format === "json"
    ? "application/json;charset=utf-8"
    : "text/markdown;charset=utf-8";
}

export function buildDiscussionExportFilename(
  question: string,
  discussionId: string,
  format: DiscussionExportFormat,
): string {
  const collapsed = question.replace(/\s+/g, " ").trim().toLowerCase();
  let slug = collapsed.replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  if (slug.length > 48) {
    slug = slug.slice(0, 48).replace(/-+$/g, "");
  }
  if (!slug) {
    slug = "discussion";
  }
  const shortId = discussionId.replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 8) || "export";
  return `${slug}-${shortId}.${format}`;
}

export function parseContentDispositionFilename(
  headerValue: string | null,
): string | null {
  if (!headerValue) {
    return null;
  }
  const quotedMatch = /filename="([^"]+)"/i.exec(headerValue);
  if (quotedMatch?.[1]) {
    const clean = quotedMatch[1].trim();
    return clean || null;
  }
  const bareMatch = /filename=([^;\s]+)/i.exec(headerValue);
  if (bareMatch?.[1]) {
    const clean = bareMatch[1].trim();
    return clean || null;
  }
  return null;
}
