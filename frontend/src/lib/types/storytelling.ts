/**
 * Regulated Storytelling types (Commit 15).
 *
 * Mirrors the /api/storytelling/sessions router (Commit 14 backend) which
 * implements a controlled "spine + divert/jump + reconvergence" narrative
 * engine running through the regulated provider pipeline.
 */

export type StoryTone = 'educational' | 'dramatic' | 'investigative' | 'sci-fi'

export type StoryBeatType = 'spine' | 'divert' | 'reconverge' | 'jump'

export type StorySessionStatus = 'active' | 'completed' | 'archived'

export interface CanonAnchor {
  anchor_id: string
  index: number
  title: string
  summary: string
  required_facts: string[]
}

export interface BeatChoice {
  choice_id: string
  label: string
  intent: 'advance' | 'divert'
}

export interface BeatTelemetry {
  provider_used?: string | null
  artifact_tier_used?: string | null
  latency_ms?: number | null
  input_chars?: number | null
  output_chars?: number | null
  reasoning_content?: string | null
}

export interface StorySession {
  id: string
  notebook_id: string
  title: string
  premise: string
  tone: StoryTone
  canon_anchors: CanonAnchor[]
  current_anchor_index: number
  active_beat_id?: string | null
  remaining_diversion_budget: number
  diversion_budget_max: number
  reconvergence_target_anchor_id?: string | null
  status: StorySessionStatus
  created?: string | null
  updated?: string | null
}

export interface StoryBeat {
  id?: string
  session_id: string
  beat_type: StoryBeatType
  anchor_id: string
  branch_depth: number
  title: string
  narrative_text: string
  choices: BeatChoice[]
  source_chunk_ids: string[]
  telemetry: BeatTelemetry
  created?: string | null
}

export interface StoryTreeResponse {
  session: StorySession
  beats: StoryBeat[]
}

/** Request/Response shapes for the session endpoints. */
export interface CreateSessionRequest {
  notebook_id: string
  title: string
  premise: string
  tone?: StoryTone
}

export interface CreateSessionResponse {
  session: StorySession
  root_beat: StoryBeat
}

export interface DivertRequest {
  custom_prompt?: string
  choice_id?: string
}

export interface JumpRequest {
  target_anchor_id: string
}

export interface AdvanceResult {
  session: StorySession
  beat: StoryBeat
}

export interface DivertResult {
  session: StorySession
  beat: StoryBeat
}

export interface JumpResult {
  session: StorySession
  beat: StoryBeat
}

/** Human-readable label for a story tone. */
export function toneLabel(tone: StoryTone): string {
  switch (tone) {
    case 'educational':
      return 'Educational'
    case 'dramatic':
      return 'Dramatic'
    case 'investigative':
      return 'Investigative'
    case 'sci-fi':
      return 'Sci-Fi'
  }
}

/** Human-readable label for a beat type. */
export function beatTypeLabel(beatType: StoryBeatType): string {
  switch (beatType) {
    case 'spine':
      return 'Spine'
    case 'divert':
      return 'Divert'
    case 'reconverge':
      return 'Reconverge'
    case 'jump':
      return 'Jump'
  }
}

/** Badge variant for a beat type. */
export function beatTypeVariant(beatType: StoryBeatType): 'default' | 'secondary' | 'outline' | 'destructive' {
  switch (beatType) {
    case 'spine':
      return 'default'
    case 'divert':
      return 'secondary'
    case 'reconverge':
      return 'outline'
    case 'jump':
      return 'destructive'
  }
}

/** Icon key (lucide-react) for a beat type. */
export function beatTypeIcon(beatType: StoryBeatType): string {
  switch (beatType) {
    case 'spine':
      return 'arrowRight'
    case 'divert':
      return 'gitBranch'
    case 'reconverge':
      return 'merge'
    case 'jump':
      return 'zap'
  }
}

/** Find a canon anchor by its anchor_id. */
export function findAnchor(
  anchors: CanonAnchor[],
  anchorId: string
): CanonAnchor | undefined {
  return anchors.find((a) => a.anchor_id === anchorId)
}

/** Find the anchor at a given index. */
export function anchorAt(
  anchors: CanonAnchor[],
  index: number
): CanonAnchor | undefined {
  if (index < 0 || index >= anchors.length) return undefined
  return anchors[index]
}

/** Check whether a session is inside an active detour (budget spent or
 *  reconvergence target set). */
export function isInDetour(session: StorySession): boolean {
  return (
    session.remaining_diversion_budget <= 0 ||
    !!session.reconvergence_target_anchor_id
  )
}
