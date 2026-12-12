'use client'

import { useState, useEffect } from 'react'
import { useParams, useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { NotebookHeader } from '../components/NotebookHeader'
import { SourcesColumn } from '../components/SourcesColumn'
import { NotesColumn } from '../components/NotesColumn'
import { ReviewQueue } from '@/components/review/ReviewQueue'
import { FlashcardColumn } from '../components/FlashcardColumn'
import { GenerateCardsDialog } from '@/components/flashcards/GenerateCardsDialog'
import { ChatColumn } from '../components/ChatColumn'
import { GraphVisualization } from '../components/GraphVisualization'
import { SearchHistorySidebar } from '../../../../components/notebooks/SearchHistorySidebar'
import { useNotebook } from '@/lib/hooks/use-notebooks'
import { useNotebookSources } from '@/lib/hooks/use-sources'
import { useNotes } from '@/lib/hooks/use-notes'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { useNotebookColumnsStore } from '@/lib/stores/notebook-columns-store'
import { useIsDesktop } from '@/lib/hooks/use-media-query'
import { useTranslation } from '@/lib/hooks/use-translation'
import { cn } from '@/lib/utils'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { FileText, StickyNote, MessageSquare, Link, Edit, Timer } from 'lucide-react'
import {
  applyBulkSourceContext,
  applyBulkNoteContext,
  computeSourceSelections,
  computeNoteSelections,
  type SourceContextDefault,
  type SourceBulkAction,
  type NoteContextDefault,
} from '@/lib/utils/source-context'

import type { ContextMode, ContextSelections, NoteContextMode } from '@/lib/types/notebook-context'
export type { ContextMode, ContextSelections, NoteContextMode }

export default function NotebookPage() {
  const { t } = useTranslation()
  const params = useParams()
  const router = useRouter()

  const notebookId = params?.id ? decodeURIComponent(params.id as string) : ''

  const { data: notebook, isLoading: notebookLoading } = useNotebook(notebookId)
  const {
    sources,
    isLoading: sourcesLoading,
    refetch: refetchSources,
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
  } = useNotebookSources(notebookId)
  const { data: notes, isLoading: notesLoading } = useNotes(notebookId)

  const { sourcesCollapsed, notesCollapsed, flashcardsCollapsed } = useNotebookColumnsStore()
  const isDesktop = useIsDesktop()

  const [mobileActiveTab, setMobileActiveTab] = useState<'sources' | 'notes' | 'chat' | 'learn' | 'focus'>('chat')
  const [mobileLearnTab, setMobileLearnTab] = useState<'cards' | 'review' | 'analytics'>('cards')

  const [contextSelections, setContextSelections] = useState<ContextSelections>({
    sources: {},
    notes: {}
  })

  const [sourceContextDefault, setSourceContextDefault] = useState<SourceContextDefault>('include')
  const [noteContextDefault, setNoteContextDefault] = useState<NoteContextDefault>('include')
  const [searchHistoryOpen, setSearchHistoryOpen] = useState(false)
  const [generateDialogOpen, setGenerateDialogOpen] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    if (sources && sources.length > 0) {
      setContextSelections(prev => ({
        ...prev,
        sources: computeSourceSelections(prev.sources, sources, sourceContextDefault),
      }))
    }
  }, [sources, sourceContextDefault])

  useEffect(() => {
    if (notes && notes.length > 0) {
      setContextSelections(prev => ({
        ...prev,
        notes: computeNoteSelections(prev.notes, notes, noteContextDefault),
      }))
    }
  }, [notes, noteContextDefault])

  const handleSourceContextModeChange = (sourceId: string, mode: ContextMode) => {
    setContextSelections(prev => ({
      ...prev,
      sources: { ...prev.sources, [sourceId]: mode },
    }))
  }

  const handleBulkSourceContext = (mode: SourceBulkAction) => {
    setContextSelections(prev => {
      const next = { ...prev.sources }
      sources.forEach((s) => {
        if (mode === 'insights') {
          next[s.id] = 'insights'
        } else {
          next[s.id] = 'off'
        }
      })
      return { ...prev, sources: next }
    })
  }

  const handleNoteContextModeChange = (noteId: string, mode: NoteContextMode) => {
    setContextSelections(prev => ({
      ...prev,
      notes: { ...prev.notes, [noteId]: mode },
    }))
  }

  const handleBulkNoteContext = (mode: NoteContextDefault) => {
    setContextSelections(prev => {
      const next = { ...prev.notes }
      notes?.forEach((n) => {
        next[n.id] = mode === 'include' ? 'full' : 'off'
      })
      return { ...prev, notes: next }
    })
  }

  if (notebookLoading || !notebook) {
    return (
      <AppShell>
        <div className="p-6">
          <LoadingSpinner />
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      <div className="flex flex-col h-full">
        <div className="flex-shrink-0 p-6 pb-0">
          <NotebookHeader
            notebook={notebook}
            onSearchHistoryToggle={() => setSearchHistoryOpen(!searchHistoryOpen)}
            onStudyClick={() => {
              router.push(`/study/today?notebook_id=${encodeURIComponent(notebookId)}`)
            }}
            onGenerateCardsClick={() => {
              setGenerateDialogOpen(true)
            }}
          />
        </div>

        <GenerateCardsDialog
          open={generateDialogOpen}
          onOpenChange={setGenerateDialogOpen}
          notebookId={notebookId}
          onSuccess={() => {
            setRefreshKey((k) => k + 1)
          }}
        />

        <div className="flex-1 p-6 pt-6 overflow-x-auto flex flex-col min-h-0">
          {!isDesktop && (
            <>
              <div className="lg:hidden mb-4">
                <Tabs value={mobileActiveTab} onValueChange={(value) => setMobileActiveTab(value as "sources" | "notes" | "chat" | "learn" | "focus")}>
                  <TabsList className="grid w-full grid-cols-5">
                    <TabsTrigger value="sources" className="gap-2">
                      <FileText className="h-4 w-4" />
                      {t('navigation.sources')}
                    </TabsTrigger>
                    <TabsTrigger value="notes" className="gap-2">
                      <StickyNote className="h-4 w-4" />
                      {t('common.notes')}
                    </TabsTrigger>
                    <TabsTrigger value="chat" className="gap-2">
                      <MessageSquare className="h-4 w-4" />
                      {t('common.chat')}
                    </TabsTrigger>
                    <TabsTrigger value="learn" className="gap-2">
                      <Edit className="h-4 w-4" />
                      {t('notebooks.learn') || 'Learn'}
                    </TabsTrigger>
                    <TabsTrigger value="focus" className="gap-2">
                      <Timer className="h-4 w-4" />
                      {t('navigation.focus') || 'Focus'}
                    </TabsTrigger>
                  </TabsList>
                </Tabs>
              </div>

              <div className="flex-1 overflow-hidden lg:hidden">
                {mobileActiveTab === 'sources' && (
                  <SourcesColumn
                    sources={sources}
                    isLoading={sourcesLoading}
                    notebookId={notebookId}
                    notebookName={notebook.name}
                    onRefresh={refetchSources}
                    contextSelections={contextSelections.sources}
                    onContextModeChange={handleSourceContextModeChange}
                    onBulkContextModeChange={handleBulkSourceContext}
                    hasNextPage={hasNextPage}
                    isFetchingNextPage={isFetchingNextPage}
                    fetchNextPage={fetchNextPage}
                  />
                )}
                {mobileActiveTab === 'notes' && (
                  <NotesColumn
                    notes={notes}
                    isLoading={notesLoading}
                    notebookId={notebookId}
                    contextSelections={contextSelections.notes}
                    onContextModeChange={handleNoteContextModeChange}
                    onBulkContextModeChange={handleBulkNoteContext}
                  />
                )}
                {mobileActiveTab === 'chat' && (
                  <ChatColumn
                    notebookId={notebookId}
                    contextSelections={contextSelections}
                    sources={sources}
                    sourcesLoading={sourcesLoading}
                  />
                )}
                {mobileActiveTab === 'learn' && (
                  <LearnTab
                    notebookId={notebookId}
                    notebook={notebook}
                    activeSubTab={mobileLearnTab}
                    onChange={setMobileLearnTab}
                    onGenerateCards={() => setGenerateDialogOpen(true)}
                    refreshKey={refreshKey}
                  />
                )}
                {mobileActiveTab === 'focus' && (
                  <FocusTimerInline notebookId={notebookId} />
                )}
              </div>
            </>
          )}

          <div className={cn(
            'hidden lg:flex h-full min-h-0 gap-6 transition-all duration-150',
            'flex-row'
          )}>
          <div className="hidden lg:flex h-full min-h-0 flex-col">
            <DesktopNotebookTabs
              notebookId={notebookId}
              sources={sources}
              isLoading={sourcesLoading}
              notes={notes}
              notesLoading={notesLoading}
              refetchSources={refetchSources}
              hasNextPage={hasNextPage}
              isFetchingNextPage={isFetchingNextPage}
              fetchNextPage={fetchNextPage}
              contextSelections={contextSelections}
              onContextModeChange={handleSourceContextModeChange}
              onBulkContextModeChange={handleBulkSourceContext}
              handleNoteContextModeChange={handleNoteContextModeChange}
              onBulkNoteContext={handleBulkNoteContext}
              notebook={notebook}
              onGenerateCards={() => setGenerateDialogOpen(true)}
              refreshKey={refreshKey}
            />
          </div>
        </div>
        </div>

        <SearchHistorySidebar
          open={searchHistoryOpen}
          onOpenChange={setSearchHistoryOpen}
          notebookId={notebookId}
          onRunSearch={(query) => {
            setSearchHistoryOpen(false)
            router.push(`/search?notebook_id=${encodeURIComponent(notebookId)}&q=${encodeURIComponent(query)}`)
          }}
          onRunAsk={(question) => {
            setSearchHistoryOpen(false)
            router.push(`/search?notebook_id=${encodeURIComponent(notebookId)}&q=${encodeURIComponent(question)}&mode=ask`)
          }}
        />
      </div>
    </AppShell>
  )
}

