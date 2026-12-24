import type { PromptCapture, PromptSummary, PromptVersion } from "./api";

export const CAPTURED_AT = "2026-12-24T10:00:00Z";

export const captured = (over: Partial<PromptCapture> = {}): PromptCapture => ({
  prompt: "review",
  description: "Reviews an area.",
  arguments: [
    { name: "area", description: null, required: true, status: "placed" },
    { name: "tone", description: "How to sound.", required: false, status: "not_found" },
  ],
  text: "Review {{area}}. <img src=x onerror=alert(1)>",
  omitted: [{ type: "image", role: "user", uri: null, mime_type: "image/png" }],
  refusal: null,
  captured_at: CAPTURED_AT,
  ...over,
});

export const promptVersion = (over: Partial<PromptVersion> = {}): PromptVersion => ({
  prompt_id: "review",
  version: 1,
  description: "Reviews an area.",
  text: "Review {{area}}.",
  arguments: [{ name: "area", description: null, required: true }],
  source: { connection: "team-mcp", prompt: "review", captured_at: CAPTURED_AT },
  created_at: CAPTURED_AT,
  published: false,
  published_at: null,
  ...over,
});

export const promptSummary = (over: Partial<PromptSummary> = {}): PromptSummary => ({
  id: "review",
  description: "Reviews an area.",
  latest_version: 1,
  published_version: null,
  updated_at: CAPTURED_AT,
  source: { connection: "team-mcp", prompt: "review", captured_at: CAPTURED_AT },
  ...over,
});
