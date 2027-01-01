import apiClient from './client'
import type {
  CourseResponse,
  CreateCourseRequest,
  UpdateCourseRequest,
  ListCoursesQuery,
  CourseModuleResponse,
  CreateCourseModuleRequest,
  UpdateCourseModuleRequest,
  CourseLessonResponse,
  CreateCourseLessonRequest,
  UpdateCourseLessonRequest,
  GenerateCourseRequest,
  GenerateCourseResponse,
} from '@/lib/types/course'

export const courseApi = {
  list: async (params?: ListCoursesQuery): Promise<CourseResponse[]> => {
    const searchParams = new URLSearchParams()
    if (params?.notebook_id) searchParams.set('notebook_id', params.notebook_id)
    if (params?.status) searchParams.set('status', params.status)
    const response = await apiClient.get<CourseResponse[]>(
      `/api/courses?${searchParams.toString()}`
    )
    return response.data
  },

  create: async (data: CreateCourseRequest): Promise<CourseResponse> => {
    const response = await apiClient.post<CourseResponse>('/api/courses', data)
    return response.data
  },

  get: async (id: string): Promise<CourseResponse> => {
    const response = await apiClient.get<CourseResponse>(`/api/courses/${id}`)
    return response.data
  },

  update: async (id: string, data: UpdateCourseRequest): Promise<CourseResponse> => {
    const response = await apiClient.put<CourseResponse>(`/api/courses/${id}`, data)
    return response.data
  },

  remove: async (id: string): Promise<{ deleted: boolean }> => {
    const response = await apiClient.delete<{ deleted: boolean }>(
      `/api/courses/${id}`
    )
    return response.data
  },

  // ── Modules ──────────────────────────────────────────────────────────

  listModules: async (course_id: string): Promise<CourseModuleResponse[]> => {
    const response = await apiClient.get<CourseModuleResponse[]>(
      `/api/courses/${course_id}/modules`
    )
    return response.data
  },

  createModule: async (
    course_id: string,
    data: CreateCourseModuleRequest
  ): Promise<CourseModuleResponse> => {
    const response = await apiClient.post<CourseModuleResponse>(
      `/api/courses/${course_id}/modules`,
      data
    )
    return response.data
  },

  getModule: async (id: string): Promise<CourseModuleResponse> => {
    const response = await apiClient.get<CourseModuleResponse>(
      `/api/courses/modules/${id}`
    )
    return response.data
  },

  updateModule: async (
    id: string,
    data: UpdateCourseModuleRequest
  ): Promise<CourseModuleResponse> => {
    const response = await apiClient.put<CourseModuleResponse>(
      `/api/courses/modules/${id}`,
      data
    )
    return response.data
  },

  removeModule: async (id: string): Promise<{ deleted: boolean }> => {
    const response = await apiClient.delete<{ deleted: boolean }>(
      `/api/courses/modules/${id}`
    )
    return response.data
  },

  // ── Lessons ──────────────────────────────────────────────────────────

  listLessons: async (module_id: string): Promise<CourseLessonResponse[]> => {
    const response = await apiClient.get<CourseLessonResponse[]>(
      `/api/courses/modules/${module_id}/lessons`
    )
    return response.data
  },

  createLesson: async (
    module_id: string,
    data: CreateCourseLessonRequest
  ): Promise<CourseLessonResponse> => {
    const response = await apiClient.post<CourseLessonResponse>(
      `/api/courses/modules/${module_id}/lessons`,
      data
    )
    return response.data
  },

  getLesson: async (id: string): Promise<CourseLessonResponse> => {
    const response = await apiClient.get<CourseLessonResponse>(
      `/api/courses/lessons/${id}`
    )
    return response.data
  },

  updateLesson: async (
    id: string,
    data: UpdateCourseLessonRequest
  ): Promise<CourseLessonResponse> => {
    const response = await apiClient.put<CourseLessonResponse>(
      `/api/courses/lessons/${id}`,
      data
    )
    return response.data
  },

  removeLesson: async (id: string): Promise<{ deleted: boolean }> => {
    const response = await apiClient.delete<{ deleted: boolean }>(
      `/api/courses/lessons/${id}`
    )
    return response.data
  },

  // ── Generate ─────────────────────────────────────────────────────────

  generate: async (
    data: GenerateCourseRequest
  ): Promise<GenerateCourseResponse> => {
    const response = await apiClient.post<GenerateCourseResponse>(
      '/api/courses/generate',
      data,
      { timeout: 180_000 }
    )
    return response.data
  },
}
