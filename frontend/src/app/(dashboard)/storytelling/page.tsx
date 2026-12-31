'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useTranslation } from '@/lib/hooks/use-translation'
import { storytellingApi } from '@/lib/api/storytelling'
import type { StorytellingSession } from '@/lib/types/storytelling'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus } from 'lucide-react'

export default function StorytellingPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const [sessions, setSessions] = useState<StorytellingSession[]>([])
  const [loading, setLoading] = useState(true)
  const [creating, setCreating] = useState(false)
  const [title, setTitle] = useState('')
  const [seedPrompt, setSeedPrompt] = useState('')

  const fetchSessions = useCallback(async () => {
    setLoading(true)
    try {
      setSessions(await storytellingApi.list())
    } catch {
      setSessions([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchSessions()
  }, [fetchSessions])

  const handleCreate = useCallback(async () => {
    if (!title.trim() || !seedPrompt.trim()) return
    const created = await storytellingApi.create({
      title: title.trim(),
      seed_prompt: seedPrompt.trim(),
    })
    setCreating(false)
    setTitle('')
    setSeedPrompt('')
    router.push(`/storytelling/${created.id}`)
  }, [title, seedPrompt, router])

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
                {t('storytelling.stories')}
              </h1>
              <p className="text-muted-foreground mt-1">
                {t('storytelling.desc')}
              </p>
            </div>
            <Button onClick={() => setCreating((v) => !v)}>
              <Plus className="h-4 w-4 mr-2" />
              {t('storytelling.createStoryBtn')}
            </Button>
          </div>

          {creating && (
            <Card>
              <CardHeader>
                <CardTitle>{t('storytelling.createSessionBtn')}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <Input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={t('storytelling.sessionTitleLabel')}
                />
                <Input
                  value={seedPrompt}
                  onChange={(e) => setSeedPrompt(e.target.value)}
                  placeholder={t('storytelling.sessionPremiseLabel')}
                />
                <div className="flex gap-2">
                  <Button onClick={handleCreate} disabled={!title.trim() || !seedPrompt.trim()}>
                    {t('storytelling.createBtn')}
                  </Button>
                  <Button variant="outline" onClick={() => setCreating(false)}>
                    {t('storytelling.cancelBtn')}
                  </Button>
                </div>
              </CardContent>
            </Card>
          )}

          {sessions.length === 0 && !creating ? (
            <Card>
              <CardContent className="pt-6">
                <p className="text-muted-foreground text-center">
                  {t('storytelling.noSessions')}
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
              {sessions.map((s) => (
                <Card
                  key={s.id}
                  className="cursor-pointer hover:border-primary"
                  onClick={() => router.push(`/storytelling/${s.id}`)}
                >
                  <CardHeader>
                    <CardTitle>{s.title}</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-sm text-muted-foreground">
                      {s.seed_prompt.slice(0, 100)}{
                        s.seed_prompt.length > 100 ? '…' : ''
                      }
                    </p>
                    <p className="text-xs text-muted-foreground mt-2">
                      {t('storytelling.nodes')}:{' '}
                      {s.beat_count}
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
