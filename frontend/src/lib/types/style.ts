// Frontend domain types for the Style Scorer & Calibration Studio (Commit 17).
// Mirrors the backend StyleProfile / StylometricFingerprint / StyleScoreRun
// models defined in open_notebook/domain/style.py. Plain TS interfaces (no
// class wrappers) so they stay serializable across the API boundary.

export interface StylometricFingerprint {
  sentence_length_mean: number
  sentence_length_std: number
  type_token_ratio: number
  flesch_kincaid_grade: number
  passive_voice_ratio: number
  punctuation_distribution: Record<string, number>
  top_ngrams: string[]
}

export interface StyleProfile {
  id?: string
  user_id: string
  name: string
  description?: string
  reference_texts: string[]
  baseline_fingerprint: StylometricFingerprint
  rubric_dimensions: string[]
  created?: string
  updated?: string
}

export interface StyleScoreRun {
  id?: string
  profile_id: string
  draft_text: string
  overall_score: number
  dimension_scores: Record<string, number>
  deterministic_metrics: StylometricFingerprint
  baseline_comparison: Record<string, number>
  rubric_evaluation: {
    rationale: string
    dimension_scores: Record<string, number>
    overall_score: number
    rewrite_suggestions: string[]
  }
  rewrite_deltas: string[]
  telemetry: {
    provider_used?: string
    artifact_tier_used?: string
    latency_ms?: number
    input_chars?: number
    output_chars?: number
  }
  created?: string
}

export interface StyleScoreOutput {
  dimension_scores: Record<string, number>
  overall_score: number
  rationale: string
  rewrite_suggestions: string[]
}

export interface CalibrateProfileRequest {
  exemplar_texts: string[]
  rubric_dimensions?: string[]
}

export interface ScoreDraftRequest {
  profile_id: string
  draft_text: string
}

export type StyleRubricDimension =
  | 'tone_match'
  | 'vocabulary_alignment'
  | 'sentence_rhythm'
  | 'passive_voice'
  | 'readability'
  | 'punctuation_cadence'

export type ScoreDimensionKey =
  | 'sentence_length'
  | 'sentence_variance'
  | 'lexical_diversity'
  | 'readability'
  | 'passive_voice'

export const DEFAULT_RUBRIC_DIMENSIONS: StyleRubricDimension[] = [
  'tone_match',
  'vocabulary_alignment',
  'sentence_rhythm',
  'passive_voice',
  'readability',
  'punctuation_cadence',
]

export const RUBRIC_LABELS: Record<StyleRubricDimension, string> = {
  tone_match: 'Tone Match',
  vocabulary_alignment: 'Vocabulary Alignment',
  sentence_rhythm: 'Sentence Rhythm',
  passive_voice: 'Passive Voice',
  readability: 'Readability',
  punctuation_cadence: 'Punctuation Cadence',
}

export const RUBRIC_DESCRIPTIONS: Record<StyleRubricDimension, string> = {
  tone_match: 'How closely the draft echoes the exemplar voice and mood.',
  vocabulary_alignment: 'Lexical overlap with the exemplar word choice.',
  sentence_rhythm: 'Cadence and length spread vs. the exemplar fingerprint.',
  passive_voice: 'Share of passive constructions vs. exemplar baseline.',
  readability: 'Flesch-Kincaid grade-level proximity to exemplars.',
  punctuation_cadence: 'Punctuation mark distribution per 100 words.',
}
