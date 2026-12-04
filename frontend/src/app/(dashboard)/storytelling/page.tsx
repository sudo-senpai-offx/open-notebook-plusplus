'use client'

import { useCallback, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { AppShell } from '@/components/layout/AppShell'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Badge } from '@/components/ui/badge'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Label } from '@/components/ui/label'
import { Separator } from '@/components/ui/separator'
import {
  ArrowRight,
  GitBranch,
  Merge,
  Zap,
  Plus,
  Check,
  Loader2,
  RefreshCw,
  AlertTriangle,
  ChevronRight,
  Play,
  BookOpen,
} from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import {
  useCreateSession,
  useAdvanceBeat,
  useDivertBeat,
  useJumpToAnchor,
  useStorytellingSessions,
  useStorytellingSession,
  useStorytellingTree,
  STORYTELLING_QUERY_KEYS,
} from '@/lib/hooks/use-storytelling'
import {
  StorySession,
  StoryBeat,
  CanonAnchor,
  StoryTone,
  toneLabel,
  beatTypeLabel,
  beatTypeVariant,
  beatTypeIcon,
  findAnchor,
  anchorAt,
  isInDetour,
} from '@/lib/types/storytelling'
import { notebooksApi } from '@/lib/api/notebooks'
import { NotebookResponse } from '@/lib/types/api'

type ToneOption = StoryTone

const TONE_OPTIONS: { value: ToneOption; labelKey: string }[] = [
  { value: 'educational', labelKey: 'storytelling.toneEducational' },
  { value: 'dramatic', labelKey: 'storytelling.toneDramatic' },
  { value: 'investigative', labelKey: 'storytelling.toneInvestigative' },
  { value: 'sci-fi', labelKey: 'storytelling.toneSciFi' },
]

