'use client'

import { useCallback, useEffect, useState } from 'react'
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
  Numpad1: 'again',
  Numpad2: 'hard',
  Numpad3: 'good',
  Numpad4: 'easy',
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
  const [grading, setGrading] = useState(false)

  const refresh = useCallback(async () => {
    setLoading(true)
    try {
      const due = notebookId
        ? await reviewApi.due(notebookId)
        : await reviewApi.due()
      setCards(due)
      setIndex(0)
      setRevealed(false)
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
    if (grading) return
    const card = cards[index]
    if (!card) return
    const durationMs = Date.now() - shownAt
    setGrading(true)
    try {
      await reviewApi.grade(card.id, rating, durationMs)
      setGraded(g => g + 1)
      setRevealed(false)
      setIndex(i => i + 1)
    } catch (err) {
      const error = err as {
        response?: { data?: { detail?: string } }
        message?: string
      }
      toast.error(
        getApiErrorMessage(
          error.response?.data?.detail || error.message,
          (key) => t(key),
          'common.error',
        ),
      )
    } finally {
      setGrading(false)
    }
  }, [cards, index, shownAt, grading, t, toast])

  const card = cards[index]

  const handleSaveNote = useCallback(async () => {
    if (!card || !card.id || !card.notebook_id) {
      toast.error(t('review.saveNoteError'))
      return
    }
    try {
      const front = prompt(card)
      const back = answer(card)
      const noteContent = `Review card: ${front}\n\nAnswer: ${back}\n\nTags: ${(
        card.tags ?? []
      ).join(', ')}\n\nSource card: ${card.id}`
      await notesApi.create({
        title: `Review: ${front.slice(0, 60)}${front.length > 60 ? '...' : ''}`,
        content: noteContent,
        notebook_id: card.notebook_id,
        note_type: 'human',
      })
      toast.success(t('review.savedNote'))
    } catch (err) {
      const error = err as {
        response?: { data?: { detail?: string } }
        message?: string
      }
      toast.error(
        getApiErrorMessage(
          error.response?.data?.detail || error.message,
          (key) => t(key),
          'common.error',
        ),
      )
    }
  }, [card, toast, t])

  const onKeyDown = useCallback((e: KeyboardEvent) => {
    // Never intercept typing in inputs, textareas, contenteditable elements,
    // or buttons (Space on a button triggers its default click).
    const target = e.target as HTMLElement
    if (
      target.tagName === 'INPUT' ||
      target.tagName === 'TEXTAREA' ||
      target.tagName === 'BUTTON' ||
      target.isContentEditable
    ) {
      return
    }

    // Ignore modifier keys so Cmd+Space (Spotlight), Ctrl+1 (browser tabs),
    // etc. don't accidentally grade a card.
    if (e.metaKey || e.ctrlKey || e.altKey) return

    if (e.code === 'Space') {
      e.preventDefault()
      if (!revealed) {
        setRevealed(true)
      } else {
        void handleGrade('good')
      }
      return
    }

    const rating = KEY_TO_RATING[e.code]
    if (rating) {
      e.preventDefault()
      void handleGrade(rating)
    }
  }, [revealed, handleGrade, t])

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
                  {GRADES.map((g) => (
                    <Button
                      key={g}
                      size="sm"
                      variant={g === 'good' ? 'default' : 'outline'}
                      onClick={() => void handleGrade(g)}
                      disabled={grading}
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
