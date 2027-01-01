// Training types (7a) — SFT synthetic data generation.

export type TrainingExample =
  | { instruction: string; input: string; output: string }
  | { messages: Array<{ role: string; content: string }> }
  | { prompt: string; completion: string };

export interface FormatInfo {
  id: string;
  name: string;
  description: string;
}

export interface TrainingRun {
  id: string;
  source_ids: string[];
  notebook_id: string | null;
  format: string;
  requested_count: number;
  returned_count: number;
  model_used: string | null;
  created_at: string;
}

export interface SyntheticDataRequest {
  source_ids?: string[];
  notebook_id?: string;
  format?: string;
  count?: number;
  model_override?: string;
}

export interface SyntheticDataResponse {
  format: string;
  requested_count: number;
  returned_count: number;
  examples: TrainingExample[];
  model_used: string | null;
}
