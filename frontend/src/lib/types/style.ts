export interface StyleProfile {
  id: string
  name: string
  description: string
  sample_text: string
  created_at: string
  updated_at: string
}

export interface CreateStyleProfileRequest {
  name: string
  description?: string
  sample_text?: string
}

export interface UpdateStyleProfileRequest {
  name?: string
  description?: string
  sample_text?: string
}

export interface StyleScore {
  id: string
  profile_id: string
  content: string
  heuristic_score: number
  llm_score: number
  combined_score: number
  breakdown: string
  reasoning: string
  created_at: string
}

export interface ScoreStyleRequest {
  profile_id: string
  content: string
  model_override?: string
}

export interface ScoreStyleResponse {
  id: string
  profile_id: string
  content: string
  heuristic_score: number
  llm_score: number
  combined_score: number
  breakdown: string
  reasoning: string
  created_at: string
}

// Parsed breakdown JSON shape (from backend 4b)
export interface StyleBreakdown {
  avgSentenceLength: number
  typeTokenRatio: number
  fleschKincaid: number
  passiveVoice: number
  profileAvgSentenceLength: number
  profileTypeTokenRatio: number
  profileFleschKincaid: number
  profilePassiveVoice: number
  stylometricDelta: number
}
