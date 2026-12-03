import apiClient from './client'
import type {
  CourseResponse,
  CreateCourseRequest,
  UpdateCourseRequest,
  DraftResponse,
  CreateDraftRequest,
  DraftAdvanceRequest,
  DraftApproveRequest,
  DraftGenerateRequest,
  DraftGenerateResponse,
  ExportRequest,
  EnrollRequest,
  CourseEnrollmentResponse,
  CourseObjectiveResponse,
  CourseLessonResponse,
  CourseAssessmentResponse,
  AlignmentReportResponse,
} from '@/lib/types/api'
import { COURSE_PIPELINE_STEPS } from '@/lib/types/api'

const encodePathId = (value: string) => encodeURIComponent(value)
const id = (courseId: string) => encodePathId(courseId)

export const courseApi = {
  // ── Courses ──────────────────────────────────────────────────────

  list: async (params?: { status?: string; notebookId?: string }) => {
    const search = new URLSearchParams()
    if (params?.status) search.set('status', params.status)
    if (params?.notebookId) search.set('notebook_id', params.notebookId)
    const qs = search.toString() ? `?${search.toString()}` : ''
    const { data } = await apiClient.get<CourseResponse[]>(`/courses${qs}`)
    return data
  },

  create: async (body: CreateCourseRequest) => {
    const { data } = await apiClient.post<CourseResponse>('/courses', body)
    return data
  },

  get: async (courseId: string) => {
    const { data } = await apiClient.get<CourseResponse>(`/courses/${id(courseId)}`)
    return data
  },

  update: async (courseId: string, body: UpdateCourseRequest) => {
    const { data } = await apiClient.put<CourseResponse>(
      `/courses/${id(courseId)}`,
      body
    )
    return data
  },

  archive: async (courseId: string) => {
    const { data } = await apiClient.delete<{ message: string }>(
      `/courses/${id(courseId)}`
    )
    return data
  },

  // ── Course components ────────────────────────────────────────────

  listObjectives: async (courseId: string) => {
    const { data } = await apiClient.get<CourseObjectiveResponse[]>(
      `/courses/${id(courseId)}/objectives`
    )
    return data
  },

  listLessons: async (courseId: string) => {
    const { data } = await apiClient.get<CourseLessonResponse[]>(
      `/courses/${id(courseId)}/lessons`
    )
    return data
  },

  listAssessments: async (courseId: string) => {
    const { data } = await apiClient.get<CourseAssessmentResponse[]>(
      `/courses/${id(courseId)}/assessments`
    )
    return data
  },

  // ── Drafts ───────────────────────────────────────────────────────

  createDraft: async (courseId: string, body: CreateDraftRequest) => {
    const { data } = await apiClient.post<DraftResponse>(
      `/courses/${id(courseId)}/drafts`,
      body
    )
    return data
  },

  getDraft: async (draftId: string) => {
    const { data } = await apiClient.get<DraftResponse>(
      `/courses/drafts/${encodePathId(draftId)}`
    )
    return data
  },

  advanceDraft: async (
    draftId: string,
    body?: DraftAdvanceRequest
  ) => {
    const { data } = await apiClient.post<{
      draft: DraftResponse
      next_stage: string | null
      stage: string
    }>(`/courses/drafts/${encodePathId(draftId)}/advance`, body ?? {})
    return data
  },

  generateStage: async (
    draftId: string,
    body?: DraftGenerateRequest
  ): Promise<DraftGenerateResponse> => {
    const { data } = await apiClient.post<DraftGenerateResponse>(
      `/courses/drafts/${encodePathId(draftId)}/generate`,
      body ?? {}
    )
    return data
  },

  approveDraft: async (draftId: string, body: DraftApproveRequest) => {
    const { data } = await apiClient.post<{
      message: string
      draft: DraftResponse
      alignment_report?: Record<string, unknown>
    }>(`/courses/drafts/${encodePathId(draftId)}/approve`, body)
    return data
  },

  abandonDraft: async (draftId: string) => {
    const { data } = await apiClient.post<{ message: string }>(
      `/courses/drafts/${encodePathId(draftId)}/abandon`
    )
    return data
  },

  // ── Alignment ────────────────────────────────────────────────────

  getAlignment: async (courseId: string) => {
    const { data } = await apiClient.get<AlignmentReportResponse>(
      `/courses/${id(courseId)}/alignment`
    )
    return data
  },

  // ── Export ───────────────────────────────────────────────────────

  export: async (courseId: string, body: ExportRequest) => {
    const { data } = await apiClient.post(`/courses/${id(courseId)}/export`, body, {
      responseType: 'blob',
    })
    return data
  },

  // ── Enrollments ──────────────────────────────────────────────────

  enroll: async (courseId: string, body: EnrollRequest) => {
    const { data } = await apiClient.post<CourseEnrollmentResponse>(
      `/courses/${id(courseId)}/enroll`,
      body
    )
    return data
  },

  listEnrollments: async (courseId: string) => {
    const { data } = await apiClient.get<CourseEnrollmentResponse[]>(
      `/courses/${id(courseId)}/enrollments`
    )
    return data
  },

  // ── Helpers ──────────────────────────────────────────────────────

  pipelineSteps: () => COURSE_PIPELINE_STEPS,
}
