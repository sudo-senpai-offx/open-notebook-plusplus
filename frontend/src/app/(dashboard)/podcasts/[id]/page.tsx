'use client'

import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { useTranslation } from '@/lib/hooks/use-translation'
import { podcastsApi } from '@/lib/api/podcasts'
import type { Podcast, Episode } from '@/lib/types/podcasts'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus } from 'lucide-react'
import { toast } from 'sonner'

type GenState = {
  outlineDraft?: string
  outlineGenerating?: boolean
  transcriptGenerating?: boolean
  error?: string | null
}

function extractErrorMessage(err: unknown): string {
  const e = err as {
    response?: { data?: { error?: string; detail?: string } }
    message?: string
  }
  return (
    e.response?.data?.error ||
    e.response?.data?.detail ||
    e.message ||
    'Request failed'
  )
}

export default function PodcastDetailPage() {
  const { t } = useTranslation()
  const params = useParams<{ id: string }>()
  const podcastId = params.id
  const [podcast, setPodcast] = useState<Podcast | null>(null)
  const [episodes, setEpisodes] = useState<Episode[]>([])
  const [loading, setLoading] = useState(true)
  const [creating, setCreating] = useState(false)
  const [epTitle, setEpTitle] = useState('')
  const [epTranscript, setEpTranscript] = useState('')
  const [genStates, setGenStates] = useState<Record<string, GenState>>({})

  const getGen = (epId: string): GenState => genStates[epId] ?? {}

  const patchGen = useCallback((epId: string, patch: Partial<GenState>) => {
    setGenStates((prev) => ({
      ...prev,
      [epId]: { ...(prev[epId] ?? {}), ...patch },
    }))
  }, [])

  const updateEpisodeInList = useCallback((updated: Episode) => {
    setEpisodes((prev) => prev.map((e) => (e.id === updated.id ? updated : e)))
  }, [])

  const fetchAll = useCallback(async () => {
    setLoading(true)
    try {
      const [p, eps] = await Promise.all([
        podcastsApi.get(podcastId),
        podcastsApi.listEpisodes(podcastId),
      ])
      setPodcast(p)
      setEpisodes(eps)
    } catch {
      setPodcast(null)
      setEpisodes([])
    } finally {
      setLoading(false)
    }
  }, [podcastId])

  useEffect(() => {
    fetchAll()
  }, [fetchAll])

  const handleCreateEpisode = useCallback(async () => {
    if (!epTitle.trim()) return
    try {
      await podcastsApi.createEpisode(podcastId, {
        title: epTitle.trim(),
        transcript: epTranscript.trim() || undefined,
      })
      setCreating(false)
      setEpTitle('')
      setEpTranscript('')
      fetchAll()
    } catch (err) {
      toast.error(extractErrorMessage(err))
    }
  }, [epTitle, epTranscript, podcastId, fetchAll])

  const handleGenerateOutline = useCallback(
    async (ep: Episode) => {
      patchGen(ep.id, { outlineGenerating: true, error: null })
      try {
        const updated = await podcastsApi.generateOutline(ep.id)
        updateEpisodeInList(updated)
        patchGen(ep.id, { outlineGenerating: false, outlineDraft: undefined })
      } catch (err) {
        const msg = extractErrorMessage(err)
        patchGen(ep.id, { outlineGenerating: false, error: msg })
        toast.error(msg)
      }
    },
    [patchGen, updateEpisodeInList],
  )

  const handleSaveOutline = useCallback(
    async (ep: Episode) => {
      const draft = genStates[ep.id]?.outlineDraft
      if (draft === undefined || draft === (ep.outline ?? '')) return
      try {
        JSON.parse(draft)
      } catch {
        patchGen(ep.id, { error: t('podcasts.outlineInvalidJson') })
        return
      }
      try {
        const updated = await podcastsApi.updateEpisode(ep.id, { outline: draft })
        updateEpisodeInList(updated)
        patchGen(ep.id, { outlineDraft: undefined, error: null })
      } catch (err) {
        patchGen(ep.id, { error: extractErrorMessage(err) })
      }
    },
    [genStates, t, patchGen, updateEpisodeInList],
  )

  const handleGenerateTranscript = useCallback(
    async (ep: Episode) => {
      // Auto-save unsaved outline edits so transcript generation sees the edited version
      const draft = genStates[ep.id]?.outlineDraft
      if (draft !== undefined && draft !== (ep.outline ?? '')) {
        try {
          JSON.parse(draft)
        } catch {
          patchGen(ep.id, { error: t('podcasts.outlineInvalidJson') })
          return
        }
        try {
          const updated = await podcastsApi.updateEpisode(ep.id, { outline: draft })
          updateEpisodeInList(updated)
          patchGen(ep.id, { outlineDraft: undefined })
        } catch (err) {
          patchGen(ep.id, { error: extractErrorMessage(err) })
          return
        }
      }

      patchGen(ep.id, { transcriptGenerating: true, error: null })
      try {
        const updated = await podcastsApi.generateTranscript(ep.id)
        updateEpisodeInList(updated)
        patchGen(ep.id, { transcriptGenerating: false })
      } catch (err) {
        const msg = extractErrorMessage(err)
        patchGen(ep.id, { transcriptGenerating: false, error: msg })
        toast.error(msg)
      }
    },
    [genStates, t, patchGen, updateEpisodeInList],
  )

  if (loading) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <LoadingSpinner size="lg" />
        </div>
      </AppShell>
    )
  }

  if (!podcast) {
    return (
      <AppShell>
        <div className="p-6">
          <p className="text-muted-foreground">{t('podcasts.notFound')}</p>
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div>
            <h1 className="font-display text-2xl font-bold tracking-tight">
              {podcast.title}
            </h1>
            {podcast.description && (
              <p className="text-muted-foreground mt-1">
                {podcast.description}
              </p>
            )}
          </div>

          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold">{t('podcasts.episodes')}</h2>
            <Button onClick={() => setCreating((v) => !v)}>
              <Plus className="h-4 w-4 mr-2" />
              {t('podcasts.newEpisode')}
            </Button>
          </div>

          {creating && (
            <Card>
              <CardContent className="space-y-3 pt-4">
                <Input
                  value={epTitle}
                  onChange={(e) => setEpTitle(e.target.value)}
                  placeholder={t('podcasts.episodeTitlePlaceholder')}
                />
                <Textarea
                  value={epTranscript}
                  onChange={(e) => setEpTranscript(e.target.value)}
                  placeholder={t('podcasts.transcriptPlaceholder')}
                  rows={8}
                />
                <div className="flex gap-2">
                  <Button
                    onClick={handleCreateEpisode}
                    disabled={!epTitle.trim()}
                  >
                    {t('podcasts.createBtn')}
                  </Button>
                  <Button
                    variant="outline"
                    onClick={() => setCreating(false)}
                  >
                    {t('podcasts.cancelBtn')}
                  </Button>
                </div>
              </CardContent>
            </Card>
          )}

          {episodes.length === 0 && !creating ? (
            <Card>
              <CardContent className="pt-6">
                <p className="text-muted-foreground text-center">
                  {t('podcasts.episodesEmpty')}
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="space-y-4">
              {episodes.map((ep) => {
                const gen = getGen(ep.id)
                const outlineValue = gen.outlineDraft ?? ep.outline ?? ''
                const hasUnsavedOutline =
                  gen.outlineDraft !== undefined &&
                  gen.outlineDraft !== (ep.outline ?? '')

                return (
                  <Card key={ep.id}>
                    <CardHeader>
                      <CardTitle className="flex items-center justify-between">
                        <span>{ep.title}</span>
                        <span className="text-xs font-normal text-muted-foreground">
                          {ep.status}
                        </span>
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-4">
                      {/* Outline section */}
                      <div className="space-y-2">
                        <div className="flex items-center justify-between">
                          <h3 className="text-sm font-semibold">
                            {t('podcasts.outline')}
                          </h3>
                          {ep.outline ? (
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => handleGenerateOutline(ep)}
                              disabled={gen.outlineGenerating}
                            >
                              {gen.outlineGenerating
                                ? t('podcasts.generatingOutline')
                                : t('podcasts.regenerateOutline')}
                            </Button>
                          ) : (
                            <Button
                              size="sm"
                              onClick={() => handleGenerateOutline(ep)}
                              disabled={gen.outlineGenerating}
                            >
                              {gen.outlineGenerating
                                ? t('podcasts.generatingOutline')
                                : t('podcasts.generateOutline')}
                            </Button>
                          )}
                        </div>
                        {ep.outline ? (
                          <>
                            <Textarea
                              value={outlineValue}
                              onChange={(e) =>
                                patchGen(ep.id, {
                                  outlineDraft: e.target.value,
                                })}
                              rows={8}
                              className="font-mono text-xs"
                            />
                            <Button
                              size="sm"
                              onClick={() => handleSaveOutline(ep)}
                              disabled={!hasUnsavedOutline}
                            >
                              {t('podcasts.saveOutline')}
                            </Button>
                          </>
                        ) : null}
                      </div>

                      {/* Transcript section */}
                      <div className="space-y-2">
                        <div className="flex items-center justify-between">
                          <h3 className="text-sm font-semibold">
                            {t('podcasts.transcript')}
                          </h3>
                          {ep.transcript ? (
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => handleGenerateTranscript(ep)}
                              disabled={
                                gen.transcriptGenerating || !ep.outline
                              }
                            >
                              {gen.transcriptGenerating
                                ? t('podcasts.generatingTranscript')
                                : t('podcasts.regenerateTranscript')}
                            </Button>
                          ) : (
                            <>
                              <Button
                                size="sm"
                                onClick={() => handleGenerateTranscript(ep)}
                                disabled={
                                  gen.transcriptGenerating || !ep.outline
                                }
                              >
                                {gen.transcriptGenerating
                                  ? t('podcasts.generatingTranscript')
                                  : t('podcasts.generateTranscript')}
                              </Button>
                              {!ep.outline && (
                                <p className="text-xs text-muted-foreground">
                                  {t('podcasts.transcriptNeedsOutline')}
                                </p>
                              )}
                              {gen.transcriptGenerating && (
                                <p className="text-xs text-muted-foreground">
                                  {t('podcasts.transcriptWaitHint')}
                                </p>
                              )}
                            </>
                          )}
                        </div>
                        {ep.transcript ? (
                          <Textarea value={ep.transcript} readOnly rows={12} />
                        ) : null}
                      </div>
                    </CardContent>
                  </Card>
                )
              })}
            </div>
          )}
        </div>
      </div>
    </AppShell>
  )
}
