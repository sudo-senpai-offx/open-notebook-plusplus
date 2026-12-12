'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { useTranslation } from '@/lib/hooks/use-translation'
import { toast } from 'sonner'
import { reviewApi, type DueCard, type ReviewRating } from '@/lib/api/review'
import { notesApi } from '@/lib/api/notes'
import { Plus } from 'lucide-react'
import { getApiErrorMessage } from '@/lib/utils/error-handler'

const GRADES: ReviewRating[] = ['again', 'hard', 'good', 'easy']

// Static key map (never constructed dynamically): the unused-key test and
// extraction tooling only see literal t() keys.
const GRADE_KEYS: Record<ReviewRating, string> = {
  again: 'review.grade_again',
  hard: 'review.grade_hard',
  good: 'review.grade_good',
  easy: 'review.grade_easy',
}

// Keyboard → rating mapping. Literal keys so extraction tooling sees them.
const KEY_TO_RATING: Record<string, ReviewRating> = {
  Digit1: 'again',
  Digit2: 'hard',
  Digit3: 'good',
  Digit4: 'easy',
}

function prompt(card: DueCard): string {
  if (card.model === 'cloze') return card.cloze_text ?? ''
  return card.front ?? ''
}

function answer(card: DueCard): string {
  if (card.model === 'cloze') return card.cloze_text ?? ''
  return card.back ?? ''
}

export function ReviewQueue({
  notebookId,
}: {
  notebookId?: string
} = {}) {
  const { t } = useTranslation()
  const [cards, setCards] = useState<DueCard[]>([])
  const [index, setIndex] = useState(0)
  const [revealed, setRevealed] = useState(false)
  const [graded, setGraded] = useState(0)
  const [loading, setLoading] = useState(true)
  const [shownAt, setShownAt] = useState<number>(0)
  const [savedNoteId, setSavedNoteId] = useState<string | null>(null)
  // Stack of card IDs graded this session, most recent last. Z pops the top.
  const undoStack = useRef<string[]>([])

  const refresh = useCallback(async () => {
    setLoading(true)
    try {
      const due = notebookId
        ? await reviewApi.dueForNotebook(notebookId)
        : await reviewApi.due()
      setCards(due)
      setIndex(0)
      setRevealed(false)
      undoStack.current = []
    } finally {
      setLoading(false)
    }
  }, [notebookId])

  useEffect(() => {
    void refresh()
  }, [refresh])

  useEffect(() => {
    if (cards[index]) setShownAt(Date.now())
  }, [cards, index])

  const handleGrade = useCallback(async (rating: ReviewRating) => {
    const card = cards[index]
    if (!card) return
    const durationMs = Date.now() - shownAt
    await reviewApi.grade(card.id, rating, durationMs)
    undoStack.current.push(card.id)
    setGraded(g => g + 1)
    setRevealed(false)
    setIndex(i => i + 1)
  }, [cards, index, shownAt])

  const card = cards[index]

  const handleSaveNote = useCallback(async () => {
    if (!card || !card.id || !card.notebook_id || !card.front) {
      toast.error(t('review.saveNoteError'))
      return
    }
    try {
      const noteContent = `Review card: ${card.front}\n\nAnswer: ${card.back ?? ''}\n\nTags: ${card.tags.join(', ')}\n\nSource card: ${card.id}`
      await notesApi.create({
        title: `Review: ${card.front.slice(0, 60)}${card.front.length > 60 ? '...' : ''}`,
        content: noteContent,
        notebook_id: card.notebook_id,
        note_type: 'human',
      })
      setSavedNoteId(card.id)
      toast.success(t('review.savedNote'))
    } catch (err) {
      const error = err as { response?: { data?: { detail?: string } }, message?: string }
      toast.error(getApiErrorMessage(error.response?.data?.detail || error.message, (key) => t(key), 'common.error'))
    }
  }, [card, toast])

  const handleUndo = useCallback(async () => {
    const cardId = undoStack.current.pop()
    if (!cardId) return
    try {
      await reviewApi.undo(cardId)
    } catch {
      // If undo fails, put the card back on the stack so the user can retry.
      undoStack.current.push(cardId)
      return
    }
    // Restore to unrevealed state so the user re-thinks before re-rating.
    setRevealed(false)
    // Reset timer so the next grade's duration_ms isn't polluted by
    // time spent before the undo.
    setShownAt(Date.now())
    // Show the same card again (Anki single-cursor model).
    setIndex(i => (i > 0 ? i - 1 : 0))
  }, [])

  const onKeyDown = useCallback((e: KeyboardEvent) => {
    // Never intercept typing in inputs, textareas, or contenteditable elements.
    const target = e.target as HTMLElement
    if (
      target.tagName === 'INPUT' ||
      target.tagName === 'TEXTAREA' ||
      target.isContentEditable
    ) {
      return
    }

    if (e.code === 'Space') {
      e.preventDefault()
      if (!revealed) {
        setRevealed(true)
      } else {
        void handleGrade('good')
      }
      return
    }

    if (e.code === 'KeyZ') {
      e.preventDefault()
      void handleUndo()
      return
    }

    const rating = KEY_TO_RATING[e.code]
    if (rating) {
      e.preventDefault()
      void handleGrade(rating)
    }
  }, [revealed, handleGrade, handleUndo])

  useEffect(() => {
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onKeyDown])

  if (loading) {
    return <p className="text-sm text-muted-foreground">{t('review.loading')}</p>
  }

  return (
    <div className="max-w-3xl space-y-4">
      <p className="text-sm text-muted-foreground">
        {t('review.sessionProgress', { graded, total: cards.length })}
      </p>
      {!card && (
        <p className="text-sm text-muted-foreground">{t('review.queueEmpty')}</p>
      )}
      {card && (
        <Card>
          <CardContent className="space-y-4 pt-4">
            <p className="text-lg">{prompt(card)}</p>
            {revealed ? (
              <>
                <p className="border-t pt-4 text-lg font-medium">{answer(card)}</p>
                <div className="flex flex-wrap gap-2">
                  {GRADES.map(g => (
                    <Button
                      key={g}
                      size="sm"
                      variant={g === 'good' ? 'default' : 'outline'}
                      onClick={() => void handleGrade(g)}
                    >
                      {t(GRADE_KEYS[g])}
                    </Button>
                  ))}
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => handleSaveNote()}
                    className="border-yellow-400 hover:border-yellow-400 hover:bg-yellow-50"
                  >
                    <Plus className="h-3 w-3 mr-1" />
                    {t('review.saveNote')}
                  </Button>
                </div>
              </>
            ) : (
              <Button onClick={() => setRevealed(true)}>{t('review.reveal')}</Button>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  )
}
