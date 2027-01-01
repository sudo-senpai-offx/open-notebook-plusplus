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
