'use client'

import { useCallback, useEffect, useState } from 'react'
import { useParams, useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useTranslation } from '@/lib/hooks/use-translation'
import { courseApi } from '@/lib/api/course'
import type {
  CourseResponse,
  CourseModuleResponse,
} from '@/lib/types/course'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus, RefreshCw, Sparkles, Trash2 } from 'lucide-react'
import { toast } from 'sonner'

export default function CourseDetailPage() {
  const { t } = useTranslation()
  const params = useParams<{ id: string }>()
  const router = useRouter()
  const cid = params.id
  const [course, setCourse] = useState<CourseResponse | null>(null)
  const [modules, setModules] = useState<CourseModuleResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [creatingModule, setCreatingModule] = useState(false)
  const [moduleTitle, setModuleTitle] = useState('')
  const [moduleDesc, setModuleDesc] = useState('')

  const fetchAll = useCallback(async () => {
    setLoading(true)
    try {
      const [c, mods] = await Promise.all([courseApi.get(cid), courseApi.listModules(cid)])
      setCourse(c)
      setModules(mods)
    } catch {
      // handled by error state
    } finally {
      setLoading(false)
    }
  }, [cid])

  useEffect(() => {
    fetchAll()
  }, [fetchAll])

  const handleGenerate = useCallback(async () => {
    if (!course) return
    setGenerating(true)
    try {
      const result = await courseApi.generate({
        notebook_id: course.notebook_id || '',
        title: course.title,
      })
      setGenerating(false)
      toast.success(
        `Generated ${result.modules_created} modules, ${result.lessons_created} lessons`
      )
      fetchAll()
    } catch {
      toast.error(t('courses.createFailed'))
      setGenerating(false)
    }
  }, [course, fetchAll, t])

  const handleCreateModule = useCallback(async () => {
    if (!moduleTitle.trim()) return
    setCreatingModule(true)
    try {
      await courseApi.createModule(cid, {
        title: moduleTitle.trim(),
        description: moduleDesc.trim() || undefined,
      })
      setCreatingModule(false)
      setModuleTitle('')
      setModuleDesc('')
      fetchAll()
    } catch {
      toast.error(t('courses.createFailed'))
      setCreatingModule(false)
    }
  }, [cid, moduleTitle, moduleDesc, fetchAll, t])

  const handleDeleteCourse = useCallback(async () => {
    if (!window.confirm(t('courses.confirmDelete'))) return
    try {
      await courseApi.remove(cid)
      router.push('/courses')
    } catch {
      toast.error(t('courses.deleteFailed'))
    }
  }, [cid, router, t])

  const handleDeleteModule = useCallback(async (mid: string) => {
    if (!window.confirm(t('courses.confirmDelete'))) return
    try {
      await courseApi.removeModule(mid)
      fetchAll()
    } catch {
      toast.error(t('courses.deleteFailed'))
    }
  }, [fetchAll, t])

  if (loading || !course) {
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
        <div className="p-6 space-y-6 max-w-4xl">
          <div className="flex items-start justify-between gap-4">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {course.title}
              </h1>
              <p className="text-muted-foreground mt-1">
                {course.description || t('courses.desc')}
              </p>
              <span
                className={`text-xs font-medium rounded-full px-2 py-1 ${
                  course.status === 'published'
                    ? 'bg-green-100 text-green-700 border border-green-200'
                    : 'bg-muted/50 text-muted-foreground border border-muted/30'
                }`}
              >
                {course.status}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <Button
                onClick={handleGenerate}
                disabled={generating || !course.notebook_id}
                variant="outline"
              >
                <Sparkles className="h-4 w-4 mr-2" />
                {generating ? t('courses.generatingBtn') : t('courses.generateBtn')}
              </Button>
              <Button onClick={handleDeleteCourse} variant="destructive">
                <Trash2 className="h-4 w-4 mr-2" />
                {t('courses.delete')}
              </Button>
            </div>
          </div>

          {!course.notebook_id && (
            <Card>
              <CardContent className="pt-6">
                <p className="text-muted-foreground text-center">
                  {t('courses.noNotebook')}
                </p>
              </CardContent>
            </Card>
          )}

          <div className="space-y-3">
            <h2 className="text-lg font-semibold">
              {t('courses.lessons')} ({modules.length})
            </h2>
            {creatingModule && (
              <Card>
                <CardHeader>
                  <CardTitle>{t('courses.newModule')}</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div>
                      <label className="block text-sm font-medium mb-1">
                        {t('courses.createTitle')}
                      </label>
                      <Input
                        value={moduleTitle}
                        onChange={(e) => setModuleTitle(e.target.value)}
                        className="w-full border rounded px-3 py-2 text-sm bg-background"
                      />
                    </div>
                    <div>
                      <label className="block text-sm font-medium mb-1">
                        {t('courses.briefDesc')}
                      </label>
                      <Input
                        value={moduleDesc}
                        onChange={(e) => setModuleDesc(e.target.value)}
                        className="w-full border rounded px-3 py-2 text-sm bg-background"
                      />
                    </div>
                  </div>
                  <div className="flex justify-end gap-2 pt-4">
                    <Button variant="outline" onClick={() => setCreatingModule(false)} disabled={creatingModule}>
                      {t('courses.cancel')}
                    </Button>
                    <Button onClick={handleCreateModule} disabled={creatingModule}>
                      {creatingModule ? t('courses.creating') : t('courses.createModule')}
                    </Button>
                  </div>
                </CardContent>
              </Card>
            )}
            <Button
              onClick={() => setCreatingModule((v) => !v)}
              variant="outline"
              size="sm"
            >
              <Plus className="h-4 w-4 mr-2" />
              {t('courses.addModule')}
            </Button>
            {modules.length === 0 && !creatingModule ? (
              <Card>
                <CardContent className="pt-6">
                  <p className="text-muted-foreground text-center">
                    {t('courses.noLessons')}
                  </p>
                </CardContent>
              </Card>
            ) : (
              <div className="space-y-3">
                {modules.map((m) => (
                  <Card key={m.id} className="cursor-pointer hover:border-primary transition-colors">
                    <CardContent className="pt-4 pb-4" onClick={() => router.push(`/courses/${cid}/modules/${m.id}`)}>
                      <div className="flex items-start justify-between gap-4">
                        <div className="flex-1">
                          <h3 className="font-semibold text-lg">{m.title}</h3>
                          {m.description && (
                            <p className="text-sm text-muted-foreground mt-1">
                              {m.description}
                            </p>
                          )}
                          <p className="text-xs text-muted-foreground mt-2">
                            Ordinal: {m.ordinal}
                          </p>
                        </div>
                        <div className="flex items-center gap-2">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={(e) => {
                              e.stopPropagation()
                            }}
                          >
                            <RefreshCw className="h-4 w-4" />
                          </Button>
                          <Button
                            size="sm"
                            variant="destructive"
                            onClick={(e) => {
                              e.stopPropagation()
                              handleDeleteModule(m.id)
                            }}
                          >
                            <Trash2 className="h-4 w-4" />
                          </Button>
                        </div>
                      </div>
                    </CardContent>
                  </Card>
                ))}
              </div>
              )}
          </div>
        </div>
      </div>
    </AppShell>
  )
}
