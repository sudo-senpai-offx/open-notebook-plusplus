import apiClient from './client'
import {
  SettingsResponse,
  SettingsUpdate,
  DeepSeekSessionStatus,
  DeepSeekConfigureRequest,
  DeepSeekConfigureResponse,
  DeepSeekRefreshResponse,
  DeepSeekAvailableResponse,
  DeepSeekChatRequest,
  DeepSeekChatResponse,
  TTSRequest,
  TTSResponse,
  STTResponse,
  VoiceList,
  SupportedLanguages,
  PreprocessRequest,
  PreprocessResponse,
  PreprocessGroups,
  PromptInfo,
  PromptRenderResponse,
  GoogleAIModeRequest,
  GoogleAIModeResponse,
  DuckAIRequest,
  DuckAIResponse,
  BrowserAIStatus,
  FlashcardGenerateRequest,
  FlashcardGenerateResponse,
  PodcastScriptRequest,
  PodcastScriptResponse,
  TranscriptPostProcessRequest,
  TranscriptPostProcessResponse,
  AssessmentCreate,
  AssessmentResponse,
  SpiderwebMetricsResponse,
  TimetableBlockCreate,
  TimetableBlockResponse,
  BurnoutCheckResponse,
  DynamicCourseCreate,
  DynamicCourseResponse,
  EditMessageRequest,
  EditMessageResponse,
  ProcessingFlagsResponse,
  SessionStatusResponse,
  QuotaStatusResponse,
  ChatBuildContextRequest,
  ChatBuildContextResponse,
  ChatEditMessageRequest,
  ChatEditMessageResponse,
  DynamicCourseRequest,
  SyncConflictsResponse,
  SyncOptoutResponse,
  SyncResolveResponse,
  SyncUpdateOptoutResponse,
  SyncAutoSyncResponse,
} from '@/lib/types/api'

import type {
  FormatInfo,
  SyntheticDataRequest,
  SyntheticDataResponse,
  TrainingRun,
} from '@/lib/types/training'

export const settingsApi = {
  get: async () => {
    const response = await apiClient.get<SettingsResponse>('/settings')
    return response.data
  },

  update: async (data: Partial<SettingsUpdate>) => {
    const response = await apiClient.put<SettingsResponse>('/settings', data)
    return response.data
  },
}

export const sessionApi = {
  getStatus: async () => {
    const response = await apiClient.get<SessionStatusResponse>('/session')
    return response.data
  },
  refresh: async () => {
    const response = await apiClient.post('/session/refresh')
    return response.data
  },
}

export const quotaApi = {
  getStatus: async () => {
    const response = await apiClient.get<QuotaStatusResponse>('/services/quota')
    return response.data
  },
}

export const deepseekApi = {
  getStatus: async () => {
    const response = await apiClient.get<DeepSeekSessionStatus>('/chat/deepseek-web/session')
    return response.data
  },

  configure: async (data: DeepSeekConfigureRequest) => {
    const response = await apiClient.post<DeepSeekConfigureResponse>(
      '/chat/deepseek-web/session/configure',
      data
    )
    return response.data
  },

  refresh: async () => {
    const response = await apiClient.post<DeepSeekRefreshResponse>(
      '/chat/deepseek-web/session/refresh'
    )
    return response.data
  },

  available: async () => {
    const response = await apiClient.get<DeepSeekAvailableResponse>(
      '/chat/deepseek-web/available'
    )
    return response.data
  },

  chat: async (data: DeepSeekChatRequest) => {
    const response = await apiClient.post<DeepSeekChatResponse>(
      '/chat/deepseek-web',
      data
    )
    return response.data
  },
}

export const processingFlags = {
  get: async () => {
    const response = await apiClient.get<ProcessingFlagsResponse>(
      '/processing-flags'
    )
    return response.data
  },

  update: async (data: {
    allow_local_processing?: boolean
    deepseek_pc_url?: string | null
    google_ai_mode_url?: string | null
    lightpanda_cdp_url?: string | null
    gemini_api_key?: string | null
    duck_ai_url?: string | null
    duck_ai_default_model?: string | null
    ollama_url?: string | null
    ollama_default_model?: string | null
    session_cloud_local_switching?: boolean
    session_auto_compaction_threshold?: number
    session_auto_compaction_hard_limit?: number
    session_high_priority_timeout_days?: number
    session_lazy_load_enabled?: boolean
    preprocess_documents?: boolean
    preprocess_audio?: boolean
    preprocess_image?: boolean
    preprocess_video?: boolean
    preprocess_force_enabled?: boolean
    sync_dir?: string | null
    sync_token?: string | null
    sync_paired_devices?: string[]
    sync_auto_sync?: boolean
    sync_userspace_only?: boolean
    sync_notebooks?: boolean
    sync_sessions?: boolean
    sync_analytics_enabled?: boolean
    sync_last_sync_at?: string | null
    sync_conflict_resolution?: string
  }) => {
    const response = await apiClient.put<ProcessingFlagsResponse>(
      '/processing-flags',
      data
    )
    return response.data
  },
}

