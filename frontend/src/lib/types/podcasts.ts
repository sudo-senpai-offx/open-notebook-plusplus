export interface Podcast {
  id: string
  notebook_id: string | null
  title: string
  description: string
  created_at: string
  updated_at: string
  episode_count: number
}

export interface Episode {
  id: string
  podcast_id: string
  title: string
  transcript: string
  episode_profile_id: string | null
  outline: string | null
  status: string
  created_at: string
  updated_at: string
}

export interface CreatePodcastRequest {
  title: string
  description?: string
  notebook_id?: string
}

export interface UpdatePodcastRequest {
  title?: string
  description?: string
  notebook_id?: string
}

export interface CreateEpisodeRequest {
  title: string
  transcript?: string
  episode_profile_id?: string
  outline?: string
}

export interface UpdateEpisodeRequest {
  title?: string
  transcript?: string
  episode_profile_id?: string
  outline?: string
  status?: string
}
