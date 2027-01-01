'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useTranslation } from '@/lib/hooks/use-translation'
import { assessmentsApi } from '@/lib/api/assessments'
import type { Assessment } from '@/lib/types/assessments'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus } from 'lucide-react'
import { toast } from 'sonner'

export default function AssessmentsPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const [assessments, setAssessments] = useState<Assessment[]>([])
  const [loading, setLoading] = useState(true)
  const [creating, setCreating] = useState(false)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')

  const fetchAll = useCallback(async () => {
    setLoading(true)
    try {
      setAssessments(await assessmentsApi.list())
    } catch {
      setAssessments([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchAll()
  }, [fetchAll])

  const handleCreate = useCallback(async () => {
    if (!title.trim()) return
    try {
      const created = await assessmentsApi.create({
        title: title.trim(),
        description: description.trim() || undefined,
      })
      setCreating(false)
      setTitle('')
      setDescription('')
      router.push(`/assessments/${created.id}`)
    } catch {
      toast.error(t('assessment.creationFailed'))
    }
  }, [title, description, router, t])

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
                {t('assessment.listTitle')}
              </h1>
              <p className="text-muted-foreground mt-1">
                {t('assessment.listDesc')}
              </p>
            </div>
            <Button onClick={() => setCreating((v) => !v)}>
              <Plus className="h-4 w-4 mr-2" />
              {t('assessment.new')}
            </Button>
          </div>

          {creating && (
            <Card>
              <CardHeader>
                <CardTitle>{t('assessment.new')}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <Input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={t('assessment.titlePlaceholder')}
                />
                <Input
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder={t('assessment.descriptionPlaceholder')}
                />
                <div className="flex gap-2">
                  <Button onClick={handleCreate} disabled={!title.trim()}>
                    {t('assessment.create')}
                  </Button>
                  <Button variant="outline" onClick={() => setCreating(false)}>
                    {t('assessment.cancel')}
                  </Button>
                </div>
              </CardContent>
            </Card>
          )}

          {assessments.length === 0 && !creating ? (
            <Card>
              <CardContent className="pt-6">
                <p className="text-muted-foreground text-center">
                  {t('assessment.empty')}
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
              {assessments.map((a) => (
                <Card
                  key={a.id}
                  className="cursor-pointer hover:border-primary"
                  onClick={() => router.push(`/assessments/${a.id}`)}
                >
                  <CardHeader>
                    <CardTitle>{a.title}</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-sm text-muted-foreground">
                      {a.description || t('assessment.noDescription')}
                    </p>
                    <p className="text-xs text-muted-foreground mt-2">
                      {t('assessment.questionCount', {
                        count: a.num_questions,
                      })} · {a.assessment_type}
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
