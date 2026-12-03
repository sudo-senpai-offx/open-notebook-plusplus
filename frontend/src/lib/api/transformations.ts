import apiClient from './client'
import {
  Transformation,
  CreateTransformationRequest,
  UpdateTransformationRequest,
  ExecuteTransformationRequest,
  ExecuteTransformationResponse,
  DefaultPrompt,
  BuiltInPrompt,
  TransformationChainRequest,
  TransformationChainResponse,
  TransformationRunResponse,
} from '@/lib/types/transformations'

export const transformationsApi = {
  list: async () => {
    const response = await apiClient.get<Transformation[]>('/transformations')
    return response.data
  },

  get: async (id: string) => {
    const response = await apiClient.get<Transformation>(`/transformations/${id}`)
    return response.data
  },

  create: async (data: CreateTransformationRequest) => {
    const response = await apiClient.post<Transformation>('/transformations', data)
    return response.data
  },

  update: async (id: string, data: UpdateTransformationRequest) => {
    const response = await apiClient.put<Transformation>(`/transformations/${id}`, data)
    return response.data
  },

  delete: async (id: string) => {
    await apiClient.delete(`/transformations/${id}`)
  },

  execute: async (data: ExecuteTransformationRequest) => {
    const response = await apiClient.post<ExecuteTransformationResponse>('/transformations/execute', data)
    return response.data
  },

  executeChain: async (data: TransformationChainRequest) => {
    const response = await apiClient.post<TransformationChainResponse>('/transformations/execute-chain', data)
    return response.data
  },

  listRuns: async (limit = 50) => {
    const response = await apiClient.get<TransformationRunResponse[]>(`/transformations/runs?limit=${limit}`)
    return response.data
  },

  getDefaultPrompt: async () => {
    const response = await apiClient.get<DefaultPrompt>('/transformations/default-prompt')
    return response.data
  },

  updateDefaultPrompt: async (prompt: { transformation_instructions: string }) => {
    const response = await apiClient.put<DefaultPrompt>('/transformations/default-prompt', prompt)
    return response.data
  },

  listBuiltIn: async () => {
    const response = await apiClient.get<BuiltInPrompt[]>('/transformations/built-in')
    return response.data
  },

  installBuiltIn: async (key: string) => {
    const response = await apiClient.post<Transformation>(`/transformations/built-in/${key}`)
    return response.data
  },
}