// ════════════════════════════════════════════════════════════════════════════
// DesktopNotebookTabs — 5-tab notebook interface (Sources | Notes | Chat | Learn | Focus)
// ════════════════════════════════════════════════════════════════════════════

interface DesktopNotebookTabsProps {
  notebookId: string
  sources: any
  isLoading: boolean
  notes: any
  notesLoading: boolean
  refetchSources: () => void
  hasNextPage: boolean
  isFetchingNextPage: boolean
  fetchNextPage: (() => void) | undefined
  contextSelections: any
  onContextModeChange: any
  onBulkContextModeChange: any
  handleNoteContextModeChange: any
  onBulkNoteContext: any
  notebook?: any
  onGenerateCards?: () => void
  refreshKey?: number
}

function DesktopNotebookTabs({
  notebookId,
  sources,
  isLoading,
  notes,
  notesLoading,
  refetchSources,
  hasNextPage,
  isFetchingNextPage,
  fetchNextPage,
  contextSelections,
  onContextModeChange,
  onBulkContextModeChange,
  handleNoteContextModeChange,
  onBulkNoteContext,
  notebook,
  onGenerateCards,
  refreshKey = 0,
}: DesktopNotebookTabsProps) {
  const { t } = useTranslation()
  const [tab, setTab] = useState<'sources' | 'notes' | 'chat' | 'learn' | 'focus'>('sources')
  const [learnTab, setLearnTab] = useState<'cards' | 'review' | 'analytics'>('cards')

  return (
    <div className="flex-1 min-w-0">
      <Tabs value={tab} onValueChange={(v) => setTab(v as any)}>
        <TabsList className="grid w-full grid-cols-5 border-b">
          <TabsTrigger value="sources" className="gap-2 px-4 py-3">
            <FileText className="h-4 w-4 mr-2" />
            {t('navigation.sources')}
          </TabsTrigger>
          <TabsTrigger value="notes" className="gap-2 px-4 py-3">
            <StickyNote className="h-4 w-4 mr-2" />
            {t('common.notes')}
          </TabsTrigger>
          <TabsTrigger value="chat" className="gap-2 px-4 py-3">
            <MessageSquare className="h-4 w-4 mr-2" />
            {t('common.chat')}
          </TabsTrigger>
          <TabsTrigger value="learn" className="gap-2 px-4 py-3">
            <Edit className="h-4 w-4 mr-2" />
            {t('notebooks.learn') || 'Learn'}
          </TabsTrigger>
          <TabsTrigger value="focus" className="gap-2 px-4 py-3">
            <Timer className="h-4 w-4 mr-2" />
            {t('navigation.focus') || 'Focus'}
          </TabsTrigger>
        </TabsList>

        <TabsContent value="sources" className="p-4">
          <SourcesColumn
            sources={sources}
            isLoading={isLoading}
            notebookId={notebookId}
            notebookName=""
            onRefresh={refetchSources}
            contextSelections={contextSelections.sources}
            onContextModeChange={onContextModeChange}
            onBulkContextModeChange={onBulkContextModeChange}
            hasNextPage={hasNextPage}
            isFetchingNextPage={isFetchingNextPage}
            fetchNextPage={fetchNextPage}
          />
        </TabsContent>

        <TabsContent value="notes" className="p-4">
          <NotesColumn
            notes={notes}
            isLoading={notesLoading}
            notebookId={notebookId}
            contextSelections={contextSelections.notes}
            onContextModeChange={handleNoteContextModeChange}
            onBulkContextModeChange={onBulkNoteContext}
          />
        </TabsContent>

        <TabsContent value="chat" className="p-4">
          <ChatColumn
            notebookId={notebookId}
            contextSelections={contextSelections}
            sources={sources}
            sourcesLoading={isLoading}
          />
        </TabsContent>

        <TabsContent value="learn" className="p-4">
          <LearnTab
            notebookId={notebookId}
            notebook={notebook}
            activeSubTab={learnTab}
            onChange={setLearnTab}
            onGenerateCards={onGenerateCards}
            refreshKey={refreshKey}
          />
        </TabsContent>

        <TabsContent value="focus" className="p-4">
          <FocusTimerInline notebookId={notebookId} />
        </TabsContent>
      </Tabs>
    </div>
  )
}

