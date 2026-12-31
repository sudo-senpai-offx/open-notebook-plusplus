'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useTranslation } from '@/lib/hooks/use-translation'
import { podcastsApi } from '@/lib/api/podcasts'
import type { Podcast } from '@/lib/types/podcasts'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus } from 'lucide-react'

export default function PodcastsPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const [podcasts, setPodcasts] = useState<Podcast[]>([])
  const [loading, setLoading] = useState(true)
  const [creating, setCreating] = useState(false)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')

  const fetchPodcasts = useCallback(async () => {
    setLoading(true)
    try {
      setPodcasts(await podcastsApi.list())
    } catch {
      setPodcasts([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchPodcasts()
  }, [fetchPodcasts])

  const handleCreate = useCallback(async () => {
    if (!title.trim()) return
    const created = await podcastsApi.create({
      title: title.trim(),
      description: description.trim() || undefined,
    })
    setCreating(false)
    setTitle('')
    setDescription('')
    router.push(`/podcasts/${created.id}`)
  }, [title, description, router])

  if (loading) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <LoadingSpinner size="lg" />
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
                {t('podcasts.pageTitle')}
              </h1>
              <p className="text-muted-foreground mt-1">
                {t('podcasts.pageDesc')}
              </p>
            </div>
            <Button onClick={() => setCreating((v) => !v)}>
              <Plus className="h-4 w-4 mr-2" />
              {t('podcasts.newPodcast')}
            </Button>
          </div>

          {creating && (
            <Card>
              <CardHeader>
                <CardTitle>{t('podcasts.newPodcast')}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <Input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={t('podcasts.podcastTitlePlaceholder')}
                />
                <Input
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder={t('podcasts.podcastDescPlaceholder')}
                />
                <div className="flex gap-2">
                  <Button
                    onClick={handleCreate}
                    disabled={!title.trim()}
                  >
                    {t('podcasts.createBtn')}
                  </Button>
                  <Button variant="outline" onClick={() => setCreating(false)}>
                    {t('podcasts.cancelBtn')}
                  </Button>
                </div>
              </CardContent>
            </Card>
          )}

          {podcasts.length === 0 && !creating ? (
            <Card>
              <CardContent className="pt-6">
                <p className="text-muted-foreground text-center">
                  {t('podcasts.empty')}
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
              {podcasts.map((p) => (
                <Card
                  key={p.id}
                  className="cursor-pointer hover:border-primary"
                  onClick={() => router.push(`/podcasts/${p.id}`)}
                >
                  <CardHeader>
                    <CardTitle>{p.title}</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-sm text-muted-foreground">
                      {p.description || t('podcasts.emptyDescription')}
                    </p>
                    <p className="text-xs text-muted-foreground mt-2">
                      {t('podcasts.episodeCount', {
                        count: p.episode_count,
                      })}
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
