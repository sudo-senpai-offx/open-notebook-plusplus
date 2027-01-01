'use client'

import { Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { useParams, useSearchParams, useRouter } from 'next/navigation'
import Link from 'next/link'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { useTranslation } from '@/lib/hooks/use-translation'
import { assessmentsApi } from '@/lib/api/assessments'
import type {
  Assessment,
  AssessmentAttempt,
  SubmitAttemptResponse,
} from '@/lib/types/assessments'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { toast } from 'sonner'

function parseOptions(raw: string): string[] {
  try {
    const arr = JSON.parse(raw)
    return Array.isArray(arr) ? arr.map(String) : []
  } catch {
    return []
  }
}

function formatTime(seconds: number): string {
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = seconds % 60
  if (h > 0) {
    return `${h}:${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`
  }
  return `${m}:${s.toString().padStart(2, '0')}`
}

function attemptStorageKey(assessmentId: string): string {
  return `onpp_assessment_${assessmentId}_attempt`
}

function answersStorageKey(attemptId: string): string {
  return `onpp_attempt_${attemptId}_answers`
}

function loadAnswers(attemptId: string): Record<string, string> {
  try {
    const raw = localStorage.getItem(answersStorageKey(attemptId))
    return raw ? JSON.parse(raw) : {}
  } catch {
    return {}
  }
}

function saveAnswers(attemptId: string, answers: Record<string, string>): void {
  try {
    localStorage.setItem(answersStorageKey(attemptId), JSON.stringify(answers))
  } catch {
    // localStorage full or blocked — proceed without persistence
  }
}

function clearStoredAttempt(assessmentId: string, attemptId: string): void {
  try {
    localStorage.removeItem(attemptStorageKey(assessmentId))
    localStorage.removeItem(answersStorageKey(attemptId))
  } catch {}
}

function TakeAssessmentContent() {
  const { t } = useTranslation()
  const params = useParams<{ id: string }>()
  const searchParams = useSearchParams()
  const router = useRouter()
  const aid = params.id
  const attemptIdFromQuery = searchParams.get('attempt')

  const [loading, setLoading] = useState(true)
  const [assessment, setAssessment] = useState<Assessment | null>(null)
  const [attempt, setAttempt] = useState<AssessmentAttempt | null>(null)
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const [submitted, setSubmitted] = useState<SubmitAttemptResponse | null>(
    null,
  )
  const [timeRemaining, setTimeRemaining] = useState<number | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const autoSubmittedRef = useRef(false)

  // ── Load on mount: query param → localStorage → start fresh ─────────
  useEffect(() => {
    let cancelled = false

    const startFresh = async (a: Assessment) => {
      const fresh = await assessmentsApi.startAttempt(aid)
      if (cancelled) return
      setAttempt(fresh)
      setAnswers({})
      try {
        localStorage.setItem(attemptStorageKey(aid), fresh.id)
      } catch {}
      if (a.time_limit_seconds != null) {
        const startedMs = new Date(fresh.started_at).getTime()
        const deadline = startedMs + a.time_limit_seconds * 1000
        setTimeRemaining(Math.max(0, Math.floor((deadline - Date.now()) / 1000)))
      }
    }

    const load = async () => {
      try {
        const a = await assessmentsApi.get(aid)
        if (cancelled) return
        setAssessment(a)

        let attemptId: string | null = attemptIdFromQuery
        if (!attemptId) {
          try {
            attemptId = localStorage.getItem(attemptStorageKey(aid))
          } catch {}
        }

        if (attemptId) {
          try {
            const existing = await assessmentsApi.getAttempt(attemptId)
            if (cancelled) return
            // Point localStorage at the loaded attempt (query param may differ)
            try {
              localStorage.setItem(attemptStorageKey(aid), existing.id)
            } catch {}

            if (existing.submitted_at) {
              // Already submitted — show results
              setAttempt(existing)
              setSubmitted({
                score: existing.score ?? 0,
                total_questions: existing.total_questions,
                correct_count: Math.round(
                  (existing.score ?? 0) * existing.total_questions,
                ),
                results: existing.results ?? [],
              })
            } else {
              // In-progress — resume
              setAttempt(existing)
              setAnswers(loadAnswers(existing.id))
              if (a.time_limit_seconds != null) {
                const startedMs = new Date(existing.started_at).getTime()
                const deadline = startedMs + a.time_limit_seconds * 1000
                setTimeRemaining(
                  Math.max(0, Math.floor((deadline - Date.now()) / 1000)),
                )
              }
            }
          } catch {
            // Attempt vanished — clear localStorage and start fresh
            try {
              localStorage.removeItem(attemptStorageKey(aid))
            } catch {}
            await startFresh(a)
          }
        } else {
          await startFresh(a)
        }

        if (!cancelled) setLoading(false)
      } catch {
        if (!cancelled) {
          setError(t('assessment.notFound'))
          setLoading(false)
        }
      }
    }

    load()
    return () => {
      cancelled = true
    }
  }, [aid, attemptIdFromQuery, t])

  // ── Timer countdown ────────────────────────────────────────────────
  useEffect(() => {
    if (
      timeRemaining === null ||
      timeRemaining <= 0 ||
      submitted ||
      !attempt
    )
      return
    const interval = setInterval(() => {
      setTimeRemaining((prev) =>
        prev === null || prev <= 1 ? 0 : prev - 1,
      )
    }, 1000)
    return () => clearInterval(interval)
  }, [timeRemaining === null, timeRemaining === 0, submitted, attempt])

  // ── Submit (manual or auto on timer expiry) ────────────────────────
  const handleSubmit = useCallback(async () => {
    if (!attempt || submitting || submitted) return
    setSubmitting(true)
    try {
      const payload = Object.entries(answers).map(
        ([question_id, user_answer]) => ({
          question_id,
          user_answer,
        }),
      )
      const result = await assessmentsApi.submitAttempt(attempt.id, payload)
      setSubmitted(result)
      clearStoredAttempt(aid, attempt.id)
    } catch {
      toast.error(t('assessment.submitFailed'))
    } finally {
      setSubmitting(false)
    }
  }, [attempt, answers, submitting, submitted, aid, t])

  // ── Auto-submit on timer expiry (once) ─────────────────────────────
  useEffect(() => {
    if (
      timeRemaining === 0 &&
      attempt &&
      !submitted &&
      !submitting &&
      !autoSubmittedRef.current
    ) {
      autoSubmittedRef.current = true
      handleSubmit()
    }
  }, [timeRemaining, attempt, submitted, submitting, handleSubmit])

  const handleAnswer = useCallback(
    (questionId: string, value: string) => {
      setAnswers((prev) => {
        const next = { ...prev, [questionId]: value }
        if (attempt) saveAnswers(attempt.id, next)
        return next
      })
    },
    [attempt],
  )

  const handleRetake = useCallback(async () => {
    if (!assessment) return
    router.replace(`/assessments/${aid}/take`) // clear ?attempt=
    autoSubmittedRef.current = false
    try {
      const fresh = await assessmentsApi.startAttempt(aid)
      setAttempt(fresh)
      setAnswers({})
      setSubmitted(null)
      try {
        localStorage.setItem(attemptStorageKey(aid), fresh.id)
      } catch {}
      if (assessment.time_limit_seconds != null) {
        const startedMs = new Date(fresh.started_at).getTime()
        const deadline = startedMs + assessment.time_limit_seconds * 1000
        setTimeRemaining(
          Math.max(0, Math.floor((deadline - Date.now()) / 1000)),
        )
      } else {
        setTimeRemaining(null)
      }
    } catch {
      toast.error(t('assessment.creationFailed'))
    }
  }, [assessment, aid, router, t])

  // ── Render ──────────────────────────────────────────────────────────
  if (loading) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <LoadingSpinner size="lg" />
        </div>
      </AppShell>
    )
  }

  if (error || !assessment) {
    return (
      <AppShell>
        <div className="p-6 space-y-4">
          <p className="text-muted-foreground">
            {error || t('assessment.notFound')}
          </p>
          <Link href="/assessments">
            <Button variant="outline">{t('assessment.backToList')}</Button>
          </Link>
        </div>
      </AppShell>
    )
  }

  if (submitted) {
    return (
      <ResultsView
        assessment={assessment}
        result={submitted}
        onRetake={handleRetake}
      />
    )
  }

  const questions = attempt?.questions ?? []
  const timerWarning = timeRemaining !== null && timeRemaining <= 30 && timeRemaining > 0

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6 max-w-3xl">
          <div className="flex items-start justify-between gap-4">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {assessment.title}
              </h1>
              <p className="text-muted-foreground mt-1">
                {t('assessment.takingDesc', { count: questions.length })}
              </p>
            </div>
            {timeRemaining !== null && (
              <div
                className={`text-2xl font-mono ${
                  timerWarning ? 'text-destructive font-bold' : ''
                }`}
                aria-live="polite"
              >
                {formatTime(timeRemaining)}
              </div>
            )}
          </div>

          {questions.map((q) => {
            const options = parseOptions(q.options)
            return (
              <Card key={q.id}>
                <CardHeader>
                  <CardTitle className="text-base">
                    {q.ordinal + 1}. {q.question_text}
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-2">
                  {options.map((opt, i) => (
                    <label
                      key={i}
                      className={`flex items-center gap-2 p-2 rounded cursor-pointer border hover:bg-muted/50 ${
                        answers[q.id] === opt
                          ? 'border-primary bg-muted'
                          : ''
                      }`}
                    >
                      <input
                        type="radio"
                        name={`q-${q.id}`}
                        value={opt}
                        checked={answers[q.id] === opt}
                        onChange={(e) => handleAnswer(q.id, e.target.value)}
                      />
                      <span>{opt}</span>
                    </label>
                  ))}
                </CardContent>
              </Card>
            )
          })}

          <div className="flex justify-end gap-2 pt-4">
            <Link href={`/assessments/${aid}`}>
              <Button variant="outline">{t('assessment.backToList')}</Button>
            </Link>
            <Button onClick={handleSubmit} disabled={submitting}>
              {submitting
                ? t('assessment.submitting')
                : t('assessment.submitAnswers')}
            </Button>
          </div>
        </div>
      </div>
    </AppShell>
  )
}

