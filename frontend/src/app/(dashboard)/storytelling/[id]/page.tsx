'use client'

import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { useTranslation } from '@/lib/hooks/use-translation'
import { storytellingApi } from '@/lib/api/storytelling'
import type { StorytellingSession, StorytellingBeat } from '@/lib/types/storytelling'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus } from 'lucide-react'
import { toast } from 'sonner'

type BeatGenState = {
  contentDraft?: string
  choiceTextDraft?: string
  generating?: boolean
  error?: string | null
}

function extractErrorMessage(err: unknown): string {
  const e = err as {
    response?: { data?: { error?: string; detail?: string } }
    message?: string
  }
  return e.response?.data?.error || e.response?.data?.detail || e.message || 'Request failed'
}

function buildTree(
  beats: StorytellingBeat[],
): { id: string; children: string[]; depth: number }[] {
  const childrenMap = new Map<string, string[]>()
  const roots: string[] = []
  const depthMap = new Map<string, number>()

  beats.forEach((b) => {
    if (b.parent_beat_id) {
      if (!childrenMap.has(b.parent_beat_id)) {
        childrenMap.set(b.parent_beat_id, [])
      }
      childrenMap.get(b.parent_beat_id)!.push(b.id)
    } else {
      roots.push(b.id)
    }
  })

  const computeDepth = (id: string): number => {
    if (depthMap.has(id)) return depthMap.get(id)!
    const beat = beats.find((b) => b.id === id)
    if (!beat || !beat.parent_beat_id) {
      depthMap.set(id, 0)
      return 0
    }
    const d = computeDepth(beat.parent_beat_id) + 1
    depthMap.set(id, d)
    return d
  }

  beats.forEach((b) => computeDepth(b.id))

  return beats.map((b) => ({
    id: b.id,
    children: childrenMap.get(b.id) || [],
    depth: depthMap.get(b.id) || 0,
  }))
}

