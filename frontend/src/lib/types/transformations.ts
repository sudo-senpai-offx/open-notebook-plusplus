export interface Transformation {
  id: string
  name: string
  title: string
  description: string
  prompt: string
  apply_default: boolean
  model_id: string | null
  created: string
  updated: string
}

export interface CreateTransformationRequest {
  name: string
  title: string
  description: string
  prompt: string
  apply_default?: boolean
  model_id?: string | null
}

export interface UpdateTransformationRequest {
  name?: string
  title?: string
  description?: string
  prompt?: string
  apply_default?: boolean
  model_id?: string | null
}

export interface ExecuteTransformationRequest {
  transformation_id: string
  input_text: string
  model_id?: string | null
  artifact_tier?: 'auto' | 'raw' | 'dense_facts' | 'hierarchical_summary'
  source_id?: string | null
}

export interface ExecuteTransformationResponse {
  output: string
  transformation_id: string
  model_id: string | null
  model_tier?: string
  is_sandbox?: boolean
  cached?: boolean
  map_reduce_used?: boolean
  citations?: Array<Record<string, unknown>>
  provider_used?: string | null
  artifact_tier_used?: string | null
  latency_ms?: number | null
  input_chars?: number | null
  output_chars?: number | null
  reasoning?: string | null
}

export interface DefaultPrompt {
  transformation_instructions: string
}

export interface BuiltInPrompt {
  key: string
  name: string
  title: string
  description: string
  format: string
  prompt: string
}

// ── Chain execution types ──────────────────────────────────────────────

export interface ChainStepRequest {
  transformation_id: string
  artifact_tier?: 'auto' | 'raw' | 'dense_facts' | 'hierarchical_summary'
  model_id?: string | null
  prompt_override?: string | null
}

export interface TransformationChainRequest {
  chain: ChainStepRequest[]
  source_id?: string | null
  model_tier?: 'cloud' | 'cloud_free' | 'local'
}

export interface ChainStepResult {
  step: number
  transformation_id: string
  transformation_name?: string
  artifact_tier_used?: string | null
  provider_used?: string | null
  latency_ms?: number | null
  input_chars?: number | null
  output_chars?: number | null
  reasoning?: string | null
  output: string
}

export interface TransformationChainResponse {
  final_output: string
  step_outputs: ChainStepResult[]
  total_latency_ms: number
  source_id?: string | null
  steps_completed: number
  total_steps: number
}

// ── Run history types ──────────────────────────────────────────────────

export interface TransformationRunResponse {
  id: string
  template_id?: string | null
  input_hash: string
  model_tier: string
  model?: string | null
  status: string
  input_chunk_ids: string[]
  output_source_id?: string | null
  error_message?: string | null
  created_at?: string | null
  completed_at?: string | null
  is_sandbox: boolean
  provider_used?: string | null
  artifact_tier_used?: string | null
  reasoning_content?: string | null
  latency_ms?: number | null
  input_chars?: number | null
  output_chars?: number | null
  step_outputs: Array<Record<string, unknown>>
}

// ── Artifact tier options ──────────────────────────────────────────────

export type ArtifactTier = 'auto' | 'raw' | 'dense_facts' | 'hierarchical_summary'

export const ARTIFACT_TIER_OPTIONS: Array<{ value: ArtifactTier; labelKey: string }> = [
  { value: 'auto', labelKey: 'transformations.tierAuto' },
  { value: 'raw', labelKey: 'transformations.tierRaw' },
  { value: 'dense_facts', labelKey: 'transformations.tierDenseFacts' },
  { value: 'hierarchical_summary', labelKey: 'transformations.tierSummary' },
]
