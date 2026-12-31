export interface StorytellingSession {
  id: string
  title: string
  seed_prompt: string
  notebook_id: string | null
  created_at: string
  updated_at: string
  beat_count: number
}

export interface StorytellingBeat {
  id: string
  session_id: string
  parent_beat_id: string | null
  ordinal: number
  content: string
  choice_text: string | null
  created_at: string
  updated_at: string
}

export interface CreateStorytellingSessionRequest {
  title: string
  seed_prompt: string
  notebook_id?: string
}

export interface UpdateStorytellingSessionRequest {
  title?: string
  seed_prompt?: string
  notebook_id?: string
}

export interface CreateStorytellingBeatRequest {
  parent_beat_id?: string
  ordinal?: number
  content: string
  choice_text?: string
}

export interface UpdateStorytellingBeatRequest {
  parent_beat_id?: string | null
  ordinal?: number
  content?: string
  choice_text?: string | null
}

export interface StorytellingTreeResponse {
  session: StorytellingSession
  beats: StorytellingBeat[]
}
