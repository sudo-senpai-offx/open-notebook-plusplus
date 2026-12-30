import apiClient from './client'

export interface StudyDashboard {
  /// Cards due for review now (state in new/learning/relearning OR next_review_date <= now)
  due: number
  /// Cards never reviewed (state = "new")
  new: number
  /// Cards reviewed today (state != "new" AND updated_at is today)
  reviewed_today: number
  /// Cards that have been reviewed at least once (state != "new")
  streak_days: number
}

export const studyApi = {
  dashboard: async (): Promise<StudyDashboard> => {
    const response = await apiClient.get<StudyDashboard>('/study/dashboard')
    return response.data
  },
}
