'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  CardDescription,
  CardFooter,
} from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Badge } from '@/components/ui/badge'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import {
  flashcardsApi,
  type Flashcard,
  type FlashcardStatus,
  type FlashcardCreate,
  type FlashcardGenerateRequest,
  type FlashcardAnalytics,
  type GeneratedDraftCard,
} from '@/lib/api/flashcards'
import { useNotebooks } from '@/lib/hooks/use-notebooks'
import { useSources } from '@/lib/hooks/use-sources'
import { useTranslation } from '@/lib/hooks/use-translation'
import { useToast } from '@/lib/hooks/use-toast'
import {
  Plus,
  Trash2,
  RefreshCw,
  Check,
  X,
  Mic,
  Download,
  RefreshCw as RefreshIcon,
} from 'lucide-react'
import { cn } from '@/lib/utils'

type View = 'browse' | 'create' | 'generate' | 'export' | 'analytics'

export default function FlashcardsPage() {
  const { t } = useTranslation()
  const { toast } = useToast()
  const [view, setView] = useState<View>('browse')
  const [cards, setCards] = useState<Flashcard[]>([])
  const [loading, setLoading] = useState(false)
  const [_filterStatus, setFilterStatus] = useState<FlashcardStatus | 'all'>('all')
  const [newCard, setNewCard] = useState<FlashcardCreate>({
    model: 'basic',
    front: '',
    back: '',
    tags: [],
  })
  const [generateText, setGenerateText] = useState('')
  const [generateCount, setGenerateCount] = useState(10)
  const [generateResult, setGenerateResult] = useState<{
    ok: boolean
    cards: GeneratedDraftCard[]
    count: number
    error?: string
    provider_used?: string | null
    artifact_tier_used?: string | null
    latency_ms?: number | null
    skipped_duplicates: number
  } | null>(null)

  // Notebooks & sources for generate tab
  const { data: notebooks = [], isLoading: isLoadingNotebooks } = useNotebooks()
  const [selectedNotebookId, setSelectedNotebookId] = useState<string>('')
  const { data: sources = [], isLoading: isLoadingSources } = useSources(
    selectedNotebookId || undefined
  )
  const [selectedSourceId, setSelectedSourceId] = useState<string>('')
  const [artifactTier, setArtifactTier] = useState<'auto' | 'dense_facts' | 'raw' | 'hierarchical_summary'>(
    'dense_facts'
  )
  const [cardStyle, setCardStyle] = useState<'basic' | 'cloze' | 'mixed'>('basic')

  // Analytics state
  const [analytics, setAnalytics] = useState<FlashcardAnalytics | null>(null)
  const [analyticsNotebookId, setAnalyticsNotebookId] = useState<string>('')
  const [isLoadingAnalytics, setIsLoadingAnalytics] = useState(false)

  // Edit dialog state
  const [editCardId, setEditCardId] = useState<string | null>(null)
  const [editFront, setEditFront] = useState('')
  const [editBack, setEditBack] = useState('')
  const [editCloze, setEditCloze] = useState('')

  const loadCards = useCallback(async () => {
    setLoading(true)
    try {
      const data = await flashcardsApi.list()
      setCards(data)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadCards()
  }, [loadCards])

  const statusCounts = {
    draft: cards.filter((c) => c.status === 'draft').length,
    approved: cards.filter((c) => c.status === 'approved').length,
    suspended: cards.filter((c) => c.status === 'suspended').length,
    tombstoned: cards.filter((c) => c.status === 'tombstoned').length,
  }

  const filteredCards = cards.filter((c) =>
    _filterStatus === 'all' || c.status === _filterStatus
  )

  const handleCreate = async () => {
    if (newCard.model === 'basic' && (!newCard.front || !newCard.front.trim())) return
    if (newCard.model === 'cloze' && (!newCard.cloze_text || !newCard.cloze_text.trim())) return
    setLoading(true)
    try {
      await flashcardsApi.create(newCard)
      setNewCard({ model: 'basic', front: '', back: '', tags: [] })
      void loadCards()
    } finally {
      setLoading(false)
    }
  }

  const handleApprove = async (cardId: string) => {
    try {
      await flashcardsApi.approve(cardId)
      void loadCards()
    } catch {
      // error handled by toast
    }
  }

  const handleReject = async (cardId: string) => {
    if (!window.confirm(t('flashcards.rejectConfirm'))) return
    try {
      await flashcardsApi.reject(cardId)
      void loadCards()
    } catch {
      // error handled by toast
    }
  }

  const handleTombstone = async (cardId: string) => {
    if (!window.confirm(t('flashcards.tombstoneConfirm'))) return
    try {
      await flashcardsApi.tombstone(cardId)
      void loadCards()
    } catch {
      // error handled by toast
    }
  }

  const handleSuspend = async (cardId: string, reason?: string) => {
    try {
      await flashcardsApi.suspend(cardId, reason)
      void loadCards()
      setAnalytics(null)
      void loadAnalytics()
    } catch {
      // error handled by toast
    }
  }

  const handleUnsuspend = async (cardId: string) => {
    try {
      await flashcardsApi.unsuspend(cardId)
      void loadCards()
      setAnalytics(null)
      void loadAnalytics()
    } catch {
      // error handled by toast
    }
  }

  const handleGenerate = async () => {
    if (!generateText.trim()) return
    setLoading(true)
    try {
      const result = await flashcardsApi.generate({
        notebook_id: selectedNotebookId || '',
        source_id: selectedSourceId || undefined,
        source_text: generateText,
        language: 'en',
        card_type: cardStyle === 'mixed' ? 'basic' : cardStyle,
        count: generateCount,
        artifact_tier: artifactTier,
      } as FlashcardGenerateRequest)
      setGenerateResult(result)
    } finally {
      setLoading(false)
    }
  }

  const loadAnalytics = useCallback(async () => {
    setIsLoadingAnalytics(true)
    try {
      const data = await flashcardsApi.getAnalytics(analyticsNotebookId || undefined)
      setAnalytics(data)
    } finally {
      setIsLoadingAnalytics(false)
    }
  }, [analyticsNotebookId])

  // Auto-load analytics when the analytics tab is active
  useEffect(() => {
    if (view === 'analytics') {
      void loadAnalytics()
    }
  }, [view, loadAnalytics])

  const handleApproveDraft = async (card: GeneratedDraftCard) => {
    try {
      // Approve the draft card by ID via the existing approve endpoint
      await flashcardsApi.approve(card.id)
      setGenerateResult((prev) =>
        prev
          ? {
              ...prev,
              cards: prev.cards.filter((c) => c.id !== card.id),
              count: prev.cards.filter((c) => c.id !== card.id).length,
            }
          : null
      )
      void loadCards()
      toast({ title: t('common.success'), description: t('flashcards.approveSuccess') })
    } catch {
      toast({ title: t('common.error'), description: t('flashcards.approveFailed'), variant: 'destructive' })
    }
  }

  const handleEditDraft = (card: GeneratedDraftCard) => {
    setEditCardId(card.id)
    setEditFront(card.front ?? '')
    setEditBack(card.back ?? '')
    setEditCloze(card.cloze_text ?? '')
  }

  const handleSaveEditDraft = async () => {
    if (!editCardId) return
    try {
      await flashcardsApi.update(editCardId, {
        front: editFront || undefined,
        back: editBack || undefined,
        cloze_text: editCloze || undefined,
      })
      await flashcardsApi.approve(editCardId)
      setGenerateResult((prev) =>
        prev
          ? {
              ...prev,
              cards: prev.cards.filter((c) => c.id !== editCardId),
              count: prev.cards.filter((c) => c.id !== editCardId).length,
            }
          : null
      )
      setEditCardId(null)
      setEditFront('')
      setEditBack('')
      setEditCloze('')
      void loadCards()
      toast({ title: t('common.success'), description: t('flashcards.approveSuccess') })
    } catch {
      toast({ title: t('common.error'), description: t('flashcards.editFailed'), variant: 'destructive' })
    }
  }

  const handleRejectDraft = async (card: GeneratedDraftCard) => {
    try {
      await flashcardsApi.reject(card.id)
      setGenerateResult((prev) =>
        prev
          ? {
              ...prev,
              cards: prev.cards.filter((c) => c.id !== card.id),
              count: prev.cards.filter((c) => c.id !== card.id).length,
            }
          : null
      )
      toast({ title: t('common.success'), description: t('flashcards.rejectSuccess') })
    } catch {
      toast({ title: t('common.error'), description: t('flashcards.rejectFailed'), variant: 'destructive' })
    }
  }

  const handleExport = async () => {
    try {
      const blob = await flashcardsApi.export()
      const url = URL.createObjectURL(blob as unknown as Blob)
      const a = document.createElement('a')
      a.href = url
      a.download = 'open-notebook-flashcards.apkg'
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
    } catch {
      // error handled by toast
    }
  }

  const handleBulkApprove = async () => {
    if (!generateResult?.cards.length) return
    setLoading(true)
    try {
      for (const card of generateResult.cards) {
        await flashcardsApi.approve(card.id)
      }
      setGenerateResult(null)
      void loadCards()
      toast({
        title: t('common.success'),
        description: t('flashcards.bulkApproveSuccess', { count: generateResult.cards.length }),
      })
    } catch {
      toast({ title: t('common.error'), description: t('flashcards.bulkApproveFailed'), variant: 'destructive' })
    } finally {
      setLoading(false)
    }
  }

  const dueAndOverdue =
    (analytics?.due_breakdown?.due_today ?? 0) +
    (analytics?.due_breakdown?.overdue ?? 0)

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div className="flex items-center justify-between">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {t('flashcards.title')}
              </h1>
              <p className="text-muted-foreground">{t('flashcards.desc')}</p>
            </div>
            <div className="flex gap-2">
              <Button onClick={() => setView('create')}>
                <Plus className="mr-2 h-4 w-4" />
                {t('flashcards.newCard')}
              </Button>
              <Button onClick={() => setView('generate')}>
                <Mic className="mr-2 h-4 w-4" />
                {t('flashcards.generateWithAI')}
              </Button>
              <Button onClick={() => setView('export')} variant="outline">
                <Download className="mr-2 h-4 w-4" />
                {t('flashcards.exportApkg')}
              </Button>
              <Button onClick={() => setView('analytics')} variant="outline">
                <RefreshIcon className="mr-2 h-4 w-4" />
                {t('flashcards.analyticsTab')}
              </Button>
            </div>
          </div>

          {/* Status overview */}
          <div className="grid grid-cols-3 gap-4">
            <Card>
              <CardContent className="p-4">
                <div className="flex items-center justify-between">
                  <div>
                    <p className="text-xs text-muted-foreground">{t('flashcards.drafts')}</p>
                    <p className="text-2xl font-bold">{statusCounts.draft}</p>
                  </div>
                  <Badge variant="outline">draft</Badge>
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <div className="flex items-center justify-between">
                  <div>
                    <p className="text-xs text-muted-foreground">{t('flashcards.approved')}</p>
                    <p className="text-2xl font-bold">{statusCounts.approved}</p>
                  </div>
                  <Badge variant="secondary">approved</Badge>
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <div className="flex items-center justify-between">
                  <div>
                    <p className="text-xs text-muted-foreground">{t('flashcards.tombstoned')}</p>
                    <p className="text-2xl font-bold">{statusCounts.tombstoned}</p>
                  </div>
                  <Badge variant="destructive">tombstoned</Badge>
                </div>
              </CardContent>
            </Card>
          </div>

          <Tabs defaultValue="browse" value={view} onValueChange={(v) => setView(v as View)}>
            <TabsList className="grid w-full grid-cols-5">
              <TabsTrigger value="browse">{t('flashcards.browse')}</TabsTrigger>
              <TabsTrigger value="create">{t('flashcards.create')}</TabsTrigger>
              <TabsTrigger value="generate">{t('flashcards.generate')}</TabsTrigger>
              <TabsTrigger value="export">{t('flashcards.export')}</TabsTrigger>
              <TabsTrigger value="analytics">{t('flashcards.analyticsTab')}</TabsTrigger>
            </TabsList>

            {/* Browse */}
            <TabsContent value="browse">
              <div className="space-y-4">
                <div className="flex items-center gap-4">
                  <Select
                    defaultValue="all"
                    onValueChange={(v) => setFilterStatus(v as FlashcardStatus | 'all')}
                  >
                    <SelectTrigger>
                      <SelectValue placeholder={t('flashcards.filterByStatus')} />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">{t('common.all')}</SelectItem>
                      <SelectItem value="draft">{t('flashcards.drafts')}</SelectItem>
                      <SelectItem value="approved">{t('flashcards.approved')}</SelectItem>
                      <SelectItem value="tombstoned">{t('flashcards.tombstoned')}</SelectItem>
                    </SelectContent>
                  </Select>
                  <Button onClick={() => void loadCards()} size="sm">
                    <RefreshCw className="mr-2 h-4 w-4" />
                    {t('flashcards.refresh')}
                  </Button>
                </div>

                {loading ? (
                  <p className="text-sm text-muted-foreground">{t('common.loading')}</p>
                ) : filteredCards.length === 0 ? (
                  <div className="text-center py-12 text-muted-foreground">
                    <p>{t('flashcards.noFlashcards')}</p>
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-sm text-left">
                      <thead>
                        <tr className="border-b border-border">
                          <th className="pb-3 text-muted-foreground">{t('flashcards.front')}</th>
                          <th className="pb-3 text-muted-foreground">{t('flashcards.back')}</th>
                          <th className="pb-3 text-muted-foreground">{t('flashcards.model')}</th>
                          <th className="pb-3 text-muted-foreground">{t('flashcards.tags')}</th>
                          <th className="pb-3 text-muted-foreground">{t('flashcards.status')}</th>
                          <th className="pb-3 text-muted-foreground text-right">
                            {t('flashcards.actions')}
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredCards.map((card) => (
                          <tr key={card.id} className="border-b border-border hover:bg-accent/50">
                            <td className="py-3">
                              {card.model === 'cloze' ? card.cloze_text : card.front} || '-'
                            </td>
                            <td className="py-3">
                              {card.model === 'cloze' ? t('flashcards.cloze') : card.back || '-'}
                            </td>
                            <td className="py-3">{card.model}</td>
                            <td className="py-3">
                              {card.tags.length > 0 ? card.tags.join(', ') : '-'}
                            </td>
                            <td className="py-3">{statusBadge(card.status)}</td>
                            <td className="py-3 text-right flex gap-2 justify-end">
                              {card.status === 'draft' && (
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => handleApprove(card.id)}
                                >
                                  <Check className="mr-1 h-4 w-4" />
                                  {t('flashcards.approve')}
                                </Button>
                              )}
                              {card.status === 'draft' && (
                                <Button
                                  size="sm"
                                  variant="destructive"
                                  onClick={() => handleReject(card.id)}
                                >
                                  <X className="mr-1 h-4 w-4" />
                                  {t('flashcards.reject')}
                                </Button>
                              )}
                              {card.status === 'approved' && (
                                <Button
                                  size="sm"
                                  variant="destructive"
                                  onClick={() => handleTombstone(card.id)}
                                >
                                  <Trash2 className="mr-1 h-4 w-4" />
                                  {t('flashcards.tombstone')}
                                </Button>
                              )}
                              {card.status === 'suspended' && (
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => handleUnsuspend(card.id)}
                                >
                                  {t('flashcards.unsuspend')}
                                </Button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </TabsContent>

            {/* Create */}
            <TabsContent value="create">
              <Card>
                <CardHeader>
                  <CardTitle>{t('flashcards.createCard')}</CardTitle>
                  <CardDescription>{t('flashcards.authorFlashcard')}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <Select
                    defaultValue="basic"
                    onValueChange={(v) =>
                      setNewCard({ ...newCard, model: v as 'basic' | 'cloze' })
                    }
                  >
                    <SelectTrigger>
                      <SelectValue placeholder={t('flashcards.cardType')} />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="basic">{t('flashcards.basic')}</SelectItem>
                      <SelectItem value="cloze">{t('flashcards.cloze')}</SelectItem>
                    </SelectContent>
                  </Select>

                  {newCard.model === 'basic' ? (
                    <>
                      <div className="space-y-2">
                        <label className="text-xs font-medium text-muted-foreground">
                          {t('flashcards.frontLabel')}
                        </label>
                        <Input
                          placeholder={t('flashcards.frontPlaceholder')}
                          value={newCard.front ?? ''}
                          onChange={(e) =>
                            setNewCard({ ...newCard, front: e.target.value })}
                        />
                      </div>
                      <div className="space-y-2">
                        <label className="text-xs font-medium text-muted-foreground">
                          {t('flashcards.backLabel')}
                        </label>
                        <Input
                          placeholder={t('flashcards.backPlaceholder')}
                          value={newCard.back ?? ''}
                          onChange={(e) =>
                            setNewCard({ ...newCard, back: e.target.value })}
                        />
                      </div>
                    </>
                  ) : (
                    <div className="space-y-2">
                      <label className="text-xs font-medium text-muted-foreground">
                        {t('flashcards.clozeLabel')}
                      </label>
                      <Textarea
                        placeholder={t('flashcards.clozePlaceholder')}
                        value={newCard.cloze_text ?? ''}
                        onChange={(e) =>
                          setNewCard({ ...newCard, cloze_text: e.target.value })}
                        className="h-32"
                      />
                    </div>
                  )}

                  <div className="space-y-2">
                    <label className="text-xs font-medium text-muted-foreground">
                      {t('flashcards.tagsLabel')}
                    </label>
                    <Input
                      placeholder={t('flashcards.tagsPlaceholder')}
                      value={newCard.tags?.join(', ') ?? ''}
                      onChange={(e) => {
                        setNewCard({
                          ...newCard,
                          tags: e.target.value
                            .split(',')
                            .map((s) => s.trim())
                            .filter(Boolean),
                        })
                      }}
                    />
                  </div>

                  <Button
                    onClick={handleCreate}
                    disabled={loading}
                    className="w-full"
                  >
                    {loading ? t('flashcards.creating') : t('flashcards.createCard')}
                  </Button>
                </CardContent>
              </Card>
            </TabsContent>

            {/* Generate */}
            <TabsContent value="generate">
              <Card>
                <CardHeader>
                  <CardTitle>{t('flashcards.generateTab')}</CardTitle>
                  <CardDescription>{t('flashcards.generateDesc')}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="grid grid-cols-2 gap-4">
                    <div className="space-y-2">
                      <label className="text-xs font-medium text-muted-foreground">
                        {t('flashcards.notebookPicker')}
                      </label>
                      <Select
                        value={selectedNotebookId}
                        onValueChange={(v) => {
                          setSelectedNotebookId(v)
                          setSelectedSourceId('')
                        }}
                        disabled={isLoadingNotebooks}
                      >
                        <SelectTrigger className="w-full">
                          <SelectValue placeholder={t('flashcards.notebookFilter')} />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="">{t('flashcards.globalStats')}</SelectItem>
                          {notebooks.map((nb) => (
                            <SelectItem key={nb.id} value={nb.id}>
                              {nb.name}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-2">
                      <label className="text-xs font-medium text-muted-foreground">
                        {t('flashcards.sourcePicker')}
                      </label>
                      <Select
                        value={selectedSourceId}
                        onValueChange={setSelectedSourceId}
                        disabled={isLoadingSources || !selectedNotebookId}
                      >
                        <SelectTrigger className="w-full">
                          <SelectValue placeholder={t('flashcards.sourcePicker')} />
                        </SelectTrigger>
                        <SelectContent>
                          {sources.map((src) => (
                            <SelectItem key={src.id} value={src.id}>
                              {src.title || t('sources.untitledSource')}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-4">
                    <div className="space-y-2">
                      <label className="text-xs font-medium text-muted-foreground">
                        {t('flashcards.artifactTier')}
                      </label>
                      <Select value={artifactTier} onValueChange={(v) => setArtifactTier(v as typeof artifactTier)}>
                        <SelectTrigger className="w-full">
                          <SelectValue placeholder={t('flashcards.artifactTier')} />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="dense_facts">
                            {t('flashcards.tierDenseFacts')}
                          </SelectItem>
                          <SelectItem value="auto">{t('flashcards.tierAuto')}</SelectItem>
                          <SelectItem value="raw">{t('flashcards.tierRaw')}</SelectItem>
                          <SelectItem value="hierarchical_summary">
                            {t('flashcards.tierSummary')}
                          </SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-2">
                      <label className="text-xs font-medium text-muted-foreground">
                        {t('flashcards.cardStyle')}
                      </label>
                      <Select value={cardStyle} onValueChange={(v) => setCardStyle(v as typeof cardStyle)}>
                        <SelectTrigger className="w-full">
                          <SelectValue placeholder={t('flashcards.cardStyle')} />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="basic">{t('flashcards.styleBasic')}</SelectItem>
                          <SelectItem value="cloze">{t('flashcards.styleCloze')}</SelectItem>
                          <SelectItem value="mixed">{t('flashcards.styleMixed')}</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                  </div>

                  <div className="space-y-2">
                    <label className="text-xs font-medium text-muted-foreground">
                      {t('flashcards.targetCount')}
                    </label>
                    <Input
                      type="number"
                      value={generateCount}
                      onChange={(e) =>
                        setGenerateCount(parseInt(e.target.value) || 10)}
                    />
                  </div>

                  <div className="space-y-2">
                    <label className="text-xs font-medium text-muted-foreground">
                      {t('flashcards.sourceText')}
                    </label>
                    <Textarea
                      placeholder={t('flashcards.sourceTextPlaceholder')}
                      value={generateText}
                      onChange={(e) => setGenerateText(e.target.value)}
                      className="h-48"
                    />
                  </div>

                  <Button
                    onClick={handleGenerate}
                    disabled={loading || !generateText.trim()}
                    className="w-full"
                  >
                    {loading ? t('flashcards.generating') : t('flashcards.generateCards')}
                  </Button>
                </CardContent>
              </Card>

              {generateResult && (
                <Card>
                  <CardHeader>
                    <CardTitle>
                      {generateResult.error ? (
                        t('flashcards.generateFailed', { count: 0 })
                      ) : (
                        t('flashcards.draftReviewQueue')
                      )}
                    </CardTitle>
                    {generateResult.provider_used && (
                      <div className="flex items-center gap-2 text-xs text-muted-foreground">
                        <span className="font-medium">{t('flashcards.telemetry')}</span>
                        <Badge variant="secondary">{generateResult.provider_used}</Badge>
                        <Badge variant="secondary">{generateResult.artifact_tier_used}</Badge>
                        {generateResult.latency_ms !== null && generateResult.latency_ms !== undefined && (
                          <Badge variant="secondary">{generateResult.latency_ms}ms</Badge>
                        )}
                        {generateResult.skipped_duplicates && generateResult.skipped_duplicates > 0 && (
                          <Badge variant="destructive">
                            {t('flashcards.skippedDuplicates', { count: generateResult.skipped_duplicates })}
                          </Badge>
                        )}
                      </div>
                    )}
                  </CardHeader>
                  <CardContent>
                    {generateResult.error && (
                      <div className="p-3 bg-red-50 text-red-700 rounded">
                        {generateResult.error}
                      </div>
                    )}
                    {generateResult.ok && generateResult.cards.length > 0 && (
                      <div className="space-y-3">
                        {generateResult.cards.map((card) => (
                          <div key={card.id} className="p-3 border rounded bg-card">
                            <div className="flex items-center justify-between mb-1">
                              <p className="text-sm font-medium">{card.front}</p>
                              <Badge variant="outline">
                                {t('flashcards.chunkAnchor')}: {card.chunk_id || '—'}
                              </Badge>
                            </div>
                            {card.cloze_text ? (
                              <p className="text-sm text-muted-foreground mt-1">
                                {card.cloze_text}
                              </p>
                            ) : (
                              <p className="text-sm text-muted-foreground mt-1">
                                {card.back}
                              </p>
                            )}
                            {card.hint && (
                              <p className="text-xs text-muted-foreground mt-1">
                                {card.hint}
                              </p>
                            )}
                            <div className="flex gap-2 mt-3">
                              <Button
                                size="sm"
                                onClick={() => handleApproveDraft(card)}
                              >
                                {t('flashcards.approveToActive')}
                              </Button>
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() => handleEditDraft(card)}
                              >
                                {t('flashcards.editAndApprove')}
                              </Button>
                              <Button
                                size="sm"
                                variant="destructive"
                                onClick={() => handleRejectDraft(card)}
                              >
                                {t('flashcards.reject')}
                              </Button>
                            </div>
                          </div>
                        ))}
                        <Button
                          onClick={handleBulkApprove}
                          disabled={loading}
                          className="w-full mt-3"
                        >
                          {loading
                            ? t('flashcards.creating')
                            : t('flashcards.bulkApproveAll')}
                        </Button>
                      </div>
                    )}
                  </CardContent>
                </Card>
              )}
            </TabsContent>

            {/* Export */}
            <TabsContent value="export">
              <Card>
                <CardHeader>
                  <CardTitle>{t('flashcards.exportApkg')}</CardTitle>
                  <CardDescription>{t('flashcards.exportDesc')}</CardDescription>
                </CardHeader>
                <CardContent>
                  <div className="space-y-2">
                    <label className="text-xs font-medium text-muted-foreground">
                      {t('flashcards.deckName')}
                    </label>
                    <Input
                      placeholder={t('flashcards.deckNamePlaceholder')}
                      defaultValue="OpenNotebook"
                    />
                  </div>
                  <Button onClick={handleExport} className="w-full mt-4">
                    <Download className="mr-2 h-4 w-4" />
                    {t('flashcards.downloadApkg')}
                  </Button>
                </CardContent>
              </Card>
            </TabsContent>

            {/* Analytics */}
            <TabsContent value="analytics">
              <AnalyticsTab
                notebookId={analyticsNotebookId}
                setNotebookId={setAnalyticsNotebookId}
                isLoading={isLoadingAnalytics}
                analytics={analytics}
                loadAnalytics={loadAnalytics}
                t={t}
                onStartReview={() => setView('browse')}
                onSuspend={handleSuspend}
                onUnsuspend={handleUnsuspend}
                onEditCard={(card) => {
                  setEditCardId(card.id)
                  setEditFront(card.front ?? '')
                  setEditBack(card.back ?? '')
                  setEditCloze(card.cloze_text ?? '')
                }}
              />
            </TabsContent>
          </Tabs>

          {editCardId && (
            <EditDraftDialog
              open={!!editCardId}
              onOpenChange={(open) => {
                if (!open) setEditCardId(null)
              }}
              front={editFront}
              back={editBack}
              cloze={editCloze}
              onChangeFront={setEditFront}
              onChangeBack={setEditBack}
              onChangeCloze={setEditCloze}
              onSave={handleSaveEditDraft}
              onClose={() => setEditCardId(null)}
              t={t}
            />
          )}
        </div>
      </div>
    </AppShell>
  )
}

function statusBadge(status: FlashcardStatus) {
  const variants: Record<FlashcardStatus, string> = {
    draft: 'bg-yellow-50 text-yellow-700 border-yellow-200',
    approved: 'bg-green-50 text-green-700 border-green-200',
    suspended: 'bg-orange-50 text-orange-700 border-orange-200',
    tombstoned: 'bg-red-50 text-red-700 border-red-200',
  }
  return (
    <Badge variant="secondary" className={variants[status]}>
      {status}
    </Badge>
  )
}

/* ─────────────────────────────────────────────────────────────────
   Analytics Tab
   ───────────────────────────────────────────────────────────────── */

interface AnalyticsTabProps {
  notebookId: string
  setNotebookId: (id: string) => void
  isLoading: boolean
  analytics: FlashcardAnalytics | null
  loadAnalytics: () => void
  t: (key: string) => string
  onStartReview: () => void
  onSuspend: (id: string, reason?: string) => Promise<void>
  onUnsuspend: (id: string) => Promise<void>
  onEditCard: (card: { id: string; front?: string; back?: string; cloze_text?: string }) => void
}

function AnalyticsTab({
  notebookId,
  setNotebookId,
  isLoading,
  analytics,
  loadAnalytics,
  t,
  onStartReview,
  onSuspend,
  onUnsuspend,
  onEditCard,
}: AnalyticsTabProps) {
  const { data: notebooks = [] } = useNotebooks()

  const dueAndOverdue = useMemo(
    () =>
      (analytics?.due_breakdown?.due_today ?? 0) +
      (analytics?.due_breakdown?.overdue ?? 0),
    [analytics]
  )

  const retentionPct = useMemo(() => {
    if (!analytics || analytics.true_retention_30d === null) return null
    return (analytics.true_retention_30d * 100).toFixed(0)
  }, [analytics])

  const fallacyRatio = analytics?.collectors_fallacy_ratio ?? null
  const fallacyWarn = fallacyRatio !== null && fallacyRatio > 2.0

  return (
    <div className="space-y-6">
      {/* Notebook scope */}
      <Card>
        <CardContent className="p-4 space-y-4">
          <div className="flex items-center gap-4">
            <Select
              value={notebookId}
              onValueChange={setNotebookId}
            >
              <SelectTrigger className="w-full">
                <SelectValue placeholder={t('flashcards.notebookFilter')} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="">{t('flashcards.globalStats')}</SelectItem>
                {notebooks.map((nb) => (
                  <SelectItem key={nb.id} value={nb.id}>{nb.name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button
              onClick={loadAnalytics}
              disabled={isLoading}
              size="sm"
            >
              {isLoading ? (
                <RefreshCw className="h-4 w-4 mr-2 animate-spin" />
              ) : (
                <RefreshCw className="h-4 w-4 mr-2" />
              )}
              {t('flashcards.refresh')}
            </Button>
          </div>

          {/* Review CTA */}
          {dueAndOverdue > 0 && (
            <Button
              onClick={onStartReview}
              variant="default"
              className="w-full"
            >
              <Mic className="mr-2 h-4 w-4" />
              {t('flashcards.startReview')} ({dueAndOverdue} due)
            </Button>
          )}
        </CardContent>
      </Card>

      {/* KPI Strip */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <Card>
          <CardContent className="p-4">
            <p className="text-xs text-muted-foreground">
              {t('flashcards.dueToday')}
            </p>
            <p className="text-3xl font-bold">
              {analytics?.due_breakdown.due_today ?? '—'}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <p className="text-xs text-muted-foreground">
              {t('flashcards.overdue')}
            </p>
            <p className="text-3xl font-bold text-destructive">
              {analytics?.due_breakdown.overdue ?? '—'}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <p className="text-xs text-muted-foreground">
              {t('flashcards.trueRetention')}
            </p>
            <p className="text-3xl font-bold">
              {retentionPct ? `${retentionPct}%` : '—'}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <p className="text-xs text-muted-foreground">
              {t('flashcards.avgSecondsPerCard')}
            </p>
            <p className="text-3xl font-bold">
              {analytics && analytics.avg_review_duration_ms_30d !== null
                ? ((analytics.avg_review_duration_ms_30d / 1000).toFixed(1) +
                    's')
                : '—'}
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Collector's Fallacy with warning badge */}
      <Card>
        <CardContent className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-xs text-muted-foreground">
                {t('flashcards.collectorsFallacy')}
              </p>
              <p className="text-2xl font-bold">
                {fallacyRatio !== null ? fallacyRatio.toFixed(2) : '—'}
              </p>
            </div>
            <div className="flex items-end gap-2">
              <span className="text-xs text-muted-foreground">
                {t('flashcards.created7d')}:{' '}
                <span className="font-medium">
                  {analytics?.cards_created_7d ?? '—'}
                </span>
              </span>
              <span className="text-xs text-muted-foreground">
                {t('flashcards.reviewed7d')}:{' '}
                <span className="font-medium">
                  {analytics?.cards_reviewed_7d ?? '—'}
                </span>
              </span>
              {fallacyWarn && (
                <Badge variant="destructive">
                  {t('flashcards.ratioWarnHigh')}
                </Badge>
              )}
            </div>
          </div>
        </CardContent>
      </Card>

      {isLoading ? (
        <div className="h-96 flex items-center justify-center">
          <RefreshCw className="h-6 w-6 animate-spin" />
        </div>
      ) : analytics ? (
        <>
          {/* 30-Day Forecast Bar Chart */}
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">
                {t('flashcards.forecast30d')}
              </CardTitle>
            </CardHeader>
            <CardContent className="p-4">
              <div className="flex items-end gap-1 h-64">
                {analytics.forecast_30d.map((count, i) => {
                  const max = Math.max(...analytics.forecast_30d)
                  const height = max === 0 ? 0 : (count / max) * 100
                  return (
                    <div
                      key={i}
                      className="flex-1 flex flex-col items-center"
                      style={{ height: `${height}%` }}
                    >
                      <div className="w-full bg-fern-tint rounded-t" />
                      <span className="text-[10px] text-muted-foreground mt-1">
                        {count}
                      </span>
                    </div>
                  )
                })}
              </div>
              <div className="flex justify-between text-[10px] text-muted-foreground mt-2 px-1">
                {[0, 7, 14, 21, 29].map((i) => (
                  <span key={i}>D{i + 1}</span>
                ))}
              </div>
            </CardContent>
          </Card>

          {/* Leeches Table */}
          <Card>
            <CardHeader className="flex items-center justify-between">
              <CardTitle className="text-sm">
                {t('flashcards.leeches')}
              </CardTitle>
              <p className="text-xs text-muted-foreground">
                {t('flashcards.leechDesc')}
              </p>
            </CardHeader>
            <CardContent className="p-0">
              {analytics.leeches.length === 0 ? (
                <div className="p-4 text-center text-muted-foreground text-sm">
                  {t('flashcards.noRuns')}
                </div>
              ) : (
                <table className="w-full text-sm text-left border-b">
                  <thead>
                    <tr className="border-b border-border">
                      <th className="pb-3 px-4 text-muted-foreground">
                        {t('flashcards.front')}
                      </th>
                      <th className="pb-3 px-4 text-muted-foreground">
                        {t('flashcards.lapses')}
                      </th>
                      <th className="pb-3 px-4 text-muted-foreground">
                        {t('flashcards.actions')}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {analytics.leeches.map((leech) => (
                      <tr key={leech.id} className="border-b border-border/50">
                        <td className="p-4">
                          <p className="text-sm font-medium truncate max-w-xs">
                            {leech.front}
                          </p>
                          {leech.cloze_text && (
                            <p className="text-xs text-muted-foreground truncate max-w-xs">
                              {leech.cloze_text}
                            </p>
                          )}
                        </td>
                        <td className="p-4">
                          <span className="font-mono text-destructive">
                            {leech.lapses}
                          </span>
                        </td>
                        <td className="p-4 text-right flex gap-2 justify-end">
                          {leech.state === 'suspended' ? (
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => onUnsuspend(leech.id)}
                            >
                              {t('flashcards.unsuspend')}
                            </Button>
                          ) : (
                            <Button
                              size="sm"
                              variant="destructive"
                              onClick={() => onSuspend(leech.id)}
                            >
                              {t('flashcards.suspend')}
                            </Button>
                          )}
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              onEditCard({
                                id: leech.id,
                                front: leech.front,
                                back: undefined,
                                cloze_text: leech.cloze_text ?? undefined,
                              })
                            }
                          >
                            {t('flashcards.edit')}
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  )
}

/* ─────────────────────────────────────────────────────────────────
   Edit Draft Dialog
   ───────────────────────────────────────────────────────────────── */

interface EditDraftDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  front: string
  back: string
  cloze: string
  onChangeFront: (v: string) => void
  onChangeBack: (v: string) => void
  onChangeCloze: (v: string) => void
  onSave: () => void
  onClose: () => void
  t: (key: string) => string
}

function EditDraftDialog({
  open,
  onOpenChange,
  front,
  back,
  cloze,
  onChangeFront,
  onChangeBack,
  onChangeCloze,
  onSave,
  onClose,
  t,
}: EditDraftDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md w-full p-0">
        <DialogHeader>
          <DialogTitle>{t('flashcards.editAndApprove')}</DialogTitle>
          <DialogDescription>
            Review and edit before approving to the active queue.
          </DialogDescription>
        </DialogHeader>
        <div className="p-6 space-y-4">
          <div className="space-y-2">
            <label className="text-xs font-medium text-muted-foreground">
              {t('flashcards.frontLabel')}
            </label>
            <Input
              value={front}
              onChange={(e) => onChangeFront(e.target.value)}
            />
          </div>
          <div className="space-y-2">
            <label className="text-xs font-medium text-muted-foreground">
              {t('flashcards.backLabel')}
            </label>
            <Input value={back} onChange={(e) => onChangeBack(e.target.value)} />
          </div>
          <div className="space-y-2">
            <label className="text-xs font-medium text-muted-foreground">
              {t('flashcards.clozeLabel')}
            </label>
            <Textarea
              value={cloze}
              onChange={(e) => onChangeCloze(e.target.value)}
              className="h-32"
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            {t('common.cancel')}
          </Button>
          <Button onClick={onSave}>{t('flashcards.editAndApprove')}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