export default function StorytellingPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()

  // ── Session launcher state ──
  const [sessionOpen, setSessionOpen] = useState(false)
  const [notebooks, setNotebooks] = useState<NotebookResponse[]>([])
  const [notebooksLoading, setNotebooksLoading] = useState(false)
  const [selectedNotebookId, setSelectedNotebookId] = useState<string>('')
  const [sessionTitle, setSessionTitle] = useState('')
  const [sessionPremise, setSessionPremise] = useState('')
  const [sessionTone, setSessionTone] = useState<ToneOption>('dramatic')

  const loadNotebooks = useCallback(async () => {
    setNotebooksLoading(true)
    try {
      const data = await notebooksApi.list()
      setNotebooks(data)
    } catch {
      setNotebooks([])
    } finally {
      setNotebooksLoading(false)
    }
  }, [])

  const createSession = useCreateSession()
  const advanceBeat = useAdvanceBeat()
  const divertBeat = useDivertBeat()
  const jumpToAnchor = useJumpToAnchor()

  // ── Active session from URL/query or first available ──
  const { data: sessions = [], isLoading: sessionsLoading } =
    useStorytellingSessions()

  const [activeSessionId, setActiveSessionId] = useState<string | null>(null)

  const sessionsQuery = useStorytellingSession(activeSessionId || '')
  const treeQuery = useStorytellingTree(activeSessionId || '')

  const session = sessionsQuery.data
  const beats = treeQuery.data?.beats ?? []

  const isLoading = sessionsLoading || sessionsQuery.isPending || treeQuery.isPending

  const handleCreateSession = async () => {
    if (!selectedNotebookId || !sessionTitle.trim() || !sessionPremise.trim())
      return
    try {
      await createSession.mutateAsync({
        notebook_id: selectedNotebookId,
        title: sessionTitle,
        premise: sessionPremise,
        tone: sessionTone,
      })
      setSessionOpen(false)
      setSessionTitle('')
      setSessionPremise('')
      setSelectedNotebookId('')
      // Refresh sessions list
      void queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.sessions(selectedNotebookId),
      })
    } catch {
      // Error toast handled by the mutation
    }
  }

  const selectSession = (sessionId: string) => {
    setActiveSessionId(sessionId)
  }

  const handleAdvance = async () => {
    if (!session?.id) return
    try {
      await advanceBeat.mutateAsync(session.id)
      void queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.session(session.id),
      })
      void queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.tree(session.id),
      })
    } catch {
      // Error toast handled by the mutation
    }
  }

  const handleDivert = async (customPrompt?: string, choiceId?: string) => {
    if (!session?.id) return
    try {
      await divertBeat.mutateAsync({
        sessionId: session.id,
        payload: { custom_prompt: customPrompt, choice_id: choiceId },
      })
      void queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.session(session.id),
      })
      void queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.tree(session.id),
      })
    } catch {
      // Error toast handled by the mutation
    }
  }

  const handleJump = async (anchorId: string) => {
    if (!session?.id) return
    try {
      await jumpToAnchor.mutateAsync({
        sessionId: session.id,
        targetAnchorId: anchorId,
      })
      void queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.session(session.id),
      })
      void queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.tree(session.id),
      })
    } catch {
      // Error toast handled by the mutation
    }
  }

  // ── Derived data ──
  const anchors = session?.canon_anchors ?? []
  const currentAnchor = anchorAt(anchors, session?.current_anchor_index ?? 0)
  const budgetExhausted = session
    ? (session.remaining_diversion_budget ?? 0) <= 0
    : false
  const inDetour = session ? isInDetour(session) : false

  // Active beat: prefer active_beat_id, else the latest spine beat for the current anchor
  const activeBeat =
    beats.find((b) => b.id === session?.active_beat_id) ??
    beats.find(
      (b) =>
        b.beat_type === 'spine' && b.anchor_id === currentAnchor?.anchor_id
    ) ??
    beats[beats.length - 1] ??
    null

  // Build a nested tree view: spine anchors with their divert/reconverge/jump beats indented beneath
  const spineNodes = useMemo(() => {
    const byAnchor = new Map<string, StoryBeat[]>()
    beats
      .filter((b) => b.beat_type !== 'spine')
      .forEach((b) => {
        const arr = byAnchor.get(b.anchor_id) ?? []
        arr.push(b)
        byAnchor.set(b.anchor_id, arr)
      })
    return anchors.map((anchor) => ({
      anchor,
      branchBeats: (byAnchor.get(anchor.anchor_id) ?? []).sort(
        (a, b) => (a.created ?? '') < (b.created ?? '') ? -1 : 1
      ),
    }))
  }, [anchors, beats])

  const budgetPercent = session
    ? (session.remaining_diversion_budget / session.diversion_budget_max) * 100
    : 100

  if (isLoading && !session) {
    return (
      <AppShell>
        <div className="flex-1 p-6">
          <div className="flex items-center justify-center py-20">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground mr-2" />
            <span className="text-sm text-muted-foreground">{t('common.loading')}</span>
          </div>
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div className="flex items-center justify-between">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {t('storytelling.regulatedTitle')}
              </h1>
              <p className="text-muted-foreground">
                {t('storytelling.regulatedDesc')}
              </p>
            </div>
            <Button onClick={() => setSessionOpen(true)}>
              <Plus className="mr-2 h-4 w-4" />
              {t('storytelling.createSession')}
            </Button>
          </div>

          {session ? (
            <>
              {/* Two-pane layout */}
              <div className="grid gap-6 lg:grid-cols-[320px_1fr]">
                {/* ── Left Pane: Session Launcher + Canon Spine / Branch Graph ── */}
                <div className="space-y-6">
                  <Card>
                    <CardHeader>
                      <CardTitle className="text-sm font-medium">
                        {t('storytelling.sessionLauncher')}
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="p-4 space-y-4">
                      <Label>{t('storytelling.notebook')}</Label>
                      <Select
                        value={selectedNotebookId}
                        onValueChange={setSelectedNotebookId}
                        disabled={notebooksLoading}
                      >
                        <SelectTrigger>
                          <SelectValue
                            placeholder={
                              notebooksLoading
                                ? t('common.loading')
                                : t('storytelling.selectNotebook')
                            }
                          />
                        </SelectTrigger>
                        <SelectContent>
                          {notebooksLoading ? (
                            <SelectItem disabled value="">
                              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                              {t('common.loading')}
                            </SelectItem>
                          ) : notebooks.length === 0 ? (
                            <SelectItem disabled value="">
                              {t('storytelling.noNotebooks')}
                            </SelectItem>
                          ) : (
                            notebooks.map((nb) => (
                              <SelectItem key={nb.id} value={nb.id}>
                                {nb.name}
                              </SelectItem>
                            ))
                          )}
                        </SelectContent>
                      </Select>
                      <Label>{t('storytelling.sessionTitleLabel')}</Label>
                      <Input
                        value={sessionTitle}
                        onChange={(e) => setSessionTitle(e.target.value)}
                        placeholder={t('storytelling.sessionTitleLabel')}
                        disabled={notebooksLoading}
                      />
                      <Label>{t('storytelling.sessionPremiseLabel')}</Label>
                      <Textarea
                        value={sessionPremise}
                        onChange={(e) => setSessionPremise(e.target.value)}
                        placeholder={t('storytelling.sessionPremiseLabel')}
                        rows={3}
                        disabled={notebooksLoading}
                      />
                      <Label>{t('storytelling.sessionToneLabel')}</Label>
                      <div className="grid gap-2 grid-cols-1 sm:grid-cols-2">
                        {TONE_OPTIONS.map((tone) => (
                          <Button
                            key={tone.value}
                            onClick={() => setSessionTone(tone.value)}
                            variant={
                              sessionTone === tone.value
                                ? 'default'
                                : 'outline'
                            }
                            size="sm"
                            className="text-left"
                          >
                            {t(tone.labelKey)}
                          </Button>
                        ))}
                      </div>
                    </CardContent>
                    <CardFooter>
                      <Button
                        onClick={handleCreateSession}
                        disabled={
                          createSession.isPending ||
                          !selectedNotebookId ||
                          !sessionTitle.trim() ||
                          !sessionPremise.trim()
                        }
                      >
                        {createSession.isPending ? (
                          <Loader2 className="mr-2 h-3 w-3 animate-spin" />
                        ) : null}
                        {t('storytelling.createSessionBtn')}
                      </Button>
                    </CardFooter>
                  </Card>

                  <Card>
                    <CardHeader className="flex items-center justify-between">
                      <CardTitle className="text-sm font-medium">
                        {t('storytelling.canonSpine')}
                      </CardTitle>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => selectSession(session.id)}
                      >
                        <RefreshCw className="h-3 w-3" />
                      </Button>
                    </CardHeader>
                    <CardContent className="p-0">
                      <div className="space-y-1">
                        {spineNodes.length === 0 ? (
                          <div className="p-4 text-center text-sm text-muted-foreground">
                            {t('storytelling.noSessions')}
                          </div>
                        ) : (
                          spineNodes.map(({ anchor, branchBeats }) => {
                            const isCurrent =
                              session?.current_anchor_index === anchor.index
                            const isCompleted =
                              session?.current_anchor_index ?? 0 > anchor.index
                            const status: 'completed' | 'current' | 'upcoming' =
                              isCompleted
                                ? 'completed'
                                : isCurrent
                                ? 'current'
                                : 'upcoming'
                            return (
                              <div
                                key={anchor.anchor_id}
                                className="flex items-center gap-2 px-3 py-2 rounded-lg border border-transparent hover:bg-muted cursor-pointer transition-colors"
                                onClick={() => void handleJump(anchor.anchor_id)}
                              >
                                <div className="flex items-center gap-1">
                                  {status === 'completed' && (
                                    <Check className="h-3 w-3 text-fern-deep" />
                                  )}
                                  {status === 'current' && (
                                    <div className="h-3 w-3 rounded-full bg-primary text-primary-foreground text-[10px] flex items-center justify-center">
                                      {anchor.index + 1}
                                    </div>
                                  )}
                                  {status === 'upcoming' && (
                                    <div className="h-3 w-3 rounded-full bg-muted text-muted-foreground text-[10px] flex items-center justify-center">
                                      {anchor.index + 1}
                                    </div>
                                  )}
                                </div>
                                <div className="flex-1 min-w-0">
                                  <div className="flex items-center justify-between">
                                    <span className="text-sm font-medium truncate">
                                      {anchor.title}
                                    </span>
                                    <Badge
                                      variant={status === 'completed' ? 'secondary' : 'outline'}
                                      className="text-[10px]"
                                    >
                                      {t(
                                        status === 'completed'
                                          ? 'storytelling.completeAnchor'
                                          : status === 'current'
                                          ? 'storytelling.currentAnchor'
                                          : 'storytelling.upcomingAnchor'
                                      )}
                                    </Badge>
                                  </div>
                                  <p className="text-xs text-muted-foreground truncate">
                                    {anchor.summary}
                                  </p>
                                </div>
                                <Button
                                  size="icon"
                                  variant="ghost"
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    void handleJump(anchor.anchor_id)
                                  }}
                                  title={t('storytelling.jumpToAnchor')}
                                >
                                  <ChevronRight className="h-3 w-3" />
                                </Button>
                              </div>
                            )
                          })
                        )}
                      </div>
                      {spineNodes.some((n) => n.branchBeats.length > 0) && (
                        <Separator className="my-3" />
                      )}
                      {spineNodes.map(({ anchor, branchBeats }) => {
                        if (branchBeats.length === 0) return null
                        return (
                          <div
                            key={anchor.anchor_id}
                            className="ml-8 space-y-1 border-l-2 border-l-blue/20 pl-4"
                          >
                            <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground mb-1">
                              {t('storytelling.divertBranch')}
                            </div>
                            {branchBeats.map((beat) => (
                              <div
                                key={beat.id}
                                className="flex items-center gap-2 px-2 py-1.5 rounded-lg border border-transparent bg-muted/50 cursor-pointer"
                                onClick={() => selectSession(session.id)}
                              >
                                <div className="flex items-center gap-1">
                                  <GitBranch className="h-3 w-3 text-muted-foreground" />
                                </div>
                                <div className="flex-1 min-w-0">
                                  <div className="flex items-center justify-between">
                                    <span className="text-xs font-medium truncate">
                                      {beat.title}
                                    </span>
                                    <Badge
                                      variant={beatTypeVariant(beat.beat_type)}
                                      className="text-[10px]"
                                    >
                                      {beatTypeLabel(beat.beat_type)}
                                    </Badge>
                                  </div>
                                  <p className="text-[10px] text-muted-foreground truncate">
                                    {beat.narrative_text.slice(0, 80)}…
                                  </p>
                                </div>
                              </div>
                            ))}
                          </div>
                        )
                      })}
                    </CardContent>
                  </Card>
                </div>

                {/* ── Right Pane: Reader + Budget Gauge + Telemetry ── */}
                <div className="space-y-6">
                  {/* Budget & status header */}
                  <Card className="border-t-2 border-t-blue">
                    <CardHeader className="flex items-center justify-between p-4">
                      <div className="flex items-center gap-3">
                        <AlertTriangle className="h-4 w-4 text-blue" />
                        <div>
                          <p className="text-sm font-semibold">
                            {t('storytelling.divertBudget')}
                          </p>
                          <p className="text-xs text-muted-foreground">
                            {session
                              ? t('storytelling.divertBudgetLabel', {
                                  remaining: session.remaining_diversion_budget,
                                  max: session.diversion_budget_max,
                                })
                              : ''}
                          </p>
                        </div>
                      </div>
                      <div className="w-24 h-2 bg-muted rounded-full overflow-hidden">
                        <div
                          className={`h-full rounded-full transition-all duration-300 ${
                            budgetPercent > 66
                              ? 'bg-fern'
                              : budgetPercent > 33
                              ? 'bg-gold'
                              : 'bg-destructive'
                          }`}
                          style={{ width: `${budgetPercent}%` }}
                        />
                      </div>
                      {budgetExhausted && (
                        <Badge variant="destructive" className="text-xs">
                          {t('storytelling.reconvergenceRequired')}
                        </Badge>
                      )}
                    </CardHeader>
                  </Card>

                  {/* Active beat reader */}
                  <Card>
                    <CardHeader className="flex items-center justify-between p-4">
                      <CardTitle className="text-sm font-medium">
                        {t('storytelling.beatReader')}
                      </CardTitle>
                      {activeBeat && (
                        <Badge variant={beatTypeVariant(activeBeat.beat_type)} className="text-xs">
                          {beatTypeLabel(activeBeat.beat_type)}
                        </Badge>
                      )}
                    </CardHeader>
                    <CardContent className="p-4 space-y-4">
                      {session?.status === 'completed' ? (
                        <div className="text-center py-8 text-muted-foreground">
                          <BookOpen className="h-8 w-8 mx-auto mb-2 opacity-50" />
                          <p className="text-sm font-medium">
                            {t('storytelling.storyCompleted')}
                          </p>
                        </div>
                      ) : activeBeat ? (
                        <>
                          <div className="prose prose-sm text-foreground max-w-none">
                            {activeBeat.narrative_text}
                          </div>

                          {activeBeat.choices.length > 0 && (
                            <div className="space-y-2">
                              <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
                                {t('storytelling.whatHappensNext')}
                              </p>
                              {activeBeat.choices.map((choice) => (
                                <Button
                                  key={choice.choice_id}
                                  onClick={() =>
                                    choice.intent === 'divert'
                                      ? void handleDivert(undefined, choice.choice_id)
                                      : void handleAdvance()
                                  }
                                  variant="outline"
                                  className="w-full text-left"
                                  disabled={
                                    choice.intent === 'divert' && budgetExhausted
                                  }
                                >
                                  {choice.intent === 'divert' ? (
                                    <GitBranch className="mr-2 h-3 w-3" />
                                  ) : (
                                    <ArrowRight className="mr-2 h-3 w-3" />
                                  )}
                                  {choice.label}
                                </Button>
                              ))}
                            </div>
                          )}

                          {activeBeat.source_chunk_ids.length > 0 && (
                            <div className="border border-l-2 border-l-blue bg-blue/5 rounded p-3">
                              <p className="text-xs font-semibold text-blue mb-1">
                                {t('storytelling.sourceCitations')}
                              </p>
                              <div className="flex flex-wrap gap-1">
                                {activeBeat.source_chunk_ids.map((cid) => (
                                  <Badge key={cid} variant="outline" className="text-[10px]">
                                    {cid}
                                  </Badge>
                                ))}
                              </div>
                            </div>
                          )}

                          <Separator />

                          {/* Telemetry strip */}
                          <p className="text-xs font-semibold text-muted-foreground mb-1">
                            {t('storytelling.telemetry')}
                          </p>
                          <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
                            <div className="flex items-center gap-1">
                              <Play className="h-3 w-3" />
                              <span>{t('storytelling.provider')}:</span>
                              <span className="font-medium">
                                {activeBeat.telemetry.provider_used ?? '—'}
                              </span>
                            </div>
                            <div className="flex items-center gap-1">
                              <BookOpen className="h-3 w-3" />
                              <span>{t('storytelling.artifactTier')}:</span>
                              <span className="font-medium">
                                {activeBeat.telemetry.artifact_tier_used ?? '—'}
                              </span>
                            </div>
                            <div className="flex items-center gap-1">
                              <Zap className="h-3 w-3" />
                              <span>{t('storytelling.latency')}:</span>
                              <span className="font-medium">
                                {activeBeat.telemetry.latency_ms ?? '—'}ms
                              </span>
                            </div>
                          </div>

                          {/* Reasoning accordion */}
                          {activeBeat.telemetry.reasoning_content && (
                            <div className="border rounded-lg p-3 bg-muted/50">
                              <div className="flex items-center justify-between mb-2 cursor-pointer" onClick={() => {}}>
                                <span className="text-xs font-medium">
                                  {t('storytelling.reasoning')}
                                </span>
                                <ChevronRight className="h-3 w-3" />
                              </div>
                              <p className="text-xs text-muted-foreground italic">
                                {activeBeat.telemetry.reasoning_content}
                              </p>
                            </div>
                          )}

                          {/* Controls */}
                          <div className="flex items-center gap-2 pt-2">
                            <Button
                              onClick={() => void handleAdvance()}
                              disabled={
                                advanceBeat.isPending ||
                                (session?.status as string) === 'completed'
                              }
                            >
                              {advanceBeat.isPending ? (
                                <Loader2 className="mr-2 h-3 w-3 animate-spin" />
                              ) : (
                                <ArrowRight className="mr-2 h-3 w-3" />
                              )}
                              {t('storytelling.advanceBeat')}
                            </Button>
                            <Button
                              onClick={() => void handleDivert()}
                              disabled={
                                divertBeat.isPending || budgetExhausted
                              }
                              variant="outline"
                            >
                              {budgetExhausted
                                ? t('storytelling.divertDisabled')
                                : t('storytelling.divertExplore')}
                            </Button>
                            {budgetExhausted && (
                              <Button
                                onClick={() => {
                                  const target =
                                    session.reconvergence_target_anchor_id
                                  if (target) void handleJump(target)
                                }}
                                variant="destructive"
                              >
                                <Merge className="mr-2 h-3 w-3" />
                                {t('storytelling.reconvergeCanon')}
                              </Button>
                            )}
                          </div>
                        </>
                      ) : (
                        <div className="text-center py-8 text-muted-foreground">
                          <Play className="h-8 w-8 mx-auto mb-2 opacity-50" />
                          <p className="text-sm font-medium">
                            {t('storytelling.noStorySelected')}
                          </p>
                          <p className="text-xs text-muted-foreground mt-1">
                            Select or create a session to begin reading.
                          </p>
                        </div>
                      )}
                    </CardContent>
                  </Card>
                </div>
              </div>

              {/* Existing sessions list (compact) */}
              {sessions.length > 1 && (
                <Card>
                  <CardHeader>
                    <CardTitle className="text-sm font-medium">
                      {t('storytelling.sessions')}
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="p-3">
                    <div className="grid gap-2">
                      {sessions.map((s) => (
                        <div
                          key={s.id}
                          className="flex items-center justify-between px-3 py-2 rounded-lg border border-transparent hover:bg-muted cursor-pointer"
                          onClick={() => selectSession(s.id)}
                        >
                          <div>
                            <span className="text-sm font-medium truncate">
                              {s.title}
                            </span>
                            <p className="text-xs text-muted-foreground">
                              {s.remaining_diversion_budget}/{s.diversion_budget_max}
                              detours left
                            </p>
                          </div>
                          <Badge
                            variant={
                              s.status === 'completed'
                                ? 'secondary'
                                : s.status === 'archived'
                                ? 'outline'
                                : 'default'
                            }
                            className="text-[10px]"
                          >
                            {s.status === 'completed'
                                ? t('common.completed')
                                : s.status === 'archived'
                                ? t('common.archived')
                                : t('common.active')}
                          </Badge>
                        </div>
                      ))}
                    </div>
                  </CardContent>
                </Card>
              )}
            </>
          ) : (
            <div className="flex flex-col items-center justify-center py-20 text-center">
              <BookOpen className="h-12 w-12 text-muted-foreground mb-4" />
              <h3 className="font-medium">{t('storytelling.noSessions')}</h3>
              <p className="text-muted-foreground mb-6">
                {t('storytelling.createSessionDesc')}
              </p>
              <Button onClick={() => setSessionOpen(true)}>
                <Plus className="mr-2 h-4 w-4" />
                {t('storytelling.createSession')}
              </Button>
            </div>
          )}

          {/* Session creation modal */}
          <Dialog open={sessionOpen} onOpenChange={setSessionOpen}>
            <DialogContent className="sm:max-w-[480px]">
              <DialogHeader>
                <DialogTitle>{t('storytelling.createSession')}</DialogTitle>
                <DialogDescription>{t('storytelling.regulatedDesc')}</DialogDescription>
              </DialogHeader>
              <div className="space-y-4 p-4">
                <Label>{t('storytelling.notebook')}</Label>
                <Select
                  value={selectedNotebookId}
                  onValueChange={setSelectedNotebookId}
                  disabled={notebooksLoading}
                >
                  <SelectTrigger>
                    <SelectValue
                      placeholder={
                        notebooksLoading
                          ? t('common.loading')
                          : t('storytelling.selectNotebook')
                      }
                    />
                  </SelectTrigger>
                  <SelectContent>
                    {notebooksLoading ? (
                      <SelectItem disabled value="">
                        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                        {t('common.loading')}
                      </SelectItem>
                    ) : notebooks.length === 0 ? (
                      <SelectItem disabled value="">
                        {t('storytelling.noNotebooks')}
                      </SelectItem>
                    ) : (
                      notebooks.map((nb) => (
                        <SelectItem key={nb.id} value={nb.id}>
                          {nb.name}
                        </SelectItem>
                      ))
                    )}
                  </SelectContent>
                </Select>
                <Label>{t('storytelling.sessionTitleLabel')}</Label>
                <Input
                  value={sessionTitle}
                  onChange={(e) => setSessionTitle(e.target.value)}
                  placeholder={t('storytelling.sessionTitleLabel')}
                  disabled={notebooksLoading || createSession.isPending}
                />
                <Label>{t('storytelling.sessionPremiseLabel')}</Label>
                <Textarea
                  value={sessionPremise}
                  onChange={(e) => setSessionPremise(e.target.value)}
                  placeholder={t('storytelling.sessionPremiseLabel')}
                  rows={3}
                  disabled={notebooksLoading || createSession.isPending}
                />
                <Label>{t('storytelling.sessionToneLabel')}</Label>
                <div className="grid gap-2 grid-cols-1 sm:grid-cols-2">
                  {TONE_OPTIONS.map((tone) => (
                    <Button
                      key={tone.value}
                      onClick={() => setSessionTone(tone.value)}
                      variant={sessionTone === tone.value ? 'default' : 'outline'}
                      size="sm"
                      className="text-left"
                      disabled={notebooksLoading || createSession.isPending}
                    >
                      {t(tone.labelKey)}
                    </Button>
                  ))}
                </div>
              </div>
              <DialogFooter>
                <Button
                  variant="outline"
                  onClick={() => setSessionOpen(false)}
                  disabled={createSession.isPending}
                >
                  {t('common.cancel')}
                </Button>
                <Button
                  onClick={handleCreateSession}
                  disabled={
                    createSession.isPending ||
                    !selectedNotebookId ||
                    !sessionTitle.trim() ||
                    !sessionPremise.trim()
                  }
                >
                  {createSession.isPending ? (
                    <Loader2 className="mr-2 h-3 w-3 animate-spin" />
                  ) : null}
                  {t('storytelling.createSessionBtn')}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        </div>
      </div>
    </AppShell>
  )
}
