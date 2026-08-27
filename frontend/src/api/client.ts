/** Client HTTP. Seul module qui connaît les URL du backend. */

import {
  ApiError,
  type Catalog,
  type ConnectionTestResult,
  type DiscoveryResult,
  type Pipeline,
  type PipelineConfig,
  type PipelineSummary,
  type NlPipelineGeneration,
  type ChatMessage,
  type Run,
  type SecretFinding,
} from "./types";

const BASE = import.meta.env.VITE_API_URL ?? "/api";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });

  if (!response.ok) {
    // Le backend renvoie {detail, field_errors} ; on préserve les deux pour
    // que le formulaire puisse annoter les champs fautifs.
    let detail = `Erreur ${response.status}`;
    let fieldErrors: Record<string, string> = {};
    try {
      const body = await response.json();
      detail = body.detail ?? detail;
      fieldErrors = body.field_errors ?? {};
    } catch {
      /* réponse sans corps JSON */
    }
    throw new ApiError(detail, response.status, fieldErrors);
  }

  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  catalog: () => request<Catalog>("/catalog"),

  listPipelines: () => request<PipelineSummary[]>("/pipelines"),
  getPipeline: (id: number) => request<Pipeline>(`/pipelines/${id}`),
  createPipeline: (config: PipelineConfig) =>
    request<Pipeline>("/pipelines", {
      method: "POST",
      body: JSON.stringify(config),
    }),
  updatePipeline: (id: number, config: PipelineConfig) =>
    request<Pipeline>(`/pipelines/${id}`, {
      method: "PUT",
      body: JSON.stringify(config),
    }),
  deletePipeline: (id: number) =>
    request<void>(`/pipelines/${id}`, { method: "DELETE" }),

  testConnection: (config: PipelineConfig) =>
    request<ConnectionTestResult>("/pipelines/test-connection", {
      method: "POST",
      body: JSON.stringify(config),
    }),

  discover: (config: PipelineConfig) =>
    request<DiscoveryResult>("/pipelines/discover", {
      method: "POST",
      body: JSON.stringify(config),
    }),

  envStatus: (names: string[]) =>
    request<Record<string, boolean>>("/catalog/env-status", {
      method: "POST",
      body: JSON.stringify({ names }),
    }),

  auditSecrets: () => request<SecretFinding[]>("/pipelines/secrets/audit"),

  exportYaml: () => request<{ content: string }>("/pipelines/export/yaml"),
  importYaml: (content: string) =>
    request<PipelineSummary[]>("/pipelines/import/yaml", {
      method: "POST",
      body: JSON.stringify({ content }),
    }),

  generatePipelineFromDescription: (description: string, additions = "") =>
    request<NlPipelineGeneration>("/nl-pipelines/generate", {
      method: "POST",
      body: JSON.stringify({ description, additions }),
    }),

  chatPipeline: (payload: {
    message: string;
    messages?: ChatMessage[];
    current_config?: PipelineConfig | null;
    run_error?: string | null;
    thread_id?: string;
  }) =>
    request<NlPipelineGeneration>("/nl-pipelines/chat", {
      method: "POST",
      body: JSON.stringify({
        ...payload,
        messages: payload.messages ?? [],
        current_config: payload.current_config ?? null,
        run_error: payload.run_error ?? null,
        thread_id: payload.thread_id ?? "default",
      }),
    }),

  resumeApproval: (threadId: string, decision: "approve" | "reject") =>
    request<NlPipelineGeneration>("/nl-pipelines/approve", {
      method: "POST",
      body: JSON.stringify({ thread_id: threadId, decision }),
    }),

  enhancePrompt: (text: string) =>
    request<{ enhanced_prompt: string }>("/nl-pipelines/enhance-prompt", {
      method: "POST",
      body: JSON.stringify({ text }),
    }),

  triggerRun: (pipelineId: number) =>
    request<Run>(`/pipelines/${pipelineId}/runs`, { method: "POST" }),
  listRuns: (pipelineId: number) =>
    request<Run[]>(`/pipelines/${pipelineId}/runs`),
  listRecentRuns: () => request<Run[]>("/runs"),
  getRun: (id: number) => request<Run>(`/runs/${id}`),
};
