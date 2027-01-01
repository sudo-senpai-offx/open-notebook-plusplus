'use client'

import { useCallback, useEffect, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { useTranslation } from '@/lib/hooks/use-translation'
import { trainingApi } from '@/lib/api/settings'
import { notebooksApi } from '@/lib/api/notebooks'
import type { SyntheticDataResponse, FormatInfo, TrainingRun } from '@/lib/types/training'
import type { NotebookResponse } from '@/lib/types/api'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Download, Sparkles } from 'lucide-react'
import { toast } from 'sonner'

export default function TrainingPage() {
  const { t } = useTranslation()
  const [notebooks, setNotebooks] = useState<NotebookResponse[]>([])
  const [formats, setFormats] = useState<FormatInfo[]>([])
  const [runs, setRuns] = useState<TrainingRun[]>([])
  const [selectedNotebook, setSelectedNotebook] = useState('')
  const [selectedFormat, setSelectedFormat] = useState('chatml')
  const [count, setCount] = useState(10)
  const [generating, setGenerating] = useState(false)
  const [result, setResult] = useState<SyntheticDataResponse | null>(null)
  const [loading, setLoading] = useState(true)

  const fetchAll = useCallback(async () => {
    setLoading(true)
    try {
      const [nbs, fmts, rns] = await Promise.all([
        notebooksApi.list(),
        trainingApi.formats(),
        trainingApi.listRuns(),
      ])
      setNotebooks(nbs)
      setFormats(fmts)
      setRuns(rns)
    } catch {
      // best effort — leave arrays empty
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchAll()
  }, [fetchAll])

  const handleGenerate = useCallback(async () => {
    if (!selectedNotebook) return
    setGenerating(true)
    setResult(null)
    try {
      const r = await trainingApi.generateSyntheticData({
        notebook_id: selectedNotebook,
        format: selectedFormat,
        count,
      })
      setResult(r)
      // Refresh run history (best effort)
      try {
        setRuns(await trainingApi.listRuns())
      } catch {
        // ignore — new run may not show until next load
      }
    } catch (err) {
      const e = err as { response?: { data?: { error?: string } } }
      toast.error(e.response?.data?.error || t('training.generateFailed'))
    } finally {
      setGenerating(false)
    }
  }, [selectedNotebook, selectedFormat, count, t])

  const handleDownload = useCallback(() => {
    if (!result) return
    const lines = result.examples.map(ex => JSON.stringify(ex)).join('\n')
    const blob = new Blob([lines + '\n'], { type: 'application/x-ndjson' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `training-${result.format}-${Date.now()}.jsonl`
    a.click()
    URL.revokeObjectURL(url)
  }, [result])

  if (loading) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <LoadingSpinner size="lg" />
        </div>
      </AppShell>
    )
  }

  const hasNotebooks = notebooks.length > 0

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6 max-w-4xl">
          <div>
            <h1 className="font-display text-2xl font-bold tracking-tight">
              {t('training.dataTitle')}
            </h1>
            <p className="text-muted-foreground mt-1">
              {t('training.dataDesc')}
            </p>
          </div>

          {!hasNotebooks && (
            <Card>
              <CardContent className="pt-6">
                <p className="text-muted-foreground text-center">
                  {t('training.noNotebooks')}
                </p>
              </CardContent>
            </Card>
          )}

          {hasNotebooks && (
            <>
              <Card>
                <CardHeader>
                  <CardTitle>{t('training.generate')}</CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                    <div className="md:col-span-2">
                      <label className="block text-sm font-medium mb-1">
                        {t('training.notebookLabel')}
                      </label>
                      <select
                        value={selectedNotebook}
                        onChange={(e) => setSelectedNotebook(e.target.value)}
                        className="w-full border rounded px-3 py-2 text-sm bg-background"
                      >
                        <option value="">{t('training.selectNotebook')}</option>
                        {notebooks.map((nb) => (
                          <option key={nb.id} value={nb.id}>
                            {nb.name}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="block text-sm font-medium mb-1">
                        {t('training.countLabel')}
                      </label>
                      <input
                        type="number"
                        min={1}
                        max={100}
                        value={count}
                        onChange={(e) => {
                          const n = parseInt(e.target.value, 10)
                          setCount(
                            Number.isFinite(n) ? Math.max(1, Math.min(100, n)) : 1,
                          )
                        }}
                        className="w-full border rounded px-3 py-2 text-sm bg-background"
                      />
                    </div>
                  </div>

                  <div>
                    <label className="block text-sm font-medium mb-1">
                      {t('training.formatLabel')}
                    </label>
                    <select
                      value={selectedFormat}
                      onChange={(e) => setSelectedFormat(e.target.value)}
                      className="w-full border rounded px-3 py-2 text-sm bg-background"
                    >
                      {formats.map((f) => (
                        <option key={f.id} value={f.id}>
                          {f.name}
                        </option>
                      ))}
                    </select>
                    {formats.find((f) => f.id === selectedFormat) && (
                      <p className="text-xs text-muted-foreground mt-1">
                        {formats.find((f) => f.id === selectedFormat)?.description}
                      </p>
                    )}
                  </div>

                  <div className="flex justify-end">
                    <Button
                      onClick={handleGenerate}
                      disabled={!selectedNotebook || generating}
                    >
                      <Sparkles className="h-4 w-4 mr-2" />
                      {generating ? t('training.generating') : t('training.generateBtn')}
                    </Button>
                  </div>
                </CardContent>
              </Card>

              {result && (
                <Card>
                  <CardHeader
                    className="flex flex-row items-center justify-between space-y-0"
                  >
                    <CardTitle>
                      {t('training.results')} ({result.returned_count})
                    </CardTitle>
                    <Button
                      onClick={handleDownload}
                      variant="outline"
                      size="sm"
                    >
                      <Download className="h-4 w-4 mr-1" />
                      {t('training.downloadJsonl')}
                    </Button>
                  </CardHeader>
                  <CardContent>
                    <pre className="text-xs bg-muted p-3 rounded overflow-x-auto max-h-96 overflow-y-auto whitespace-pre-wrap">
                      {result.examples
                        .slice(0, 5)
                        .map((ex) => JSON.stringify(ex, null, 2))
                        .join('\n\n')}
                    </pre>
                    {result.returned_count > 5 && (
                      <p className="text-xs text-muted-foreground mt-2">
                        {t('training.showingFirst', {
                          shown: 5,
                          total: result.returned_count,
                        })}
                      </p>
                    )}
                  </CardContent>
                </Card>
              )}

              {runs.length > 0 && (
                <Card>
                  <CardHeader>
                    <CardTitle>{t('training.history')}</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <div className="space-y-1">
                      {runs.slice(0, 10).map((run) => (
                        <div
                          key={run.id}
                          className="flex items-center justify-between text-sm border-b py-2 last:border-b-0"
                        >
                          <div>
                            <p className="font-medium">
                              {run.format} — {run.returned_count}
                              {t('training.examples')}
                            </p>
                            <p className="text-xs text-muted-foreground">
                              {new Date(run.created_at).toLocaleString()}
                              {run.model_used ? ` · ${run.model_used}` : ''}
                            </p>
                          </div>
                        </div>
                      ))}
                    </div>
                  </CardContent>
                </Card>
              )}
            </>
          )}
        </div>
      </div>
    </AppShell>
  )
}
