import apiClient from './client'
import type {
  Assessment,
  AssessmentQuestion,
  CreateAssessmentRequest,
  UpdateAssessmentRequest,
  CreateAssessmentQuestionRequest,
  UpdateAssessmentQuestionRequest,
  AssessmentAttempt,
  AttemptSummary,
  AnswerSubmission,
  SubmitAttemptResponse,
} from '@/lib/types/assessments'

export const assessmentsApi = {
  list: async (notebookId?: string): Promise<Assessment[]> => {
    const params = notebookId ? { notebook_id: notebookId } : undefined
    const response = await apiClient.get<Assessment[]>('/assessments', {
      params,
    })
    return response.data
  },
  get: async (id: string): Promise<Assessment> => {
    const response = await apiClient.get<Assessment>(`/assessments/${id}`)
    return response.data
  },
  create: async (
    data: CreateAssessmentRequest,
  ): Promise<Assessment> => {
    const response = await apiClient.post<Assessment>('/assessments', data)
    return response.data
  },
  update: async (
    id: string,
    data: UpdateAssessmentRequest,
  ): Promise<Assessment> => {
    const response = await apiClient.put<Assessment>(
      `/assessments/${id}`,
      data,
    )
    return response.data
  },
  delete: async (id: string): Promise<boolean> => {
    const response = await apiClient.delete<boolean>(`/assessments/${id}`)
    return response.data
  },
  listQuestions: async (
    assessmentId: string,
  ): Promise<AssessmentQuestion[]> => {
    const response = await apiClient.get<AssessmentQuestion[]>(
      `/assessments/${assessmentId}/questions`,
    )
    return response.data
  },
  createQuestion: async (
    assessmentId: string,
    data: CreateAssessmentQuestionRequest,
  ): Promise<AssessmentQuestion> => {
    const response = await apiClient.post<AssessmentQuestion>(
      `/assessments/${assessmentId}/questions`,
      data,
    )
    return response.data
  },
  updateQuestion: async (
    questionId: string,
    data: UpdateAssessmentQuestionRequest,
  ): Promise<AssessmentQuestion> => {
    const response = await apiClient.put<AssessmentQuestion>(
      `/assessment-questions/${questionId}`,
      data,
    )
    return response.data
  },
  deleteQuestion: async (questionId: string): Promise<boolean> => {
    const response = await apiClient.delete<boolean>(
      `/assessment-questions/${questionId}`,
    )
    return response.data
  },
  generateQuestions: async (
    assessmentId: string,
  ): Promise<AssessmentQuestion[]> => {
    const response = await apiClient.post<AssessmentQuestion[]>(
      `/assessments/${assessmentId}/generate-questions`,
      {},
      { timeout: 120_000 },
    )
    return response.data
  },
  startAttempt: async (assessmentId: string): Promise<AssessmentAttempt> => {
    const response = await apiClient.post<AssessmentAttempt>(
      `/assessments/${assessmentId}/attempts`,
      {},
    )
    return response.data
  },
  submitAttempt: async (
    attemptId: string,
    answers: AnswerSubmission[],
  ): Promise<SubmitAttemptResponse> => {
    const response = await apiClient.post<SubmitAttemptResponse>(
      `/assessment-attempts/${attemptId}/submit`,
      { answers },
    )
    return response.data
  },
  getAttempt: async (attemptId: string): Promise<AssessmentAttempt> => {
    const response = await apiClient.get<AssessmentAttempt>(
      `/assessment-attempts/${attemptId}`,
    )
    return response.data
  },
  listAttempts: async (
    assessmentId: string,
  ): Promise<AttemptSummary[]> => {
    const response = await apiClient.get<AttemptSummary[]>(
      `/assessments/${assessmentId}/attempts`,
    )
    return response.data
  },
}
