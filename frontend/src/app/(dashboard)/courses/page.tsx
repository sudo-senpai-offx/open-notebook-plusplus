'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useTranslation } from '@/lib/hooks/use-translation'
import { courseApi } from '@/lib/api/course'
import type { CourseResponse } from '@/lib/types/course'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus } from 'lucide-react'
import { toast } from 'sonner'

export default function CoursesPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const [courses, setCourses] = useState<CourseResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [creating, setCreating] = useState(false)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')

  const fetchAll = useCallback(async () => {
    setLoading(true)
    try {
      setCourses(await courseApi.list())
    } catch {
      setCourses([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchAll()
  }, [fetchAll])

  const handleCreate = useCallback(async () => {
    if (!title.trim()) return
    setCreating(true)
    try {
      const created = await courseApi.create({
        title: title.trim(),
        description: description.trim() || undefined,
      })
      setCreating(false)
      setTitle('')
      setDescription('')
      router.push(`/courses/${created.id}`)
    } catch {
      toast.error(t('courses.createFailed'))
      setCreating(false)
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
          <div className="flex items-start justify-between gap-4">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {t('courses.title')}
              </h1>
              <p className="text-muted-foreground mt-1">
                {t('courses.desc')}
              </p>
            </div>
            <Button onClick={() => setCreating((v) => !v)}>
              <Plus className="h-4 w-4 mr-2" />
              {t('courses.newCourse')}
            </Button>
          </div>

          {creating && (
            <Card>
              <CardHeader>
                <CardTitle>{t('courses.createDraft')}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-sm font-medium mb-1">
                      {t('courses.createTitle')}
                    </label>
                    <Input
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      placeholder={t('courses.topicPlaceholder')}
                      className="w-full border rounded px-3 py-2 text-sm bg-background"
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium mb-1">
                      {t('courses.notebook')}
                    </label>
                    <Input
                      value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      placeholder={t('courses.selectNotebook')}
                      className="w-full border rounded px-3 py-2 text-sm bg-background"
                    />
                  </div>
                </div>
                <div className="flex justify-end gap-2 pt-4">
                  <Button variant="outline" onClick={() => setCreating(false)} disabled={creating}>
                    {t('courses.cancel')}
                  </Button>
                  <Button onClick={handleCreate} disabled={creating}>
                    {creating ? t('courses.creating') : t('courses.createDraft')}
                  </Button>
                </div>
              </CardContent>
            </Card>
          )}

          {courses.length === 0 ? (
            <Card>
              <CardContent className="pt-6">
                <p className="text-muted-foreground text-center">
                  {t('courses.noCourses')}
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="space-y-3">
              {courses.map((c) => (
                <Card key={c.id} className="cursor-pointer hover:border-primary transition-colors">
                  <CardContent className="pt-4 pb-4" onClick={() => router.push(`/courses/${c.id}`)}>
                    <div className="flex items-start justify-between gap-4">
                      <div className="flex-1">
                        <span
                          className={`text-xs font-medium rounded-full px-2 py-1 ${
                            c.status === 'published'
                              ? 'bg-green-100 text-green-700 border border-green-200'
                              : 'bg-muted/50 text-muted-foreground border border-muted/30'
                          }`}
                        >
                          {c.status}
                        </span>
                        <h3 className="font-semibold text-lg mt-1">{c.title}</h3>
                        {c.description && (
                          <p className="text-sm text-muted-foreground mt-1">
                            {c.description}
                          </p>
                        )}
                        <p className="text-xs text-muted-foreground mt-2">
                          {c.notebook_id ? `Notebook: ${c.notebook_id}` : 'No notebook'}
                        </p>
                      </div>
                      <div className="text-right">
                        <p className="text-sm font-medium">
                          {new Date(c.updated_at).toLocaleDateString()}
                        </p>
                      </div>
                    </div>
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
