export interface Assessment {
  id: string
  notebook_id: string | null
  title: string
  description: string
  assessment_type: string
  num_questions: number
  time_limit_seconds: number | null
  created_at: string
  updated_at: string
}

export interface AssessmentQuestion {
  id: string
  assessment_id: string
  ordinal: number
  question_text: string
  question_type: string
  options: string
  correct_answer: string
  explanation: string
  created_at: string
  updated_at: string
}

export interface CreateAssessmentRequest {
  notebook_id?: string
  title: string
  description?: string
  assessment_type?: string
  num_questions?: number
  time_limit_seconds?: number
}

export interface UpdateAssessmentRequest {
  title?: string
  description?: string
  assessment_type?: string
  num_questions?: number
  time_limit_seconds?: number | null
}

export interface CreateAssessmentQuestionRequest {
  ordinal?: number
  question_text: string
  question_type?: string
  options?: string[]
  correct_answer: string
  explanation?: string
}

export interface UpdateAssessmentQuestionRequest {
  ordinal?: number
  question_text?: string
  question_type?: string
  options?: string[]
  correct_answer?: string
  explanation?: string
}

// ── Attempt types (5b-2 backend) ──────────────────────────────────────

export interface AttemptQuestion {
  id: string
  ordinal: number
  question_text: string
  question_type: string
  options: string
}

export interface AttemptResult {
  question_id: string
  question_text: string
  user_answer: string
  correct_answer: string
  is_correct: boolean
  explanation: string
}

export interface AssessmentAttempt {
  id: string
  assessment_id: string
  started_at: string
  submitted_at: string | null
  score: number | null
  total_questions: number
  questions: AttemptQuestion[] | null
  results: AttemptResult[] | null
}

export interface AttemptSummary {
  id: string
  started_at: string
  submitted_at: string | null
  score: number | null
  total_questions: number
}

export interface AnswerSubmission {
  question_id: string
  user_answer: string
}

export interface SubmitAttemptResponse {
  score: number
  total_questions: number
  correct_count: number
  results: AttemptResult[]
}
