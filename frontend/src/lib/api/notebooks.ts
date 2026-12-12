import apiClient from './client'
import {
  NotebookResponse,
  RecentlyViewedResponse,
  CreateNotebookRequest,
  UpdateNotebookRequest,
  NotebookDeletePreview,
  NotebookDeleteResponse,
  SourceLinkResponse,
  SourceLinkListResponse,
  SourceLinkCreateRequest,
  LinkedSourcesInNotebookResponse,
  SourceContextLevelList,
  GraphResponse,
  SaveChatMessageAsNoteRequest,
  NotebookTemplateResponse,
  NotebookTemplateCreate,
  ApplyTemplateRequest,
  NotebookVersionResponse,
  CreateVersionSnapshotRequest,
  RestoreVersionRequest,
  SearchHistoryListResponse,
  AskHistoryListResponse,
} from '@/lib/types/api'

export const notebooksApi = {
  list: async (params?: { archived?: boolean; order_by?: string }) => {
    const response = await apiClient.get<NotebookResponse[]>('/notebooks', { params })
    return response.data
  },

  recentlyViewed: async (limit: number = 12) => {
    const response = await apiClient.get<RecentlyViewedResponse[]>('/recently-viewed', {
      params: { limit },
    })
    return response.data
  },

  get: async (id: string) => {
    const response = await apiClient.get<NotebookResponse>(`/notebooks/${id}`)
    return response.data
  },

  create: async (data: CreateNotebookRequest) => {
    const response = await apiClient.post<NotebookResponse>('/notebooks', data)
    return response.data
  },

  update: async (id: string, data: UpdateNotebookRequest) => {
    const response = await apiClient.put<NotebookResponse>(`/notebooks/${id}`, data)
    return response.data
  },

  deletePreview: async (id: string) => {
    const response = await apiClient.get<NotebookDeletePreview>(
      `/notebooks/${id}/delete-preview`
    )
    return response.data
  },

  delete: async (id: string, deleteExclusiveSources: boolean = false) => {
    const response = await apiClient.delete<NotebookDeleteResponse>(`/notebooks/${id}`, {
      params: { delete_exclusive_sources: deleteExclusiveSources },
    })
    return response.data
  },

  addSource: async (notebookId: string, sourceId: string) => {
    const response = await apiClient.post(`/notebooks/${notebookId}/sources/${sourceId}`)
    return response.data
  },

  removeSource: async (notebookId: string, sourceId: string) => {
    const response = await apiClient.delete(`/notebooks/${notebookId}/sources/${sourceId}`)
    return response.data
  },

  // ── Source Link API (P0-2: Cross-Notebook Source Linking) ──
  listSourceNotebookLinks: async (sourceId: string) => {
    const response = await apiClient.get<SourceLinkListResponse>(
      `/sources/${sourceId}/notebook-links`
    )
    return response.data
  },

  listNotebookSourceLinks: async (notebookId: string) => {
    const response = await apiClient.get<SourceLinkListResponse>(
      `/notebooks/${notebookId}/source-links`
    )
    return response.data
  },

  addSourceToNotebookLink: async (sourceId: string, notebookId: string) => {
    const response = await apiClient.post<SourceLinkResponse>(
      `/sources/${sourceId}/notebook-links`,
      { source_id: sourceId, notebook_id: notebookId }
    )
    return response.data
  },

  removeSourceFromNotebookLink: async (sourceId: string, notebookId: string) => {
    const response = await apiClient.delete(
      `/sources/${sourceId}/notebook-links/${notebookId}`
    )
    return response.data
  },

  listLinkedSourcesInNotebook: async (notebookId: string) => {
    const response = await apiClient.get<LinkedSourcesInNotebookResponse>(
      `/notebooks/${notebookId}/linked-sources`
    )
    return response.data
  },

  listNotebookContextLevels: async (notebookId: string) => {
    const response = await apiClient.get<SourceContextLevelList>(
      `/notebooks/${notebookId}/context-levels`
    )
    return response.data
  },

  // ── Notebook Graph API (P0-1: Graph Visualization) ──
  getNotebookGraph: async (notebookId: string) => {
    const response = await apiClient.get<GraphResponse>(
      `/notebooks/${notebookId}/graph`
    )
    return response.data
  },

  // ── Save Chat Message as Note (P0-3) ──
  saveChatMessageAsNote: async (messageId: string, data: SaveChatMessageAsNoteRequest) => {
    const response = await apiClient.post(
      `/chat/messages/${messageId}/save-as-note`,
      data
    )
    return response.data
  },

  // ── Notebook Templates API (P2-2) ──
  listTemplates: async () => {
    const response = await apiClient.get<NotebookTemplateResponse[]>('/notebooks/templates')
    return response.data
  },

  createTemplate: async (data: NotebookTemplateCreate) => {
    const response = await apiClient.post<NotebookTemplateResponse>('/notebooks/templates', data)
    return response.data
  },

  getTemplate: async (templateId: string) => {
    const response = await apiClient.get<NotebookTemplateResponse>(`/notebooks/templates/${templateId}`)
    return response.data
  },

  updateTemplate: async (templateId: string, data: Partial<NotebookTemplateCreate>) => {
    const response = await apiClient.put<NotebookTemplateResponse>(`/notebooks/templates/${templateId}`, data)
    return response.data
  },

  deleteTemplate: async (templateId: string) => {
    const response = await apiClient.delete(`/notebooks/templates/${templateId}`)
    return response.data
  },

  applyTemplate: async (data: ApplyTemplateRequest) => {
    const response = await apiClient.post<{ notebook_id: string; name: string }>('/notebooks/templates/apply', data)
    return response.data
  },

  // ── Notebook Version History API (P2-1) ──
  listNotebookVersions: async (notebookId: string) => {
    const response = await apiClient.get<NotebookVersionResponse[]>(`/notebooks/${notebookId}/versions`)
    return response.data
  },

  getNotebookVersion: async (notebookId: string, version: number) => {
    const response = await apiClient.get<NotebookVersionResponse>(`/notebooks/${notebookId}/versions/${version}`)
    return response.data
  },

  createVersionSnapshot: async (data: CreateVersionSnapshotRequest) => {
    const response = await apiClient.post<NotebookVersionResponse>('/notebooks/versions/snapshot', data)
    return response.data
  },

  restoreNotebookVersion: async (data: RestoreVersionRequest) => {
    const response = await apiClient.post<{ notebook_id: string; restored_version: number }>('/notebooks/versions/restore', data)
    return response.data
  },

  // ── Search & Ask History API (P1-1: Notebook-Scoped History) ──
  listSearchHistory: async (params?: {
    notebook_id?: string
    limit?: number
  }) => {
    const response = await apiClient.get<SearchHistoryListResponse>(
      '/search/history',
      { params }
    )
    return response.data
  },

  listAskHistory: async (params?: {
    notebook_id?: string
    limit?: number
  }) => {
    const response = await apiClient.get<AskHistoryListResponse>(
      '/ask/history',
      { params }
    )
    return response.data
  },
}