function ResultsView({
  assessment,
  result,
  onRetake,
}: {
  assessment: Assessment
  result: SubmitAttemptResponse
  onRetake: () => Promise<void>
}) {
  const { t } = useTranslation()
  const pct = Math.round(result.score * 100)
  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6 max-w-3xl">
          <div className="text-center space-y-2">
            <h1 className="font-display text-2xl font-bold tracking-tight">
              {t('assessment.results')}
            </h1>
            <p className="text-4xl font-bold">{pct}%</p>
            <p className="text-muted-foreground">
              {t('assessment.scoreLine', {
                correct: result.correct_count,
                total: result.total_questions,
              })}
            </p>
          </div>

          {result.results.map((r, i) => (
            <Card key={r.question_id}>
              <CardHeader>
                <CardTitle className="text-base flex items-center justify-between gap-2">
                  <span>{i + 1}. {r.question_text}</span>
                  <span
                    className={r.is_correct ? 'text-green-600' : 'text-destructive'}
                    aria-label={
                      r.is_correct ? t('assessment.correct') : t('assessment.incorrect')
                    }
                  >
                    {r.is_correct ? '✓' : '✗'}
                  </span>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-sm">
                <p>
                  <span className="text-muted-foreground">
                    {t('assessment.yourAnswer')}:{' '}
                  </span>
                  <span
                    className={
                      r.is_correct ? 'text-green-600' : 'text-destructive'
                    }
                  >
                    {r.user_answer || t('assessment.noAnswer')}
                  </span>
                </p>
                {!r.is_correct && (
                  <p>
                    <span className="text-muted-foreground">
                      {t('assessment.correctAnswer')}:{' '}
                    </span>
                    <span className="font-medium">{r.correct_answer}</span>
                  </p>
                )}
                {r.explanation && (
                  <p className="italic text-muted-foreground">
                    {r.explanation}
                  </p>
                )}
              </CardContent>
            </Card>
          ))}

          <div className="flex justify-center gap-2 pt-4">
            <Link href={`/assessments/${assessment.id}`}>
              <Button variant="outline">{t('assessment.backToList')}</Button>
            </Link>
            <Button onClick={onRetake}>{t('assessment.retake')}</Button>
          </div>
        </div>
      </div>
    </AppShell>
  )
}

export default function TakeAssessmentPage() {
  return (
    <Suspense
      fallback={
        <AppShell>
          <div className="flex items-center justify-center min-h-[60vh]">
            <LoadingSpinner size="lg" />
          </div>
        </AppShell>
      }
    >
      <TakeAssessmentContent />
    </Suspense>
  )
}
