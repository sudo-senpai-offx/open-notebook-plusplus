import apiClient from './client'
import { isFeatureEnabled } from '@/lib/features'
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

const COURSES_GATE_ERROR =
  'This feature requires PseudoMedusa integration and is disabled in this build.'

const requireCourses = (): never => {
  throw new Error(COURSES_GATE_ERROR)
}

const coursesEnabled = (): boolean => isFeatureEnabled('courses')

export const courseApi = {
  // ── Courses ──────────────────────────────────────────────────────

  list: async (params?: { status?: string; notebookId?: string }) => {
    if (!coursesEnabled()) return []
    const search = new URLSearchParams()
    if (params?.status) search.set('status', params.status)
    if (params?.notebookId) search.set('notebook_id', params.notebookId)
    const qs = search.toString() ? `?${search.toString()}` : ''
    const { data } = await apiClient.get<CourseResponse[]>(`/courses${qs}`)
    return data
  },

  create: async (body: CreateCourseRequest) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.post<CourseResponse>('/courses', body)
    return data
  },

  get: async (courseId: string) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.get<CourseResponse>(`/courses/${id(courseId)}`)
    return data
  },

  update: async (courseId: string, body: UpdateCourseRequest) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.put<CourseResponse>(
      `/courses/${id(courseId)}`,
      body
    )
    return data
  },

  archive: async (courseId: string) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.delete<{ message: string }>(
      `/courses/${id(courseId)}`
    )
    return data
  },

  // ── Course components ────────────────────────────────────────────

  listObjectives: async (courseId: string) => {
    if (!coursesEnabled()) return []
    const { data } = await apiClient.get<CourseObjectiveResponse[]>(
      `/courses/${id(courseId)}/objectives`
    )
    return data
  },

  listLessons: async (courseId: string) => {
    if (!coursesEnabled()) return []
    const { data } = await apiClient.get<CourseLessonResponse[]>(
      `/courses/${id(courseId)}/lessons`
    )
    return data
  },

  listAssessments: async (courseId: string) => {
    if (!coursesEnabled()) return []
    const { data } = await apiClient.get<CourseAssessmentResponse[]>(
      `/courses/${id(courseId)}/assessments`
    )
    return data
  },

  // ── Drafts ───────────────────────────────────────────────────────

  createDraft: async (courseId: string, body: CreateDraftRequest) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.post<DraftResponse>(
      `/courses/${id(courseId)}/drafts`,
      body
    )
    return data
  },

  getDraft: async (draftId: string) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.get<DraftResponse>(
      `/courses/drafts/${encodePathId(draftId)}`
    )
    return data
  },

  advanceDraft: async (
    draftId: string,
    body?: DraftAdvanceRequest
  ) => {
    if (!coursesEnabled()) requireCourses()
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
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.post<DraftGenerateResponse>(
      `/courses/drafts/${encodePathId(draftId)}/generate`,
      body ?? {}
    )
    return data
  },

  approveDraft: async (draftId: string, body: DraftApproveRequest) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.post<{
      message: string
      draft: DraftResponse
      alignment_report?: Record<string, unknown>
    }>(`/courses/drafts/${encodePathId(draftId)}/approve`, body)
    return data
  },

  abandonDraft: async (draftId: string) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.post<{ message: string }>(
      `/courses/drafts/${encodePathId(draftId)}/abandon`
    )
    return data
  },

  // ── Alignment ────────────────────────────────────────────────────

  getAlignment: async (courseId: string) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.get<AlignmentReportResponse>(
      `/courses/${id(courseId)}/alignment`
    )
    return data
  },

  // ── Export ───────────────────────────────────────────────────────

  export: async (courseId: string, body: ExportRequest) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.post(`/courses/${id(courseId)}/export`, body, {
      responseType: 'blob',
    })
    return data
  },

  // ── Enrollments ──────────────────────────────────────────────────

  enroll: async (courseId: string, body: EnrollRequest) => {
    if (!coursesEnabled()) requireCourses()
    const { data } = await apiClient.post<CourseEnrollmentResponse>(
      `/courses/${id(courseId)}/enroll`,
      body
    )
    return data
  },

  listEnrollments: async (courseId: string) => {
    if (!coursesEnabled()) return []
    const { data } = await apiClient.get<CourseEnrollmentResponse[]>(
      `/courses/${id(courseId)}/enrollments`
    )
    return data
  },

  // ── Helpers ──────────────────────────────────────────────────────

  pipelineSteps: () => COURSE_PIPELINE_STEPS,
}
