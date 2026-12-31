'use client'

import { useCallback, useEffect, useState } from 'react'
import { useParams, useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { useTranslation } from '@/lib/hooks/use-translation'
import { styleApi } from '@/lib/api/style'
import type { StyleProfile, StyleScore, StyleBreakdown, ScoreStyleResponse } from '@/lib/types/style'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Trash2, RefreshCw } from 'lucide-react'
import { toast } from 'sonner'

export default function StyleScorerDetailPage() {
  const { t } = useTranslation()
  const params = useParams<{ id: string }>()
  const router = useRouter()
  const profileId = params.id
  const [profile, setProfile] = useState<StyleProfile | null>(null)
  const [scores, setScores] = useState<StyleScore[]>([])
  const [loading, setLoading] = useState(true)
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [sampleText, setSampleText] = useState('')
  const [draftContent, setDraftContent] = useState('')
  const [scoring, setScoring] = useState(false)
  const [result, setResult] = useState<ScoreStyleResponse | null>(null)

  const fetchProfile = useCallback(async () => {
    setLoading(true)
    try {
      setProfile(await styleApi.getProfile(profileId))
      setScores(await styleApi.listScores(profileId))
    } catch {
      setProfile(null)
      setScores([])
    } finally {
      setLoading(false)
    }
  }, [profileId])

  useEffect(() => {
    fetchProfile()
  }, [fetchProfile])

  const handleUpdateProfile = useCallback(async () => {
    if (!name.trim()) return
    setEditing(false)
    try {
      const updated = await styleApi.updateProfile(profileId, {
        name: name.trim(),
        description: description.trim() || undefined,
        sample_text: sampleText.trim() || undefined,
      })
      setProfile(updated)
      toast.success(t('styleScorer.profileSelected'))
    } catch {
      toast.error(t('styleScorer.failedToCreateSession'))
    }
  }, [profileId, name, description, sampleText, t])

  const handleScoreDraft = useCallback(async () => {
    if (!draftContent.trim()) return
    setScoring(true)
    setResult(null)
    try {
      const scored = await styleApi.scoreContent({
        profile_id: profileId,
        content: draftContent.trim(),
      })
      setResult(scored)
      setScores([scored, ...scores])
      toast.success(t('styleScorer.scoreAgainstProfile'))
    } catch {
      toast.error(t('styleScorer.failedToAdvance'))
    } finally {
      setScoring(false)
    }
  }, [profileId, draftContent, scores, t])

  const handleDeleteScore = useCallback(async (id: string) => {
    try {
      await styleApi.deleteScore(id)
      setScores(scores.filter((s) => s.id !== id))
      if (result?.id === id) setResult(null)
      toast.success('Score deleted')
    } catch {
      toast.error('Failed to delete score')
    }
  }, [scores, result])

  const handleDeleteProfile = useCallback(async () => {
    if (!window.confirm('Delete this profile and all its scores?')) return
    try {
      await styleApi.deleteProfile(profileId)
      router.push('/style-scorer')
    } catch {
      toast.error('Failed to delete profile')
    }
  }, [profileId, router])

  if (loading) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <LoadingSpinner size="lg" />
        </div>
      </AppShell>
    )
  }

  if (!profile) {
    return (
      <AppShell>
        <div className="p-6">
          <p className="text-muted-foreground">{t('storytelling.notFound')}</p>
        </div>
      </AppShell>
    )
  }

  const breakdown: StyleBreakdown | null = result
    ? JSON.parse(result.breakdown || '{}')
    : null

  const combinedPercent = Math.round((result?.combined_score ?? 0) * 100)
  const llmPercent = Math.round((result?.llm_score ?? 0) * 100)
  const detPercent = Math.round((result?.heuristic_score ?? 0) * 100)

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div className="flex items-center justify-between">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {profile.name}
              </h1>
              <p className="text-muted-foreground mt-1">
                {profile.description || t('styleScorer.noDescription')}
              </p>
            </div>
            <div className="flex gap-2">
              {editing ? (
                <div className="flex gap-2">
                  <Button onClick={handleUpdateProfile} disabled={!name.trim()}>
                    {t('styleScorer.createBtn')}
                  </Button>
                  <Button variant="outline" onClick={() => setEditing(false)}>
                    {t('styleScorer.cancelBtn')}
                  </Button>
                </div>
              ) : (
                <div className="flex gap-2">
                  <Button onClick={() => setEditing(true)}>
                    <RefreshCw className="h-4 w-4 mr-2" />
                    {t('styleScorer.createProfile')}
                  </Button>
                  <Button
                    variant="destructive"
                    size="sm"
                    onClick={handleDeleteProfile}
                  >
                    <Trash2 className="h-4 w-4 mr-2" />
                  </Button>
                </div>
              )}
            </div>
          </div>

          {editing && (
            <Card>
              <CardContent className="space-y-3 pt-4">
                <Input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder={t('styleScorer.profileManager')}
                />
                <Input
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Style description (optional)"
                />
                <Textarea
                  value={sampleText}
                  onChange={(e) => setSampleText(e.target.value)}
                  placeholder={t('styleScorer.pasteReference')}
                  className="min-h-[120px]"
                />
              </CardContent>
            </Card>
          )}

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center justify-between">
                <span>{t('styleScorer.draftScorer')}</span>
                <span className="text-xs text-muted-foreground">
                  {sampleText.trim() ? '' : t('styleScorer.noProfileSelected')}
                </span>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <Textarea
                value={draftContent}
                onChange={(e) => setDraftContent(e.target.value)}
                placeholder={t('styleScorer.pasteDraft')}
                className="min-h-[200px]"
                disabled={!sampleText.trim()}
              />
              <div className="flex gap-2">
                <Button
                  onClick={handleScoreDraft}
                  disabled={scoring || !draftContent.trim() || !sampleText.trim()}
                >
                  {scoring
                    ? t('styleScorer.scoring')
                    : t('styleScorer.scoreAgainstProfile')}
                </Button>
                <span className="text-xs text-muted-foreground ml-auto">
                  {sampleText.trim() ? '10–30s' : 'Add reference text first'}
                </span>
              </div>
            </CardContent>
          </Card>

          {result && (
            <Card>
              <CardHeader>
                <CardTitle>{t('styleScorer.scoreBreakdown')}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-3 gap-4 text-center">
                  <div>
                    <div className="text-2xl font-bold">{combinedPercent}/100</div>
                    <div className="text-xs text-muted-foreground">
                      {t('styleScorer.scoreLabel', { score: combinedPercent })}
                    </div>
                  </div>
                  <div>
                    <div className="text-2xl font-bold">{llmPercent}/100</div>
                    <div className="text-xs text-muted-foreground">{t('styleScorer.llm')}</div>
                  </div>
                  <div>
                    <div className="text-2xl font-bold">{detPercent}/100</div>
                    <div className="text-xs text-muted-foreground">{t('styleScorer.det')}</div>
                  </div>
                </div>

                <div className="space-y-2">
                  <div className="flex items-center justify-between text-sm">
                    <span className="text-muted-foreground">
                      {t('styleScorer.stylometricDelta')}
                    </span>
                    <span className="font-mono">
                      {breakdown ? breakdown.stylometricDelta.toFixed(3) : '—'}
                    </span>
                  </div>
                  {breakdown && (
                    <div className="grid grid-cols-2 gap-4 text-sm">
                      <div>
                        <div className="text-xs text-muted-foreground uppercase">
                          {t('styleScorer.avgSentenceLength')}
                        </div>
                        <div className="font-mono">
                          {breakdown.avgSentenceLength.toFixed(1)}
                        </div>
                      </div>
                      <div>
                        <div className="text-xs text-muted-foreground uppercase">
                          {t('styleScorer.typeTokenRatio')}
                        </div>
                        <div className="font-mono">
                          {breakdown.typeTokenRatio.toFixed(3)}
                        </div>
                      </div>
                      <div>
                        <div className="text-xs text-muted-foreground uppercase">
                          {t('styleScorer.readability')}
                        </div>
                        <div className="font-mono">
                          {breakdown.fleschKincaid.toFixed(1)}
                        </div>
                      </div>
                      <div>
                        <div className="text-xs text-muted-foreground uppercase">
                          {t('styleScorer.passiveVoice')}
                        </div>
                        <div className="font-mono">
                          {breakdown.passiveVoice.toFixed(3)}
                        </div>
                      </div>
                    </div>
                  )}
                </div>

                <div className="bg-muted p-3 rounded">
                  <p className="text-sm">{result.reasoning}</p>
                </div>
              </CardContent>
            </Card>
          )}

          <Card>
            <CardHeader>
              <CardTitle>{t('styleScorer.loadRecent')}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              {scores.length === 0 ? (
                <p className="text-xs text-muted-foreground text-center">
                  No scores yet
                </p>
              ) : (
                <div className="space-y-2">
                  {scores.map((s) => (
                    <div
                      key={s.id}
                      className="flex items-center justify-between p-2 bg-muted rounded"
                    >
                      <div className="flex-1">
                        <div className="text-sm font-medium">
                          {Math.round(s.combined_score * 100)}/100
                        </div>
                        <div className="text-xs text-muted-foreground truncate max-w-[200px]">
                          {s.content.slice(0, 60)}{s.content.length > 60 ? '…' : ''}
                        </div>
                        <div className="text-xs text-muted-foreground">
                          {new Date(s.created_at).toLocaleDateString()}
                        </div>
                      </div>
                      <Button
                        size="sm"
                        variant="destructive"
                        onClick={() => handleDeleteScore(s.id)}
                      >
                        <Trash2 className="h-3 w-3" />
                      </Button>
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </AppShell>
  )
}
