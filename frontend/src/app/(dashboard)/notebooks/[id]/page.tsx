'use client'

import { useState, useEffect } from 'react'
import { useParams, useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { NotebookHeader } from '../components/NotebookHeader'
import { SourcesColumn } from '../components/SourcesColumn'
import { NotesColumn } from '../components/NotesColumn'
import { FlashcardColumn } from '../components/FlashcardColumn'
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
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { FileText, StickyNote, MessageSquare, Link, BookOpen } from 'lucide-react'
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

  const [mobileActiveTab, setMobileActiveTab] = useState<'sources' | 'notes' | 'chat' | 'graph' | 'flashcards' | 'search-history'>('chat')

  const [contextSelections, setContextSelections] = useState<ContextSelections>({
    sources: {},
    notes: {}
  })

  const [sourceContextDefault, setSourceContextDefault] = useState<SourceContextDefault>('include')
  const [noteContextDefault, setNoteContextDefault] = useState<NoteContextDefault>('include')
  const [searchHistoryOpen, setSearchHistoryOpen] = useState(false)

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
              // Navigate to review page to generate cards
              router.push(`/review?notebook_id=${encodeURIComponent(notebookId)}`)
            }}
          />
        </div>

        <div className="flex-1 p-6 pt-6 overflow-x-auto flex flex-col min-h-0">
          {!isDesktop && (
            <>
              <div className="lg:hidden mb-4">
                <Tabs value={mobileActiveTab} onValueChange={(value) => setMobileActiveTab(value as "graph" | "sources" | "notes" | "chat" | "flashcards" | "search-history")}>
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
                    <TabsTrigger value="graph" className="gap-2">
                      <Link className="h-4 w-4" />
                      {t('notebooks.graphView') || 'Graph'}
                    </TabsTrigger>
                    <TabsTrigger value="flashcards" className="gap-2">
                      <BookOpen className="h-4 w-4" />
                      {t('flashcards.flashcards')}
                    </TabsTrigger>
                    <TabsTrigger value="search-history" className="gap-2">
                      <Link className="h-4 w-4" />
                      {t('common.searchHistory') || 'History'}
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
                {mobileActiveTab === 'graph' && (
                  <GraphVisualization notebookId={notebookId} />
                )}
                {mobileActiveTab === 'flashcards' && (
                  <FlashcardColumn
                    notebookId={notebookId}
                    isLoading={sourcesLoading}
                  />
                )}
                {mobileActiveTab === 'search-history' && (
                  <SearchHistorySidebar
                    open={true}
                    onOpenChange={() => setMobileActiveTab('chat')}
                    notebookId={notebookId}
                    onRunSearch={(query) => {
                      setMobileActiveTab('chat')
                      router.push(`/search?notebook_id=${encodeURIComponent(notebookId)}&q=${encodeURIComponent(query)}`)
                    }}
                    onRunAsk={(question) => {
                      setMobileActiveTab('chat')
                      router.push(`/search?notebook_id=${encodeURIComponent(notebookId)}&q=${encodeURIComponent(question)}&mode=ask`)
                    }}
                  />
                )}
              </div>
            </>
          )}

          <div className={cn(
            'hidden lg:flex h-full min-h-0 gap-6 transition-all duration-150',
            'flex-row'
          )}>
            <div className={cn(
              'transition-all duration-150',
              sourcesCollapsed ? 'w-12 flex-shrink-0' : 'flex-none basis-1/4'
            )}>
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
            </div>

            <div className={cn(
              'transition-all duration-150',
              notesCollapsed ? 'w-12 flex-shrink-0' : 'flex-none basis-1/4'
            )}>
              <NotesColumn
                notes={notes}
                isLoading={notesLoading}
                notebookId={notebookId}
                contextSelections={contextSelections.notes}
                onContextModeChange={handleNoteContextModeChange}
                onBulkContextModeChange={handleBulkNoteContext}
              />
            </div>

            <div className={cn(
              'transition-all duration-150',
              flashcardsCollapsed ? 'w-12 flex-shrink-0' : 'flex-none basis-1/4'
            )}>
              <FlashcardColumn
                notebookId={notebookId}
                isLoading={sourcesLoading}
              />
            </div>

            <div className="transition-all duration-150 flex-1 min-w-0 lg:pr-6 lg:-mr-6">
              <ChatColumn
                notebookId={notebookId}
                contextSelections={contextSelections}
                sources={sources}
                sourcesLoading={sourcesLoading}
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
