'use client'

import { useCallback, useEffect, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useTranslation } from '@/lib/hooks/use-translation'
import { voicePacksApi } from '@/lib/api/voice_packs'
import type { VoicePackResponse, CreateVoicePackRequest } from '@/lib/types/voice_packs'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus, Trash2, Edit2 } from 'lucide-react'
import { toast } from 'sonner'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { ShieldAlert } from 'lucide-react'

export default function VoicePacksPage() {
  const { t } = useTranslation()
  const [packs, setPacks] = useState<VoicePackResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [creating, setCreating] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [form, setForm] = useState<Partial<CreateVoicePackRequest>>({})
  const [filterLanguage, setFilterLanguage] = useState('')
  const [filterGender, setFilterGender] = useState('')

  const fetchAll = useCallback(async () => {
    setLoading(true)
    try {
      const fetched = await voicePacksApi.list({
        language: filterLanguage || undefined,
        gender: filterGender || undefined,
      })
      setPacks(fetched)
    } catch {
      setPacks([])
    } finally {
      setLoading(false)
    }
  }, [filterLanguage, filterGender])

  useEffect(() => {
    fetchAll()
  }, [fetchAll])

  const handleCreate = useCallback(async () => {
    if (!form.name?.trim()) return
    setCreating(true)
    try {
      await voicePacksApi.create({
        name: form.name.trim(),
        description: form.description || undefined,
        voice_id: form.voice_id || '',
        language: form.language || 'en',
        gender: form.gender || 'neutral',
        sample_text: form.sample_text || undefined,
      })
      setCreating(false)
      setForm({})
      setEditingId(null)
      fetchAll()
    } catch {
      toast.error(t('voice_packs.createFailed'))
      setCreating(false)
    }
  }, [form, fetchAll, t])

  const handleUpdate = useCallback(async (id: string) => {
    setCreating(true)
    try {
      await voicePacksApi.update(id, {
        name: form.name?.trim() || undefined,
        description: form.description || undefined,
        voice_id: form.voice_id || undefined,
        language: form.language || undefined,
        gender: form.gender || undefined,
        sample_text: form.sample_text || undefined,
      })
      setCreating(false)
      setForm({})
      setEditingId(null)
      fetchAll()
    } catch {
      toast.error(t('voice_packs.updateFailed'))
      setCreating(false)
    }
  }, [form, fetchAll, t])

  const handleRemove = useCallback(async (id: string) => {
    if (!window.confirm(t('voice_packs.confirmDelete'))) return
    try {
      await voicePacksApi.remove(id)
      setPacks((prev) => prev.filter((p) => p.id !== id))
      if (editingId === id) setEditingId(null)
      fetchAll()
    } catch {
      toast.error(t('voice_packs.deleteFailed'))
    }
  }, [editingId, fetchAll, t])

  const handleEdit = (pack: VoicePackResponse) => {
    setForm({
      name: pack.name,
      description: pack.description || undefined,
      voice_id: pack.voice_id,
      language: pack.language,
      gender: pack.gender,
      sample_text: pack.sample_text || undefined,
    })
    setEditingId(pack.id)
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

  const filtered = packs.filter((p) => {
    if (filterLanguage && p.language !== filterLanguage) return false
    if (filterGender && p.gender !== filterGender) return false
    return true
  })

  const languages = [...new Set(packs.map((p) => p.language))].sort()
  const genders = [...new Set(packs.map((p) => p.gender))].sort()

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          {/* Honest banner — TTS not yet available */}
          <Alert variant="destructive">
            <ShieldAlert className="h-4 w-4" />
            <AlertTitle>{t('voice_packs.statusTitle')}</AlertTitle>
            <AlertDescription>
              {t('voice_packs.statusDesc')}
            </AlertDescription>
          </Alert>

          <div className="flex items-start justify-between gap-4">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {t('voice_packs.title')}
              </h1>
              <p className="text-muted-foreground mt-1">
                {t('voice_packs.desc')}
              </p>
            </div>
            <Button
              onClick={() => {
                setForm({})
                setEditingId(null)
              }}
            >
              <Plus className="h-4 w-4 mr-2" />
              {t('voice_packs.addPack')}
            </Button>
          </div>

          {/* Filters */}
          <div className="flex gap-4">
            <div className="flex items-center gap-2">
              <span className="text-sm text-muted-foreground">
                {t('voice_packs.filterLanguage')}
              </span>
              <div className="w-48">
                <Select
                  value={filterLanguage}
                  onValueChange={(v) => setFilterLanguage(v ?? '')}
                >
                  <SelectTrigger>
                    <SelectValue placeholder={t('voice_packs.allLanguages')} />
                  </SelectTrigger>
                  <SelectContent>
                    {languages.map((lang) => (
                      <SelectItem key={lang} value={lang}>
                        {lang}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <span className="text-sm text-muted-foreground">
                {t('voice_packs.filterGender')}
              </span>
              <div className="w-40">
                <Select
                  value={filterGender}
                  onValueChange={(v) => setFilterGender(v ?? '')}
                >
                  <SelectTrigger>
                    <SelectValue placeholder={t('voice_packs.allGenders')} />
                  </SelectTrigger>
                  <SelectContent>
                    {genders.map((gen) => (
                      <SelectItem key={gen} value={gen}>
                        {gen}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
          </div>

          {/* Create / Edit form */}
          {editingId || creating ? (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">
                  {editingId ? t('voice_packs.editPack') : t('voice_packs.addPack')}
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="col-span-2">
                    <Input
                      value={form.name || ''}
                      onChange={(e) => setForm({ ...form, name: e.target.value })}
                      placeholder={t('voice_packs.namePlaceholder')}
                      className="w-full border rounded px-3 py-2 text-sm bg-background"
                    />
                  </div>
                  <div>
                    <Input
                      value={form.voice_id || ''}
                      onChange={(e) => setForm({ ...form, voice_id: e.target.value })}
                      placeholder={t('voice_packs.voiceIdPlaceholder')}
                      className="w-full border rounded px-3 py-2 text-sm bg-background"
                    />
                  </div>
                  <div>
                    <Input
                      value={form.language || ''}
                      onChange={(e) => setForm({ ...form, language: e.target.value })}
                      placeholder="en"
                      className="w-full border rounded px-3 py-2 text-sm bg-background"
                    />
                  </div>
                  <div>
                    <Input
                      value={form.gender || ''}
                      onChange={(e) => setForm({ ...form, gender: e.target.value })}
                      placeholder="neutral"
                      className="w-full border rounded px-3 py-2 text-sm bg-background"
                    />
                  </div>
                  <div className="col-span-2">
                    <Input
                      value={form.description || ''}
                      onChange={(e) =>
                        setForm({ ...form, description: e.target.value })
                      }
                      placeholder={t('voice_packs.descriptionPlaceholder')}
                      className="w-full border rounded px-3 py-2 text-sm bg-background"
                    />
                  </div>
                  <div className="col-span-2">
                    <Input
                      value={form.sample_text || ''}
                      onChange={(e) =>
                        setForm({ ...form, sample_text: e.target.value })
                      }
                      placeholder={t('voice_packs.sampleTextPlaceholder')}
                      className="w-full border rounded px-3 py-2 text-sm bg-background"
                    />
                  </div>
                </div>
                <div className="flex justify-end gap-2 pt-4">
                  <Button
                    variant="outline"
                    onClick={handleCancel}
                    disabled={creating}
                  >
                    {t('voice_packs.cancel')}
                  </Button>
                  <Button
                    onClick={() => (editingId ? handleUpdate(editingId) : handleCreate())}
                    disabled={creating}
                  >
                    {creating
                      ? t('voice_packs.saving')
                      : editingId
                      ? t('voice_packs.saveChanges')
                      : t('voice_packs.createPack')}
                  </Button>
                </div>
              </CardContent>
            </Card>
          ) : null}

          {/* Packs list */}
          <div className="space-y-4">
            <h2 className="text-lg font-semibold">
              {t('voice_packs.packs')} ({filtered.length})
            </h2>
            {filtered.length === 0 ? (
              <Card>
                <CardContent className="pt-6">
                  <p className="text-muted-foreground text-center">
                    {t('voice_packs.noPacks')}
                  </p>
                </CardContent>
              </Card>
            ) : (
              <div className="space-y-3">
                {filtered.map((p) => (
                  <Card key={p.id} className="cursor-pointer hover:border-primary transition-colors">
                    <CardContent className="pt-4 pb-4">
                      <div className="flex items-start justify-between gap-4">
                        <div className="flex-1">
                          <div className="flex items-center gap-2 mb-1">
                            <span
                              className={`text-xs font-medium rounded-full px-2 py-1 ${
                                p.gender === 'female'
                                  ? 'bg-pink-100 text-pink-700 border border-pink-200'
                                  : p.gender === 'male'
                                  ? 'bg-blue-100 text-blue-700 border border-blue-200'
                                  : 'bg-muted/50 text-muted-foreground border border-muted/30'
                              }`}
                            >
                              {p.gender}
                            </span>
                            <span
                              className="text-xs font-medium rounded-full px-2 py-1 bg-muted/50 text-muted-foreground border border-muted/30"
                            >
                              {p.language}
                            </span>
                          </div>
                          <h3 className="font-semibold text-lg">{p.name}</h3>
                          {p.description && (
                            <p className="text-sm text-muted-foreground mt-1">
                              {p.description}
                            </p>
                          )}
                          <p className="text-xs text-muted-foreground mt-2">
                            Voice ID: {p.voice_id}
                          </p>
                        </div>
                        <div className="flex items-center gap-2">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={(e) => {
                              e.stopPropagation()
                              handleEdit(p)
                            }}
                          >
                            <Edit2 className="h-4 w-4" />
                          </Button>
                          <Button
                            size="sm"
                            variant="destructive"
                            onClick={(e) => {
                              e.stopPropagation()
                              handleRemove(p.id)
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