export const ollamaApi = {
  listModels: async () => {
    const response = await apiClient.get<{ models: Array<{ name: string; size: number; digest: string; modified_at: string }> }>(
      '/ollama/models'
    )
    return response.data
  },

  listLoaded: async () => {
    const response = await apiClient.get<{ models: Array<{ name: string }> }>(
      '/ollama/loaded'
    )
    return response.data
  },

  pullModel: async (model: string) => {
    const response = await apiClient.post<{ status: string; model: string }>(
      '/ollama/pull',
      { model }
    )
    return response.data
  },

  unloadModel: async (model?: string) => {
    const response = await apiClient.post<{ status: string; model?: string }>(
      '/ollama/unload',
      { model }
    )
    return response.data
  },

  unloadAll: async () => {
    const response = await apiClient.post<{ status: string }>(
      '/ollama/unload-all',
      {}
    )
    return response.data
  },

  setKeepAlive: async (model?: string, duration: string = '0s') => {
    const response = await apiClient.post<{ status: string; model?: string; duration: string }>(
      '/ollama/keep-alive',
      { model, duration }
    )
    return response.data
  },

  ensureLoaded: async (model?: string, auto_pull: boolean = true) => {
    const response = await apiClient.post<{ status: string; model: string }>(
      '/ollama/ensure-loaded',
      { model, auto_pull }
    )
    return response.data
  },

  embed: async (model: string, input: string) => {
    const response = await apiClient.post<{ embeddings: number[][] }>(
      '/ollama/embed',
      { model, input }
    )
    return response.data
  },
}

export const processingFlagsApi = {
  get: async () => {
    const response = await apiClient.get<ProcessingFlagsResponse>(
      '/processing-flags'
    )
    return response.data
  },

  setLimit: async (provider: string, limit: number, reset_at?: string) => {
    const response = await apiClient.put<{ ok: boolean; provider: string; limit: number }>(
      `/services/quota/${provider}`,
      { provider, limit, reset_at }
    )
    return response.data
  },
}

export const chatApi = {
  buildContext: async (data: ChatBuildContextRequest) => {
    const response = await apiClient.post<ChatBuildContextResponse>(
      '/chat/build-context',
      data
    )
    return response.data
  },

  editMessage: async (sessionId: string, messageId: string, data: ChatEditMessageRequest) => {
    const response = await apiClient.post<ChatEditMessageResponse>(
      `/chat/${sessionId}/messages/${messageId}/edit`,
      data
    )
    return response.data
  },
}

export const dynamicCourseApi = {
  create: async (data: DynamicCourseCreate) => {
    const response = await apiClient.post<DynamicCourseResponse>(
      '/deepseek-sessions/dynamic-course',
      data
    )
    return response.data
  },
}

export const syncApi = {
  getConflicts: async () => {
    const response = await apiClient.get<SyncConflictsResponse>('/sync/conflicts')
    return response.data.conflicts
  },

  getOptout: async () => {
    const response = await apiClient.get<SyncOptoutResponse>('/sync/optout')
    return response.data
  },

  resolveConflict: async (resolution: string, recordId?: string) => {
    const response = await apiClient.post<SyncResolveResponse>(
      `/sync/conflicts/${recordId ?? 'unknown'}/resolve`,
      { resolution }
    )
    return response.data
  },

  updateOptout: async (collections: string[], recordIds: string[]) => {
    const response = await apiClient.post<SyncUpdateOptoutResponse>(
      '/sync/optout',
      { collections, record_ids: recordIds }
    )
    return { collections, record_ids: recordIds }
  },

  autoSync: async () => {
    const response = await apiClient.post<SyncAutoSyncResponse>('/sync/auto-sync')
    return response.data
  },

  export: async (device: string) => {
    const response = await apiClient.post<{ notes_updated: number; cards_updated: number }>(
      '/sync/export',
      { device }
    )
    return response.data
  },

  import: async () => {
    const response = await apiClient.post<{ notes_updated: number; cards_updated: number }>(
      '/sync/import',
      {}
    )
    return response.data
  },
}

