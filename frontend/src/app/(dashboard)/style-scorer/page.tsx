'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useTranslation } from '@/lib/hooks/use-translation'
import { styleApi } from '@/lib/api/style'
import type { StyleProfile } from '@/lib/types/style'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus } from 'lucide-react'

export default function StyleScorerPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const [profiles, setProfiles] = useState<StyleProfile[]>([])
  const [loading, setLoading] = useState(true)
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [sampleText, setSampleText] = useState('')

  const fetchProfiles = useCallback(async () => {
    setLoading(true)
    try {
      setProfiles(await styleApi.listProfiles())
    } catch {
      setProfiles([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchProfiles()
  }, [fetchProfiles])

  const handleCreate = useCallback(async () => {
    if (!name.trim()) return
    const created = await styleApi.createProfile({
      name: name.trim(),
      description: description.trim() || undefined,
      sample_text: sampleText.trim() || undefined,
    })
    setCreating(false)
    setName('')
    setDescription('')
    setSampleText('')
    fetchProfiles()
    router.push(`/style-scorer/${created.id}`)
  }, [name, description, sampleText, router, fetchProfiles])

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
                {t('styleScorer.title')}
              </h1>
              <p className="text-muted-foreground mt-1">
                {t('styleScorer.desc')}
              </p>
            </div>
            <Button onClick={() => setCreating((v) => !v)}>
              <Plus className="h-4 w-4 mr-2" />
              {t('styleScorer.createProfile')}
            </Button>
          </div>

          {creating && (
            <Card>
              <CardHeader>
                <CardTitle>{t('styleScorer.createProfile')}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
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
                <Input
                  value={sampleText}
                  onChange={(e) => setSampleText(e.target.value)}
                  placeholder={t('styleScorer.pasteReference')}
                />
                <div className="flex gap-2">
                  <Button
                    onClick={handleCreate}
                    disabled={!name.trim()}
                  >
                    {t('styleScorer.createBtn')}
                  </Button>
                  <Button variant="outline" onClick={() => setCreating(false)}>
                    {t('styleScorer.cancelBtn')}
                  </Button>
                </div>
              </CardContent>
            </Card>
          )}

          {profiles.length === 0 && !creating ? (
            <Card>
              <CardContent className="pt-6">
                <p className="text-muted-foreground text-center">
                  {t('styleScorer.noProfiles')}
                </p>
                <p className="text-xs text-muted-foreground text-center mt-2">
                  {t('styleScorer.noProfilesDesc')}
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
              {profiles.map((p) => (
                <Card
                  key={p.id}
                  className="cursor-pointer hover:border-primary"
                  onClick={() => router.push(`/style-scorer/${p.id}`)}
                >
                  <CardHeader>
                    <CardTitle>{p.name}</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-sm text-muted-foreground">
                      {p.description.slice(0, 100)}{p.description.length > 100 ? '…' : ''}
                    </p>
                    <p className="text-xs text-muted-foreground mt-1">
                      {p.sample_text.slice(0, 60)}{p.sample_text.length > 60 ? '…' : ''}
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
