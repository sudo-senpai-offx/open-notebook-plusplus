'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useTranslation } from '@/lib/hooks/use-translation'
import { timetableApi } from '@/lib/api/settings'
import type { TimetableBlockCreate, TimetableBlockResponse, BurnoutCheckResponse } from '@/lib/types/api'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus, Trash2, Edit2, Clock, Flame } from 'lucide-react'
import { toast } from 'sonner'

function formatTime(iso: string): string {
  const d = new Date(iso)
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

function formatDate(iso: string): string {
  const d = new Date(iso)
  return d.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' })
}

const ACTIVITY_LABELS: Record<string, string> = {
  study: 'timetable.activityStudy',
  flashcard: 'timetable.activityFlashcard',
  assessment: 'timetable.activityAssessment',
  break: 'timetable.activityBreak',
}

export default function TimetablePage() {
  const { t } = useTranslation()
  const [blocks, setBlocks] = useState<TimetableBlockResponse[]>([])
  const [burnout, setBurnout] = useState<BurnoutCheckResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [creating, setCreating] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [form, setForm] = useState<Partial<TimetableBlockCreate>>({})

  const fetchAll = useCallback(async () => {
    try {
      setBlocks(await timetableApi.list())
      const today = new Date().toISOString().split('T')[0]
      setBurnout(await timetableApi.burnoutCheck(today))
    } catch {
      setBlocks([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchAll()
  }, [fetchAll])

  const handleCreate = useCallback(async () => {
    if (!form.title?.trim()) return
    setCreating(true)
    try {
      await timetableApi.create({
        title: form.title.trim(),
        activity_type: (form.activity_type as 'study' | 'flashcard' | 'assessment' | 'break') || 'study',
        field: form.field || undefined,
        start_time: form.start_time || '',
        end_time: form.end_time || '',
        is_high_intensity: form.is_high_intensity || false,
      })
      setCreating(false)
      setForm({})
      setEditingId(null)
      fetchAll()
    } catch {
      toast.error(t('timetable.createFailed'))
      setCreating(false)
    }
  }, [form, fetchAll, t])

  const handleUpdate = useCallback(async (id: string) => {
    setCreating(true)
    try {
      // Find the current block values
      const block = blocks.find((b) => b.id === id)
      if (!block) return
      await timetableApi.update(id, {
        title: form.title?.trim() || block.title,
        activity_type: (form.activity_type as 'study' | 'flashcard' | 'assessment' | 'break') || block.activity_type,
        field: form.field || block.field || undefined,
        start_time: form.start_time || block.start_time,
        end_time: form.end_time || block.end_time,
        is_high_intensity: form.is_high_intensity ?? block.is_high_intensity,
      })
      setCreating(false)
      setForm({})
      setEditingId(null)
      fetchAll()
    } catch {
      toast.error(t('timetable.updateFailed'))
      setCreating(false)
    }
  }, [form, blocks, fetchAll, t])

  const handleDelete = useCallback(async (id: string) => {
    if (!window.confirm(t('timetable.confirmDelete'))) return
    try {
      await timetableApi.remove(id)
      setBlocks((prev) => prev.filter((b) => b.id !== id))
      if (editingId === id) setEditingId(null)
      fetchAll()
    } catch {
      toast.error(t('timetable.deleteFailed'))
    }
  }, [editingId, fetchAll, t])

  const handleEdit = (id: string) => {
    const block = blocks.find((b) => b.id === id)
    if (block) {
      setForm({
        title: block.title,
        activity_type: block.activity_type as 'study' | 'flashcard' | 'assessment' | 'break',
        field: block.field || undefined,
        start_time: block.start_time,
        end_time: block.end_time,
        is_high_intensity: block.is_high_intensity,
      })
      setEditingId(id)
    }
  }

  const handleCancel = useCallback(() => {
    setForm({})
    setEditingId(null)
  }, [])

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
          {/* Header */}
          <div className="flex items-start justify-between gap-4">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {t('timetable.title')}
              </h1>
              <p className="text-muted-foreground mt-1">
                {t('timetable.desc')}
              </p>
            </div>
            <Button
              onClick={() => {
                setForm({})
                setEditingId(null)
              }}
            >
              <Plus className="h-4 w-4 mr-1" />
              {t('timetable.addBlock')}
            </Button>
          </div>

          {/* Burnout guardrail */}
          {burnout && (
            <Card>
              <CardHeader className="flex flex-row items-center justify-between space-y-0 py-2">
                <CardTitle className="text-sm font-medium flex items-center gap-2">
                  <Flame className="h-4 w-4" />
                  {t('timetable.burnoutGuardrail')}
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2">
                <div className="flex items-center justify-between text-sm">
                  <span className="text-muted-foreground">
                    {t('timetable.highIntensityToday')}
                  </span>
                  <span className={burnout.overloaded ? 'text-destructive font-bold' : 'text-green-600 font-bold'}>
                    {burnout.high_intensity_hours} h
                  </span>
                </div>
                {burnout.overloaded && (
                  <div className="p-2 bg-destructive/10 border border-destructive/20 rounded text-destructive text-sm">
                    {burnout.message || t('timetable.burnoutWarning')}
                  </div>
                )}
              </CardContent>
            </Card>
          )}

          {/* Create / Edit form */}
          {editingId || creating ? (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">
                  {editingId ? t('timetable.editBlock') : t('timetable.addBlock')}
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                  <div className="col-span-3 md:col-span-2">
                    <Input
                      value={form.title || ''}
                      onChange={(e) => setForm({ ...form, title: e.target.value })}
                      placeholder={t('timetable.titlePlaceholder')}
                    />
                  </div>
                  <div>
                    <Input
                      value={form.activity_type || 'study'}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          activity_type: e.target.value as 'study' | 'flashcard' | 'assessment' | 'break',
                        })
                      }
                      placeholder="study"
                    />
                  </div>
                  <div>
                    <Input
                      type="datetime-local"
                      value={form.start_time || ''}
                      onChange={(e) => setForm({ ...form, start_time: e.target.value })}
                    />
                  </div>
                  <div>
                    <Input
                      type="datetime-local"
                      value={form.end_time || ''}
                      onChange={(e) => setForm({ ...form, end_time: e.target.value })}
                    />
                  </div>
                  <div className="flex items-end col-span-3 md:col-span-1">
                    <label className="flex items-center gap-2 text-sm cursor-pointer">
                      <input
                        type="checkbox"
                        checked={form.is_high_intensity || false}
                        onChange={(e) =>
                          setForm({ ...form, is_high_intensity: e.target.checked })
                        }
                      />
                      {t('timetable.highIntensity')}
                    </label>
                  </div>
                </div>
                <div className="flex justify-end gap-2 pt-4">
                  <Button
                    variant="outline"
                    onClick={handleCancel}
                    disabled={creating}
                  >
                    {t('timetable.cancel')}
                  </Button>
                  <Button onClick={() => editingId ? handleUpdate(editingId) : handleCreate()} disabled={creating}>
                    {creating ? t('timetable.saving') : editingId ? t('timetable.saveChanges') : t('timetable.createBlock')}
                  </Button>
                </div>
              </CardContent>
            </Card>
          ) : null}

          {/* Blocks list */}
          <div className="space-y-4">
            <h2 className="text-lg font-semibold">
              {t('timetable.blocks')} ({blocks.length})
            </h2>
            {blocks.length === 0 ? (
              <Card>
                <CardContent className="pt-6">
                  <p className="text-muted-foreground text-center">
                    {t('timetable.noBlocks')}
                  </p>
                </CardContent>
              </Card>
            ) : (
              <div className="space-y-3">
                {blocks.map((b) => (
                  <Card key={b.id} className="cursor-pointer hover:border-primary transition-colors">
                    <CardContent className="pt-4 pb-4">
                      <div className="flex items-start justify-between gap-4">
                        <div className="flex-1">
                          <div className="flex items-center gap-2 mb-1">
                            <span
                              className={`text-xs font-medium rounded-full px-2 py-1 ${
                                b.is_high_intensity
                                  ? 'bg-destructive/10 text-destructive border border-destructive/20'
                                  : 'bg-muted/50 text-muted-foreground border border-muted/30'
                              }`}
                            >
                              {b.is_high_intensity ? '⚡' : '•'}
                            </span>
                            <Clock className="h-4 w-4 text-muted-foreground" />
                            <span className="text-sm text-muted-foreground">
                              {formatDate(b.start_time)} • {formatTime(b.start_time)}
                            </span>
                            <span className="text-sm text-muted-foreground">
                              — {formatTime(b.end_time)}
                            </span>
                          </div>
                          <h3 className="font-semibold text-lg">{b.title}</h3>
                          <p className="text-sm text-muted-foreground">
                            {t(ACTIVITY_LABELS[b.activity_type] || 'timetable.activityStudy')}
                            {b.field ? ` • ${b.field}` : ''}
                          </p>
                        </div>
                        <div className="flex items-center gap-2">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={(e) => {
                              e.stopPropagation()
                              handleEdit(b.id)
                            }}
                          >
                            <Edit2 className="h-4 w-4" />
                          </Button>
                          <Button
                            size="sm"
                            variant="destructive"
                            onClick={(e) => {
                              e.stopPropagation()
                              handleDelete(b.id)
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