export default function StorytellingDetailPage() {
  const { t } = useTranslation()
  const params = useParams<{ id: string }>()
  const sessionId = params.id
  const [session, setSession] = useState<StorytellingSession | null>(null)
  const [beats, setBeats] = useState<StorytellingBeat[]>([])
  const [loading, setLoading] = useState(true)
  const [creatingBeat, setCreatingBeat] = useState(false)
  const [beatContent, setBeatContent] = useState('')
  const [beatChoiceText, setBeatChoiceText] = useState('')
  const [beatStates, setBeatStates] = useState<Record<string, BeatGenState>>({})
  const [generatingRoot, setGeneratingRoot] = useState(false)
  const [generatingChildrenFor, setGeneratingChildrenFor] = useState<string | null>(
    null,
  )

  const getBeatState = (beatId: string): BeatGenState =>
    beatStates[beatId] ?? {}

  const patchBeatState = useCallback(
    (beatId: string, patch: Partial<BeatGenState>) => {
      setBeatStates((prev) => ({
        ...prev,
        [beatId]: { ...(prev[beatId] ?? {}), ...patch },
      }))
    },
    [],
  )

  const fetchAll = useCallback(async () => {
    setLoading(true)
    try {
      const [s, b] = await Promise.all([
        storytellingApi.get(sessionId),
        storytellingApi.listBeats(sessionId),
      ])
      setSession(s)
      setBeats(b)
    } catch {
      setSession(null)
      setBeats([])
    } finally {
      setLoading(false)
    }
  }, [sessionId])

  useEffect(() => {
    fetchAll()
  }, [fetchAll])

  const handleCreateBeat = useCallback(async () => {
    if (!beatContent.trim()) return
    try {
      await storytellingApi.createBeat(sessionId, {
        content: beatContent.trim(),
        choice_text: beatChoiceText.trim() || undefined,
      })
      setCreatingBeat(false)
      setBeatContent('')
      setBeatChoiceText('')
      fetchAll()
    } catch (err) {
      toast.error(extractErrorMessage(err))
    }
  }, [beatContent, beatChoiceText, sessionId, fetchAll])

  const handleGenerateRoot = useCallback(async () => {
    setGeneratingRoot(true)
    try {
      await storytellingApi.generateRoot(sessionId)
      await fetchAll()
    } catch {
      toast.error(t('storytelling.generateFailed'))
    } finally {
      setGeneratingRoot(false)
    }
  }, [sessionId, fetchAll, t])

  const handleGenerateChildren = useCallback(
    async (beatId: string) => {
      setGeneratingChildrenFor(beatId)
      try {
        await storytellingApi.generateChildren(beatId)
        await fetchAll()
      } catch {
        toast.error(t('storytelling.generateFailed'))
      } finally {
        setGeneratingChildrenFor(null)
      }
    },
    [fetchAll, t],
  )

  if (loading) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <LoadingSpinner size="lg" />
        </div>
      </AppShell>
    )
  }

  if (!session) {
    return (
      <AppShell>
        <div className="p-6">
          <p className="text-muted-foreground">{t('storytelling.notFound')}</p>
        </div>
      </AppShell>
    )
  }

  const tree = buildTree(beats)
  const hasRoot = beats.some((b) => b.parent_beat_id === null)

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div>
            <h1 className="font-display text-2xl font-bold tracking-tight">
              {session.title}
            </h1>
            <p className="text-muted-foreground mt-1">
              {session.seed_prompt}
            </p>
          </div>

          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold">{t('storytelling.beats')}</h2>
            <Button onClick={() => setCreatingBeat((v) => !v)}>
              <Plus className="h-4 w-4 mr-2" />
              {t('storytelling.newBeat')}
            </Button>
          </div>

          {creatingBeat && (
            <Card>
              <CardContent className="space-y-3 pt-4">
                <Input
                  value={beatContent}
                  onChange={(e) => setBeatContent(e.target.value)}
                  placeholder={t('storytelling.beatContentPlaceholder')}
                />
                <Input
                  value={beatChoiceText}
                  onChange={(e) => setBeatChoiceText(e.target.value)}
                  placeholder={t('storytelling.choiceTextPlaceholder')}
                />
                <div className="flex gap-2">
                  <Button
                    onClick={handleCreateBeat}
                    disabled={!beatContent.trim()}
                  >
                    {t('storytelling.createBtn')}
                  </Button>
                  <Button variant="outline" onClick={() => setCreatingBeat(false)}>
                    {t('storytelling.cancelBtn')}
                  </Button>
                </div>
              </CardContent>
            </Card>
          )}

          {!hasRoot ? (
            <Card>
              <CardContent className="pt-6 text-center space-y-3">
                <p className="text-muted-foreground">
                  {t('storytelling.noBeats')}
                </p>
                <Button
                  onClick={handleGenerateRoot}
                  disabled={generatingRoot}
                >
                  {generatingRoot
                    ? t('storytelling.generatingOpening')
                    : t('storytelling.generateOpening')}
                </Button>
              </CardContent>
            </Card>
          ) : beats.length === 0 && !creatingBeat ? (
            <Card>
              <CardContent className="pt-6">
                <p className="text-muted-foreground text-center">
                  {t('storytelling.beatsEmpty')}
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="space-y-3">
              {tree.map((tBeat) => {
                const beat = beats.find((b) => b.id === tBeat.id)
                const gen = getBeatState(tBeat.id)
                if (!beat) return null
                const indent = tBeat.depth * 24
                const isLeaf = tBeat.children.length === 0
                return (
                  <Card key={tBeat.id} style={{ marginLeft: indent }}>
                    <CardHeader>
                      <CardTitle className="flex items-center justify-between">
                        <span>{beat.content}</span>
                        {beat.choice_text && (
                          <span className="text-xs font-normal text-muted-foreground">
                            &quot;{beat.choice_text}&quot;
                          </span>
                        )}
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-2">
                      {tBeat.children.length > 0 && (
                        <div className="flex gap-2">
                          {tBeat.children.map((childId) => {
                            const child = beats.find((b) => b.id === childId)
                            return (
                              <Button
                                key={childId}
                                size="sm"
                                variant="outline"
                                asChild
                              >
                                <a href={`/storytelling/${sessionId}`}>
                                  {child?.content?.slice(0, 40)}{child?.content && child.content.length > 40 ? '…' : ''}
                                </a>
                              </Button>
                            )
                          })}
                        </div>
                      )}
                      {isLeaf && (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => handleGenerateChildren(beat.id)}
                          disabled={generatingChildrenFor === beat.id}
                        >
                          {generatingChildrenFor === beat.id
                            ? t('storytelling.generatingChoices')
                            : t('storytelling.generateChoices')}
                        </Button>
                      )}
                    </CardContent>
                  </Card>
                )
              })}
            </div>
          )}
        </div>
      </div>
    </AppShell>
  )
}
