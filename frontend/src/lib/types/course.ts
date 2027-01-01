// Course types (9a/9b) — AI-curated course-as-a-notebook.

export interface CourseResponse {
  id: string
  notebook_id: string | null
  title: string
  description: string
  status: string
  created_at: string
  updated_at: string
}

export interface CreateCourseRequest {
  notebook_id?: string | null
  title: string
  description?: string
  status?: string
}

export interface UpdateCourseRequest {
  title?: string
  description?: string
  status?: string
}

export interface ListCoursesQuery {
  notebook_id?: string
  status?: string
}

export interface CourseModuleResponse {
  id: string
  course_id: string
  title: string
  description: string
  ordinal: number
  created_at: string
  updated_at: string
}

export interface CreateCourseModuleRequest {
  title: string
  description?: string
  ordinal?: number
}

export interface UpdateCourseModuleRequest {
  title?: string
  description?: string
  ordinal?: number
}

export interface CourseLessonResponse {
  id: string
  module_id: string
  title: string
  content: string
  source_ids: string[]
  ordinal: number
  created_at: string
  updated_at: string
}

export interface CreateCourseLessonRequest {
  title: string
  content?: string
  source_ids?: string[]
  ordinal?: number
}

export interface UpdateCourseLessonRequest {
  title?: string
  content?: string
  source_ids?: string[]
  ordinal?: number
}

export interface GenerateCourseRequest {
  notebook_id: string
  title?: string
  topic?: string
  prior_knowledge?: string
}

export interface GenerateCourseResponse {
  course_id: string
  modules_created: number
  lessons_created: number
}
