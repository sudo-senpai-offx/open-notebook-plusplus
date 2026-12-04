'use client'

import { useMemo, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import {
  AlertTriangle,
  ChevronRight,
  Copy,
  Loader2,
  PenTool,
  Play,
  RefreshCw,
  Trash2,
  Zap,
  Plus,
} from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import {
  useCalibrateProfile,
  useCreateProfile,
  useDeleteProfile,
  useScoreDraft,
  useScoreRuns,
  useStyleProfiles,
  STYLE_QUERY_KEYS,
} from '@/lib/hooks/use-style'
import {
  DEFAULT_RUBRIC_DIMENSIONS,
  RUBRIC_LABELS,
  type ScoreDimensionKey,
  type StyleScoreRun,
  type StylometricFingerprint,
} from '@/lib/types/style'
import { type RunResponse } from '@/lib/api/style'
import { useQueryClient } from '@tanstack/react-query'

const DEFAULT_USER_ID = 'user:default'

const DIMENSION_METRIC_MAP: Record<ScoreDimensionKey, keyof StylometricFingerprint> = {
  sentence_length: 'sentence_length_mean',
  sentence_variance: 'sentence_length_std',
  lexical_diversity: 'type_token_ratio',
  readability: 'flesch_kincaid_grade',
  passive_voice: 'passive_voice_ratio',
}

const DIMENSION_LABELS: Record<ScoreDimensionKey, string> = {
  sentence_length: 'Avg Sentence Length',
  sentence_variance: 'Sentence Variance',
  lexical_diversity: 'Lexical Diversity',
  readability: 'Readability (F-K Grade)',
  passive_voice: 'Passive Voice %',
}

export default function StyleScorerPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()

  // ── Profile state ──
  const [profileDialogOpen, setProfileDialogOpen] = useState(false)
  const [newProfileName, setNewProfileName] = useState('')
  const [newProfileDesc, setNewProfileDesc] = useState('')
  const [newProfileExemplars, setNewProfileExemplars] = useState('')
  const [selectedProfileId, setSelectedProfileId] = useState<string | null>(null)

  const { data: profiles = [], isLoading: profilesLoading } =
    useStyleProfiles(DEFAULT_USER_ID)

  const selectedProfile =
    profiles.find((p) => p.id === selectedProfileId) ?? null

  const createProfile = useCreateProfile()
  const calibrateProfile = useCalibrateProfile()
  const deleteProfile = useDeleteProfile()

  // ── Calibration state ──
  const [exemplars, setExemplars] = useState<string[]>([''])
  const [calibrating, setCalibrating] = useState(false)

  // ── Draft scoring state ──
  const [draftText, setDraftText] = useState('')
  const [scoring, setScoring] = useState(false)
  const [scoreResult, setScoreResult] = useState<StyleScoreRun | null>(null)
  const [showReasoning, setShowReasoning] = useState(false)

  const { data: recentRuns = [] } = useScoreRuns(selectedProfileId ?? undefined)

  const { mutateAsync: scoreDraft } = useScoreDraft()

  // ── Derived ──
  const baseline = selectedProfile?.baseline_fingerprint
  const draftFingerprint = scoreResult?.deterministic_metrics
  const comparison = scoreResult?.baseline_comparison ?? {}

  const handleCreateProfile = async () => {
    if (!newProfileName.trim()) return
    setProfileDialogOpen(false)
    try {
      await createProfile.mutateAsync({
        user_id: DEFAULT_USER_ID,
        name: newProfileName,
        description: newProfileDesc || undefined,
        reference_texts: newProfileExemplars
          .split('\n\n')
          .map((t) => t.trim())
          .filter(Boolean),
        rubric_dimensions: DEFAULT_RUBRIC_DIMENSIONS,
      })
      setNewProfileName('')
      setNewProfileDesc('')
      setNewProfileExemplars('')
      void queryClient.invalidateQueries({
        queryKey: STYLE_QUERY_KEYS.profiles(DEFAULT_USER_ID),
      })
    } catch {
      // Error toast handled by the mutation
    }
  }

  const handleSelectProfile = (id: string) => {
    setSelectedProfileId(id)
    setScoreResult(null)
    setDraftText('')
    // Load exemplars into calibration state
    const prof = profiles.find((p) => p.id === id)
    if (prof) {
      setExemplars(prof.reference_texts.length > 0 ? prof.reference_texts : [''])
    }
  }

  const handleCalibrate = async () => {
    if (!selectedProfileId) return
    const texts = exemplars.filter((t) => t.trim())
    if (texts.length === 0) return
    setCalibrating(true)
    try {
      await calibrateProfile.mutateAsync({
        profileId: selectedProfileId,
        payload: { exemplar_texts: texts },
      })
      void queryClient.invalidateQueries({
        queryKey: STYLE_QUERY_KEYS.profile(selectedProfileId),
      })
      void queryClient.invalidateQueries({
        queryKey: STYLE_QUERY_KEYS.profiles(DEFAULT_USER_ID),
      })
    } catch {
      // Error toast handled by the mutation
    } finally {
      setCalibrating(false)
    }
  }

  const handleDeleteProfile = async (id: string) => {
    if (!window.confirm(t('styleScorer.confirmDelete'))) return
    try {
      await deleteProfile.mutateAsync(id)
      if (selectedProfileId === id) {
        setSelectedProfileId(null)
        setScoreResult(null)
      }
      void queryClient.invalidateQueries({
        queryKey: STYLE_QUERY_KEYS.profiles(DEFAULT_USER_ID),
      })
    } catch {
      // Error toast handled by the mutation
    }
  }

  const handleScoreDraft = async () => {
    if (!selectedProfileId || !draftText.trim()) return
    setScoring(true)
    setScoreResult(null)
    try {
      const result = await scoreDraft({
        profile_id: selectedProfileId,
        draft_text: draftText,
      })
      setScoreResult(result as unknown as StyleScoreRun)
    } catch {
      // Error toast handled by the mutation
    } finally {
      setScoring(false)
    }
  }

  const handleLoadRun = (run: RunResponse) => {
    setDraftText(run.draft_text)
    setScoreResult(run as unknown as StyleScoreRun)
    setSelectedProfileId(run.profile_id)
  }

  // ── Score gauge color ──
  const gaugeColor = useMemo(() => {
    const score = scoreResult?.overall_score ?? 0
    if (score >= 75) return 'bg-fern'
    if (score >= 40) return 'bg-gold'
    return 'bg-destructive'
  }, [scoreResult?.overall_score])

  const gaugePercent = scoreResult?.overall_score ?? 0

  if (profilesLoading && profiles.length === 0) {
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
                {t('styleScorer.title')}
              </h1>
              <p className="text-muted-foreground">
                {t('styleScorer.desc')}
              </p>
            </div>
            <Button onClick={() => setProfileDialogOpen(true)}>
              <PenTool className="mr-2 h-4 w-4" />
              {t('styleScorer.newProfile')}
            </Button>
          </div>

          {/* Two-pane layout */}
          <div className="grid gap-6 lg:grid-cols-[340px_1fr]">
            {/* ── Left Pane: Profile Manager + Exemplar Calibrator ── */}
            <div className="space-y-6">
              <Card>
                <CardHeader className="flex items-center justify-between">
                  <CardTitle className="text-sm font-medium">
                    {t('styleScorer.profileManager')}
                  </CardTitle>
                </CardHeader>
                <CardContent className="p-4 space-y-4">
                  {profiles.length === 0 ? (
                    <div className="text-center py-6 text-muted-foreground">
                      <PenTool className="h-8 w-8 mx-auto mb-2 opacity-50" />
                      <p className="text-sm">{t('styleScorer.noProfiles')}</p>
                      <p className="text-xs text-muted-foreground mt-1">
                        {t('styleScorer.noProfilesDesc')}
                      </p>
                    </div>
                  ) : (
                    <div className="space-y-2">
                      {profiles.map((profile) => {
                        const isActive = profile.id === selectedProfileId
                        return (
                          <div
                            key={profile.id}
                            className={`
                              flex items-center justify-between px-3 py-2.5 rounded-lg border
                              cursor-pointer transition-colors
                              ${isActive
                                ? 'bg-popover font-semibold text-foreground ring-1 ring-inset ring-border'
                                : 'border-transparent hover:bg-muted text-foreground/80'}
                            `}
                            onClick={() => handleSelectProfile(profile.id!)}
                          >
                            <div className="flex-1 min-w-0">
                              <span className="text-sm font-medium truncate block">
                                {profile.name}
                              </span>
                              <p className="text-[10px] text-muted-foreground truncate">
                                {profile.description ?? t('styleScorer.noDescription')}
                              </p>
                            </div>
                            <div className="flex items-center gap-1">
                              <Badge
                                variant="outline"
                                className="text-[10px]"
                              >
                                {profile.reference_texts.length} exemplars
                              </Badge>
                              <Button
                                size="icon"
                                variant="ghost"
                                onClick={(e) => {
                                  e.stopPropagation()
                                  void handleDeleteProfile(profile.id!)
                                }}
                                aria-label={t('common.delete')}
                              >
                                <Trash2 className="h-3 w-3 text-muted-foreground" />
                              </Button>
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  )}
                  <CardFooter>
                    <Button
                      variant="outline"
                      onClick={() => setProfileDialogOpen(true)}
                      className="w-full"
                    >
                      <Plus className="mr-2 h-3 w-3" />
                      {t('styleScorer.createProfile')}
                    </Button>
                  </CardFooter>
                </CardContent>
              </Card>

              {selectedProfile && (
                <Card>
                  <CardHeader className="flex items-center justify-between">
                    <CardTitle className="text-sm font-medium">
                      {t('styleScorer.exemplarCalibrator')}
                    </CardTitle>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => {
                        setExemplars(
                          selectedProfile.reference_texts.length > 0
                            ? selectedProfile.reference_texts
                            : [''],
                        )
                      }}
                    >
                      <RefreshCw className="h-3 w-3" />
                    </Button>
                  </CardHeader>
                  <CardContent className="p-4 space-y-4">
                    <Label className="text-xs font-semibold uppercase tracking-wider">
                      {t('styleScorer.referenceSamples')}
                    </Label>
                    <div className="space-y-2">
                      {exemplars.map((text, idx) => (
                        <div key={idx} className="flex gap-2">
                          <Textarea
                            value={text}
                            onChange={(e) => {
                              const next = [...exemplars]
                              next[idx] = e.target.value
                              setExemplars(next)
                            }}
                            placeholder={t('styleScorer.pasteReference')}
                            rows={3}
                            className="flex-1 text-xs"
                            disabled={calibrating}
                          />
                          <Button
                            size="icon"
                            variant="outline"
                            onClick={() => {
                              const next = [...exemplars]
                              next.splice(idx, 1)
                              setExemplars(next)
                            }}
                            disabled={exemplars.length === 1 || calibrating}
                          >
                            <Trash2 className="h-3 w-3" />
                          </Button>
                        </div>
                      ))}
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          setExemplars([...exemplars, ''])
                        }}
                        disabled={calibrating}
                        className="w-full text-left"
                      >
                        <Plus className="mr-2 h-3 w-3" />
                        {t('styleScorer.addSample')}
                      </Button>
                    </div>
                    <Button
                      onClick={handleCalibrate}
                      disabled={
                        calibrating ||
                        exemplars.filter((t) => t.trim()).length === 0
                      }
                      className="w-full"
                    >
                      {calibrating ? (
                        <>
                          <Loader2 className="mr-2 h-3 w-3 animate-spin" />
                          {t('styleScorer.calibrating')}
                        </>
                      ) : (
                        <>
                          <Zap className="mr-2 h-3 w-3" />
                          {t('styleScorer.calibrateBaseline')}
                        </>
                      )}
                    </Button>

                    {baseline && (
                      <div className="border rounded-lg p-3 bg-muted/50">
                        <p className="text-xs font-semibold text-muted-foreground mb-3">
                          {t('styleScorer.baselineFingerprint')}
                        </p>
                        <div className="grid gap-2 grid-cols-2 text-xs">
                          <div className="flex flex-col gap-1">
                            <span className="text-muted-foreground">
                              {t('styleScorer.avgSentenceLength')}
                            </span>
                            <span className="font-medium">
                              {baseline.sentence_length_mean.toFixed(1)} words
                            </span>
                          </div>
                          <div className="flex flex-col gap-1">
                            <span className="text-muted-foreground">
                              {t('styleScorer.typeTokenRatio')}
                            </span>
                            <span className="font-medium">
                              {(baseline.type_token_ratio * 100).toFixed(0)}%
                            </span>
                          </div>
                          <div className="flex flex-col gap-1">
                            <span className="text-muted-foreground">
                              {t('styleScorer.readability')}
                            </span>
                            <span className="font-medium">
                              {baseline.flesch_kincaid_grade.toFixed(0)}
                            </span>
                          </div>
                          <div className="flex flex-col gap-1">
                            <span className="text-muted-foreground">
                              {t('styleScorer.passiveVoice')}
                            </span>
                            <span className="font-medium">
                              {(baseline.passive_voice_ratio * 100).toFixed(0)}%
                            </span>
                          </div>
                        </div>
                      </div>
                    )}
                  </CardContent>
                </Card>
              )}
            </div>

            {/* ── Right Pane: Draft Scorer ── */}
            <div className="space-y-6">
              <Card>
                <CardHeader className="flex items-center justify-between">
                  <CardTitle className="text-sm font-medium">
                    {t('styleScorer.draftScorer')}
                  </CardTitle>
                  <Badge
                    variant={selectedProfile ? 'default' : 'secondary'}
                    className="text-[10px]"
                  >
                    {selectedProfile
                      ? t('styleScorer.profileSelected')
                      : t('styleScorer.noProfileSelected')}
                  </Badge>
                </CardHeader>
                <CardContent className="p-4 space-y-4">
                  <Label className="text-xs font-semibold uppercase tracking-wider">
                    {t('styleScorer.draftText')}
                  </Label>
                  <Textarea
                    value={draftText}
                    onChange={(e) => setDraftText(e.target.value)}
                    placeholder={t('styleScorer.pasteDraft')}
                    rows={8}
                    className="text-sm"
                    disabled={!selectedProfile || scoring}
                  />
                  <div className="flex items-center gap-2">
                    <Button
                      onClick={handleScoreDraft}
                      disabled={
                        scoring ||
                        !selectedProfile ||
                        !draftText.trim()
                      }
                      className="flex-1"
                    >
                      {scoring ? (
                        <>
                          <Loader2 className="mr-2 h-3 w-3 animate-spin" />
                          {t('styleScorer.scoring')}
                        </>
                      ) : (
                        <>
                          <Play className="mr-2 h-3 w-3" />
                          {t('styleScorer.scoreAgainstProfile')}
                        </>
                      )}
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => {
                        const run = recentRuns[0]
                        if (run) handleLoadRun(run)
                      }}
                      disabled={recentRuns.length === 0 || scoring}
                    >
                      {t('styleScorer.loadRecent')}
                    </Button>
                  </div>
                </CardContent>
              </Card>

              {scoreResult && (
                <Card>
                  <CardHeader className="flex items-center justify-between p-4">
                    <div className="flex items-center gap-3">
                      <AlertTriangle className="h-4 w-4 text-blue" />
                      <div>
                        <p className="text-sm font-semibold">
                          {t('styleScorer.scoreBreakdown')}
                        </p>
                        <p className="text-xs text-muted-foreground">
                          {t('styleScorer.scoreLabel', {
                            score: Math.round(scoreResult.overall_score),
                          })}
                        </p>
                      </div>
                    </div>
                    <div className="w-32 h-2 bg-muted rounded-full overflow-hidden">
                      <div
                        className={`h-full rounded-full transition-all duration-500 ${gaugeColor}`}
                        style={{ width: `${gaugePercent}%` }}
                      />
                    </div>
                  </CardHeader>
                  <CardContent className="p-4 space-y-6">
                    {/* Per-dimension rubric bars */}
                    <section className="space-y-3">
                      <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
                        {t('styleScorer.rubricDimensions')}
                      </p>
                      {DEFAULT_RUBRIC_DIMENSIONS.map((dim) => {
                        const llmScore =
                          scoreResult.rubric_evaluation.dimension_scores?.[dim] ??
                          0
                        const detScore =
                          comparison[dim] ?? 50
                        const hybrid =
                          scoreResult.dimension_scores[dim] ?? 0
                        return (
                          <div key={dim} className="space-y-1.5">
                            <div className="flex items-center justify-between">
                              <span className="text-xs font-medium">
                                {RUBRIC_LABELS[dim]}
                              </span>
                              <span className="text-xs font-mono font-bold">
                                {Math.round(hybrid)}
                              </span>
                            </div>
                            <div className="w-full bg-muted rounded-full h-2">
                              <div
                                className={`h-full rounded-full bg-primary transition-all duration-500`}
                                style={{ width: `${Math.min(100, hybrid)}%` }}
                              />
                            </div>
                            <div className="flex justify-between text-[10px] text-muted-foreground">
                              <span>{t('styleScorer.llm')} {Math.round(llmScore)}</span>
                              <span>{t('styleScorer.det')} {Math.round(detScore)}</span>
                            </div>
                          </div>
                        )
                      })}
                    </section>

                    {/* Baseline vs Draft delta table */}
                    <section className="space-y-3">
                      <div className="flex items-center justify-between">
                        <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
                          {t('styleScorer.stylometricDelta')}
                        </p>
                        <Copy
                          className="h-3 w-3 text-muted-foreground cursor-pointer hover:text-foreground"
                          aria-label={t('styleScorer.copyDelta')}
                        />
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-sm border-collapse">
                          <thead>
                            <tr className="border-b border-border">
                              <th className="text-left pb-2 text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">
                                {t('styleScorer.metric')}
                              </th>
                              <th className="text-right pb-2 text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">
                                {t('styleScorer.baseline')}
                              </th>
                              <th className="text-right pb-2 text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">
                                {t('styleScorer.draft')}
                              </th>
                              <th className="text-right pb-2 text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">
                                {t('styleScorer.delta')}
                              </th>
                            </tr>
                          </thead>
                          <tbody>
                            {[
                              'sentence_length',
                              'sentence_variance',
                              'lexical_diversity',
                              'readability',
                              'passive_voice',
                            ].map((metric) => {
                              const field =
                                DIMENSION_METRIC_MAP[metric as ScoreDimensionKey]
                              const bVal = (baseline?.[field] as number) ?? 0
                              const dVal =
                                (draftFingerprint?.[field] as number) ?? 0
                              const delta = dVal - bVal
                              const drifted = Math.abs(delta) >
                                (metric === 'passive_voice' || metric === 'lexical_diversity'
                                  ? 0.05
                                  : metric === 'readability'
                                    ? 1
                                    : 3)
                              return (
                                <tr
                                  key={metric}
                                  className={`border-b border-border ${
                                    drifted ? 'bg-destructive/10' : ''
                                  }`}
                                >
                                  <td className="py-2 text-xs font-medium">
                                    {DIMENSION_LABELS[metric as ScoreDimensionKey]}
                                  </td>
                                  <td className="py-2 text-right text-xs text-muted-foreground font-mono">
                                    {formatMetric(
                                      metric as ScoreDimensionKey,
                                      bVal,
                                    )}
                                  </td>
                                  <td className="py-2 text-right text-xs font-mono">
                                    {formatMetric(
                                      metric as ScoreDimensionKey,
                                      dVal,
                                    )}
                                  </td>
                                  <td className={`py-2 text-right text-xs font-mono ${
                                    drifted
                                      ? 'text-destructive font-bold'
                                      : 'text-muted-foreground'
                                    }`}>
                                    {delta >= 0 ? '+' : ''}{delta.toFixed(
                                      metric === 'passive_voice' || metric === 'lexical_diversity'
                                        ? 2
                                        : 1,
                                    )}
                                  </td>
                                </tr>
                              )
                            })}
                          </tbody>
                        </table>
                      </div>
                    </section>

                    {/* Rewrite deltas */}
                    {scoreResult.rewrite_deltas.length > 0 && (
                      <section className="space-y-3">
                        <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
                          {t('styleScorer.rewriteDeltas')}
                        </p>
                        <div className="space-y-1.5">
                          {scoreResult.rewrite_deltas.map((delta, i) => (
                            <div
                              key={i}
                              className="flex gap-2 p-2 rounded-lg bg-amber/50 border border-amber/100"
                            >
                              <AlertTriangle className="h-3 w-3 text-amber shrink-0" />
                              <p className="text-xs text-amber-foreground">
                                {delta}
                              </p>
                            </div>
                          ))}
                        </div>
                      </section>
                    )}

                    {/* Telemetry strip */}
                    <section className="pt-2 border-t border-border">
                      <p className="text-xs font-semibold text-muted-foreground mb-2">
                        {t('styleScorer.telemetry')}
                      </p>
                      <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
                        <div className="flex items-center gap-1">
                          <Zap className="h-3 w-3" />
                          <span>{t('styleScorer.provider')}:</span>
                          <span className="font-medium">
                            {scoreResult.telemetry.provider_used ?? '—'}
                          </span>
                        </div>
                        <div className="flex items-center gap-1">
                          <Play className="h-3 w-3" />
                          <span>{t('styleScorer.latency')}:</span>
                          <span className="font-medium">
                            {scoreResult.telemetry.latency_ms ?? '—'}ms
                          </span>
                        </div>
                      </div>

                      {/* Reasoning accordion */}
                      {scoreResult.rubric_evaluation.rationale && (
                        <div
                          className="border rounded-lg p-3 bg-muted/50 mt-3"
                          onClick={() => setShowReasoning(!showReasoning)}
                          role="button"
                          tabIndex={0}
                          aria-label={t('styleScorer.reasoning')}
                        >
                          <div className="flex items-center justify-between mb-2 cursor-pointer">
                            <span className="text-xs font-medium">
                              {t('styleScorer.reasoning')}
                            </span>
                            <ChevronRight
                              className={`h-3 w-3 transition-transform ${
                                showReasoning ? 'rotate-90' : ''
                              }`}
                            />
                          </div>
                          <p className="text-xs text-muted-foreground italic">
                            {scoreResult.rubric_evaluation.rationale}
                          </p>
                        </div>
                      )}
                    </section>
                  </CardContent>
                </Card>
              )}

              {/* Recent score runs */}
              {recentRuns.length > 0 && (
                <Card>
                  <CardHeader>
                    <CardTitle className="text-sm font-medium">
                      {t('styleScorer.recentRuns')}
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="p-3 space-y-2">
                    {recentRuns.slice(0, 5).map((run) => (
                      <div
                        key={run.id}
                        className="flex items-center justify-between px-3 py-2 rounded-lg border border-transparent hover:bg-muted cursor-pointer"
                        onClick={() => handleLoadRun(run)}
                      >
                        <div className="flex-1 min-w-0">
                          <span className="text-xs font-medium truncate block">
                            {t('styleScorer.scoredOn', {
                              date: run.created ?? '',
                            })}
                          </span>
                          <span className="text-[10px] text-muted-foreground block">
                            {t('styleScorer.overallScoreShort', {
                              score: Math.round(run.overall_score),
                            })}
                          </span>
                        </div>
                        <Badge
                          variant={
                            run.overall_score >= 75
                              ? 'default'
                              : run.overall_score >= 40
                                ? 'outline'
                                : 'destructive'
                          }
                          className="text-[10px]"
                        >
                          {Math.round(run.overall_score)}
                        </Badge>
                      </div>
                    ))}
                  </CardContent>
                </Card>
              )}
            </div>
          </div>

          {/* New profile dialog */}
          <Dialog open={profileDialogOpen} onOpenChange={setProfileDialogOpen}>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>{t('styleScorer.createProfileTitle')}</DialogTitle>
                <DialogDescription>
                  {t('styleScorer.createProfileDesc')}
                </DialogDescription>
              </DialogHeader>
              <div className="space-y-4">
                <Label>{t('styleScorer.profileName')}</Label>
                <Input
                  value={newProfileName}
                  onChange={(e) => setNewProfileName(e.target.value)}
                  placeholder={t('styleScorer.profileNamePlaceholder')}
                />
                <Label>{t('styleScorer.profileDescription')}</Label>
                <Input
                  value={newProfileDesc}
                  onChange={(e) => setNewProfileDesc(e.target.value)}
                  placeholder={t('styleScorer.profileDescriptionPlaceholder')}
                />
                <Label>{t('styleScorer.referenceSamples')}</Label>
                <Textarea
                  value={newProfileExemplars}
                  onChange={(e) => setNewProfileExemplars(e.target.value)}
                  placeholder={t('styleScorer.referenceSamplesPlaceholder')}
                  rows={4}
                />
                <p className="text-[10px] text-muted-foreground">
                  {t('styleScorer.referenceSamplesHint')}
                </p>
              </div>
              <DialogFooter>
                <Button variant="outline" onClick={() => setProfileDialogOpen(false)}>
                  {t('common.cancel')}
                </Button>
                <Button
                  onClick={handleCreateProfile}
                  disabled={
                    createProfile.isPending || !newProfileName.trim()
                  }
                >
                  {createProfile.isPending ? (
                    <Loader2 className="mr-2 h-3 w-3 animate-spin" />
                  ) : null}
                  {t('styleScorer.createProfileBtn')}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        </div>
      </div>
    </AppShell>
  )
}

function formatMetric(metric: ScoreDimensionKey, value: number): string {
  if (metric === 'passive_voice' || metric === 'lexical_diversity') {
    return (value * 100).toFixed(1) + '%'
  }
  if (metric === 'readability') {
    return value.toFixed(0)
  }
  return value.toFixed(1)
}