function LearnTab({
  notebookId,
  notebook,
  activeSubTab,
  onChange,
  onGenerateCards,
  refreshKey = 0,
}: {
  notebookId: string
  notebook?: any
  activeSubTab: 'cards' | 'review' | 'analytics'
  onChange: (v: 'cards' | 'review' | 'analytics') => void
  onGenerateCards?: () => void
  refreshKey?: number
}) {
  const { t } = useTranslation()

  return (
    <div className="flex-1 min-w-0">
      <div className="flex items-center gap-2 mb-4 border-b pb-2">
        <Tabs value={activeSubTab} onValueChange={(v) => onChange(v as any)}>
          <TabsList className="grid w-full grid-cols-3 border-b">
            <TabsTrigger value="cards" className="px-4 py-2 text-sm">
              {t('flashcards.flashcards') || 'Cards'}
            </TabsTrigger>
            <TabsTrigger value="review" className="px-4 py-2 text-sm">
              {t('review.queue') || 'Review'}
            </TabsTrigger>
            <TabsTrigger value="analytics" className="px-4 py-2 text-sm">
              {t('flashcards.analyticsTab') || 'Analytics'}
            </TabsTrigger>
          </TabsList>
        </Tabs>
      </div>

      {activeSubTab === 'cards' && (
        <div className="p-4">
          <FlashcardColumn
            notebookId={notebookId}
            notebook={notebook}
            isLoading={false}
            onGenerateCards={onGenerateCards}
            refreshKey={refreshKey}
          />
        </div>
      )}
      {activeSubTab === 'review' && (
        <div className="p-4 max-w-3xl">
          <ReviewQueue notebookId={notebookId} />
        </div>
      )}
      {activeSubTab === 'analytics' && (
        <div className="p-4 max-w-3xl">
          <p className="text-muted-foreground text-sm">
            {t('flashcards.analyticsTab') || 'Analytics'} — due breakdown, retention, forecast.
          </p>
        </div>
      )}
    </div>
  )
}

function FocusTimerInline({ notebookId }: { notebookId: string }) {
  const { t } = useTranslation()
  return (
    <div className="p-4 max-w-md">
      <h2 className="text-sm font-medium mb-4">{t('navigation.focus') || 'Focus'}</h2>
      <p className="text-muted-foreground text-sm">
        Pomodoro timer for focused review sessions. Start a session before grading cards.
      </p>
      <div className="pt-4">
        <p className="text-xs text-muted-foreground">{t('focus.enterFocusMode') || 'Enter Focus Mode'}</p>
      </div>
    </div>
  )
}
