// Voice pack types (voice-packs page).
// NOTE: TTS synthesis itself is gateway-blocked (PseudoMedusa binary not built).
// This page manages voice pack metadata only.

export interface VoicePackResponse {
  id: string
  name: string
  description: string
  voice_id: string
  language: string
  gender: string
  sample_text: string
  created_at: string
  updated_at: string
}

export interface CreateVoicePackRequest {
  name: string
  description?: string
  voice_id: string
  language?: string
  gender?: string
  sample_text?: string
}

export interface UpdateVoicePackRequest {
  name?: string
  description?: string
  voice_id?: string
  language?: string
  gender?: string
  sample_text?: string
}

export interface ListVoicePacksQuery {
  language?: string
  gender?: string
}
