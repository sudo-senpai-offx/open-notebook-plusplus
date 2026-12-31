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
    await podcastsApi.createEpisode(podcastId, {
      title: epTitle.trim(),
      transcript: epTranscript.trim() || undefined,
    })
    setCreating(false)
    setEpTitle('')
    setEpTranscript('')
    fetchAll()
  }, [epTitle, epTranscript, podcastId, fetchAll])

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
            <div className="space-y-3">
              {episodes.map((ep) => (
                <Card key={ep.id}>
                  <CardHeader>
                    <CardTitle className="flex items-center justify-between">
                      <span>{ep.title}</span>
                      <span className="text-xs font-normal text-muted-foreground">
                        {ep.status}
                      </span>
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-sm text-muted-foreground whitespace-pre-wrap">
                      {ep.transcript
                        ? ep.transcript.slice(0, 300) +
                          (ep.transcript.length > 300 ? '...' : '')
                        : t('podcasts.transcriptEmpty')}
                    </p>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </div>
      </div>
    </AppShell>
  )
}