export const ttsSttApi = {
  synthesize: async (data: TTSRequest) => {
    const response = await apiClient.post<TTSResponse>('/tts/synthesize', data)
    return response.data
  },

  voices: async () => {
    const response = await apiClient.get<VoiceList>('/tts/voices')
    return response.data
  },

  sttStatus: async () => {
    const response = await apiClient.get<STTResponse>('/tts/status')
    return response.data
  },

  ttsStatus: async () => {
    const response = await apiClient.get<TTSResponse>('/tts/status')
    return response.data
  },

  languages: async () => {
    const response = await apiClient.get<SupportedLanguages>('/stt/languages')
    return response.data
  },
}

export const preprocessorApi = {
  groups: async () => {
    const response = await apiClient.get<PreprocessGroups>(
      '/preprocess/groups'
    )
    return response.data
  },
}

export const browserAiApi = {
  status: async () => {
    const response = await apiClient.get<BrowserAIStatus>(
      '/browser-ai/status'
    )
    return response.data
  },
}

export const flashcardApi = {
  generate: async (data: FlashcardGenerateRequest) => {
    const response = await apiClient.post<FlashcardGenerateResponse>(
      '/flashcards/generate',
      data
    )
    return response.data
  },
}

export const podcastApi = {
  generateScript: async (data: PodcastScriptRequest) => {
    const response = await apiClient.post<PodcastScriptResponse>(
      '/podcasts/script',
      data
    )
    return response.data
  },
}

export const trainingApi = {
  generateSyntheticData: async (
    data: SyntheticDataRequest,
  ): Promise<SyntheticDataResponse> => {
    const response = await apiClient.post<SyntheticDataResponse>(
      '/training/synthetic-data',
      data,
      { timeout: 180_000 },
    )
    return response.data
  },
  formats: async (): Promise<FormatInfo[]> => {
    const response = await apiClient.get<FormatInfo[]>('/training/formats')
    return response.data
  },
  listRuns: async (): Promise<TrainingRun[]> => {
    const response = await apiClient.get<TrainingRun[]>('/training/runs')
    return response.data
  },
}

export const assessmentApi = {
  create: async (data: AssessmentCreate) => {
    const response = await apiClient.post<AssessmentResponse>(
      '/assessments',
      data
    )
    return response.data
  },

  list: async (params?: { notebook_id?: string; field?: string; limit?: number }) => {
    const searchParams = new URLSearchParams()
    if (params?.notebook_id) searchParams.set('notebook_id', params.notebook_id)
    if (params?.field) searchParams.set('field', params.field)
    if (params?.limit) searchParams.set('limit', String(params.limit))
    const response = await apiClient.get<AssessmentResponse[]>(
      `/assessments?${searchParams.toString()}`
    )
    return response.data
  },

  spiderweb: async () => {
    const response = await apiClient.get<SpiderwebMetricsResponse>(
      '/assessments/spiderweb'
    )
    return response.data
  },
}

export const timetableApi = {
  create: async (data: TimetableBlockCreate) => {
    const response = await apiClient.post<TimetableBlockResponse>(
      '/timetable',
      data
    )
    return response.data
  },

  list: async (params?: { date?: string; notebook_id?: string }) => {
    const searchParams = new URLSearchParams()
    if (params?.date) searchParams.set('date', params.date)
    if (params?.notebook_id) searchParams.set('notebook_id', params.notebook_id)
    const response = await apiClient.get<TimetableBlockResponse[]>(
      `/timetable?${searchParams.toString()}`
    )
    return response.data
  },

  burnoutCheck: async (date: string | number) => {
    const response = await apiClient.get<BurnoutCheckResponse>(
      `/timetable/burnout-check?date=${date}`
    )
    return response.data
  },

  update: async (id: string, data: Partial<TimetableBlockCreate>) => {
    const response = await apiClient.put<TimetableBlockResponse>(
      `/timetable/${id}`,
      data
    )
    return response.data
  },

  remove: async (id: string) => {
    const response = await apiClient.delete<{ deleted: boolean }>(
      `/timetable/${id}`
    )
    return response.data
  },
}
