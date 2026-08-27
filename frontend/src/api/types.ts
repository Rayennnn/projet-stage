/**
 * Types miroir des DTO FastAPI.
 *
 * `OptionField` est le contrat central : le backend décrit ses champs, le
 * formulaire les rend. Aucun composant ne connaît « postgres » ou « bigquery ».
 */

export type OptionType =
  | "string"
  | "text"
  | "integer"
  | "boolean"
  | "select"
  | "list"
  | "object";

export interface OptionField {
  name: string;
  label: string;
  type: OptionType;
  required: boolean;
  default: unknown;
  help: string | null;
  choices: string[];
  secret: boolean;
  placeholder: string | null;
  essential?: boolean;
}

export interface DiscoveryCapability {
  supported: boolean;
  /** Option que les éléments découverts viennent remplir, si applicable. */
  target: string | null;
  label: string;
}

export interface TypeEntry {
  type: string;
  label: string;
  description: string;
  options: OptionField[];
  /** Absent côté destination : seules les sources s'explorent. */
  discovery?: DiscoveryCapability;
}

export interface DiscoveryResult {
  assets: string[];
  target: string | null;
  note: string;
}

export interface SecretFinding {
  pipeline: string;
  field: string;
  level: "warning" | "error";
  message: string;
}

export interface Catalog {
  sources: TypeEntry[];
  destinations: TypeEntry[];
  write_dispositions: WriteDisposition[];
  load_strategies: Record<WriteDisposition, LoadStrategyOption[]>;
  hints_defaults: SourceHints;
}

export type WriteDisposition = "append" | "replace" | "merge";

export type LoadStrategy =
  | "insert_only"
  | "delete_insert"
  | "scd2"
  | "upsert"
  | "truncate_and_insert"
  | "insert_from_staging"
  | "staging_optimized";

export interface LoadStrategyOption {
  value: LoadStrategy;
  label: string;
  description: string;
}

export interface IncrementalHint {
  cursor_path: string;
  initial_value: string | null;
}

export interface SourceHints {
  write_disposition: WriteDisposition;
  load_strategy: LoadStrategy;
  primary_key: string[];
  incremental: IncrementalHint | null;
}

export type OptionValues = Record<string, unknown>;

export interface PipelineConfig {
  name: string;
  description: string;
  source: { type: string; options: OptionValues; hints: SourceHints };
  destination: { type: string; dataset_name: string; options: OptionValues };
}

export type RunStatus = "pending" | "running" | "succeeded" | "failed";

export interface Run {
  id: number;
  pipeline_id: number;
  status: RunStatus;
  started_at: string;
  finished_at: string | null;
  duration_seconds: number | null;
  rows_loaded: number;
  tables: Record<string, number>;
  error: string | null;
}

export interface PipelineSummary {
  id: number;
  name: string;
  description: string;
  source_type: string;
  destination_type: string;
  dataset_name: string;
  updated_at: string;
  last_run: Run | null;
}

export interface Pipeline {
  id: number;
  name: string;
  description: string;
  config: PipelineConfig;
  created_at: string;
  updated_at: string;
}

export interface ConnectionTestResult {
  ok: boolean;
  message: string;
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

export interface SuggestedChange {
  field: string;
  issue: string;
  suggestion: string;
}

export interface NlPipelineGeneration {
  config: PipelineConfig | null;
  yaml: string | null;
  missing_fields: string[];
  questions: string[];
  validation_errors: Record<string, string>;
  assistant_message: string;
  messages: ChatMessage[];
  suggested_changes: SuggestedChange[];
  approval_required?: boolean;
  approved?: boolean | null;
}

/** Erreur d'API portant les erreurs champ par champ (NF6). */
export class ApiError extends Error {
  readonly status: number;
  readonly fieldErrors: Record<string, string>;

  constructor(
    message: string,
    status: number,
    fieldErrors: Record<string, string> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fieldErrors = fieldErrors;
  }
}
