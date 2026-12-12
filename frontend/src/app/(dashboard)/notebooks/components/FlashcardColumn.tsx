'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useRouter } from 'next/navigation'
import { DueCard } from '@/lib/api/review'
import { reviewApi } from '@/lib/api/review'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { BookOpen, Play, Zap } from 'lucide-react'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { EmptyState } from '@/components/common/EmptyState'
import { CollapsibleColumn, createCollapseButton } from '@/components/notebooks/CollapsibleColumn'
import { useNotebookColumnsStore } from '@/lib/stores/notebook-columns-store'
import { useTranslation } from '@/lib/hooks/use-translation'
import type { NotebookResponse } from '@/lib/types/api'

interface FlashcardColumnProps {
  notebookId: string
  notebook?: NotebookResponse
  isLoading?: boolean
  onGenerateCards?: () => void
  refreshKey?: number
}

export function FlashcardColumn({
  notebookId,
  notebook,
  isLoading = false,
  onGenerateCards,
  refreshKey = 0,
}: FlashcardColumnProps) {
  const { t } = useTranslation()
  const router = useRouter()
  const [cards, setCards] = useState<DueCard[]>([])
  const [isFetching, setIsFetching] = useState(false)

  // Collapsible column state
  const { flashcardsCollapsed, toggleFlashcards } = useNotebookColumnsStore()
  const collapseButton = useMemo(
    () => createCollapseButton(toggleFlashcards, t('flashcards.flashcards')),
    [toggleFlashcards, t('flashcards.flashcards')]
  )

  const fetchCards = useCallback(async () => {
    setIsFetching(true)
    try {
      const due = await reviewApi.dueForNotebook(notebookId)
      setCards(due)
    } catch (error) {
      console.error('Failed to fetch flashcards:', error)
      setCards([])
    } finally {
      setIsFetching(false)
    }
  }, [notebookId])

  useEffect(() => {
    void fetchCards()
  }, [fetchCards, refreshKey])

  const dueCount = cards.length
  const hasSources = notebook ? (notebook.source_count ?? 0) > 0 : false

  const handleStudyClick = () => {
    router.push(`/review?notebook_id=${encodeURIComponent(notebookId)}`)
  }

  const handleGenerateCardsClick = () => {
    onGenerateCards?.()
  }

  return (
    <>
      <CollapsibleColumn
        isCollapsed={flashcardsCollapsed}
        onToggle={toggleFlashcards}
        collapsedIcon={BookOpen}
        collapsedLabel={t('flashcards.flashcards')}
      >
        <Card className="h-full flex flex-col flex-1 overflow-hidden">
          <CardHeader className="pb-3 flex-shrink-0">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.13em] text-muted-foreground">
                <span aria-hidden className="h-3.5 w-[3px] rounded-full bg-purple" />
                {t('flashcards.flashcards')}
              </CardTitle>
              <div className="flex items-center gap-2">{collapseButton}</div>
            </div>

            {/* Progress indicator */}
            <div className="mt-2 flex items-center justify-between px-2">
              <div className="flex items-center gap-2 text-sm">
                <Badge variant="secondary" className="px-2 py-1">
                  {t('flashcards.due', { count: dueCount })}
                </Badge>
              </div>
              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={handleStudyClick}
                  disabled={dueCount === 0}
                >
                  <Play className="h-3.5 w-3.5 mr-1.5" />
                  {t('flashcards.studyNow') || 'Study Now'}
                </Button>
                {hasSources && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={handleGenerateCardsClick}
                    className="hidden sm:block"
                  >
                    <Zap className="h-3.5 w-3.5 mr-1.5" />
                    {t('flashcards.generateCards') || 'Generate Cards'}
                  </Button>
                )}
              </div>
            </div>
          </CardHeader>

          <CardContent className="flex-1 overflow-y-auto min-h-0 p-2">
            {isLoading || isFetching ? (
              <div className="flex items-center justify-center py-8">
                <LoadingSpinner />
              </div>
            ) : cards.length === 0 ? (
              <EmptyState
                icon={BookOpen}
                title={t('flashcards.noCardsYet')}
                description={t('flashcards.generateFirstCard')}
              />
            ) : (
              <div className="space-y-2">
                {cards.map((card) => (
                  <div
                    key={card.id}
                    className="p-3 border rounded-md bg-card shadow-none card-hover group cursor-pointer"
                    onClick={handleStudyClick}
                  >
                    <div className="flex items-start justify-between mb-2">
                      <Badge variant="outline" className="text-xs">
                        {card.model === 'cloze' ? t('flashcards.cloze') : t('flashcards.basic')}
                      </Badge>
                    </div>
                    <h4 className="text-sm font-medium break-all mb-1">
                      {card.front}
                    </h4>
                    {card.back && (
                      <p className="text-sm text-muted-foreground line-clamp-2 break-all">
                        {card.back}
                      </p>
                    )}
                    {card.cloze_text && (
                      <p className="text-sm text-muted-foreground line-clamp-2 break-all">
                        {card.cloze_text}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </CollapsibleColumn>
    </>
  )
}