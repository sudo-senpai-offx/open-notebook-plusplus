'use client'

import { useCallback, useEffect, useState } from 'react'
import { useParams, useRouter } from 'next/navigation'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { Badge } from '@/components/ui/badge'
import { useTranslation } from '@/lib/hooks/use-translation'
import { assessmentsApi } from '@/lib/api/assessments'
import type {
  Assessment,
  AssessmentQuestion,
  AttemptSummary,
} from '@/lib/types/assessments'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Plus } from 'lucide-react'
import { toast } from 'sonner'

function parseOptions(raw: string): string[] {
  try {
    const arr = JSON.parse(raw)
    return Array.isArray(arr) ? arr.map(String) : []
  } catch {
    return []
  }
}

export default function AssessmentDetailPage() {
  const { t } = useTranslation()
  const params = useParams<{ id: string }>()
  const router = useRouter()
  const aid = params.id

  const [assessment, setAssessment] = useState<Assessment | null>(null)
  const [questions, setQuestions] = useState<AssessmentQuestion[]>([])
  const [attempts, setAttempts] = useState<AttemptSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [adding, setAdding] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)

  const fetchAll = useCallback(async () => {
    setLoading(true)
    try {
      const [a, qs, atts] = await Promise.all([
        assessmentsApi.get(aid),
        assessmentsApi.listQuestions(aid),
        assessmentsApi.listAttempts(aid),
      ])
      setAssessment(a)
      setQuestions(qs)
      setAttempts(atts)
    } catch {
      setAssessment(null)
      setQuestions([])
      setAttempts([])
    } finally {
      setLoading(false)
    }
  }, [aid])

  useEffect(() => {
    fetchAll()
  }, [fetchAll])

  const handleGenerate = useCallback(async () => {
    setGenerating(true)
    try {
      await assessmentsApi.generateQuestions(aid)
      await fetchAll()
    } catch (err) {
      const e = err as { response?: { data?: { error?: string } } }
      const msg = e.response?.data?.error || t('assessment.generationFailed')
      toast.error(msg)
    } finally {
      setGenerating(false)
    }
  }, [aid, fetchAll, t])

  const handleStartAttempt = useCallback(async () => {
    try {
      // Clear any stored attempt so /take starts fresh
      try {
        localStorage.removeItem(`onpp_assessment_${aid}_attempt`)
      } catch {}
      router.push(`/assessments/${aid}/take`)
    } catch {}
  }, [aid, router])

  if (loading) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <LoadingSpinner size="lg" />
        </div>
      </AppShell>
    )
  }

  if (!assessment) {
    return (
      <AppShell>
        <div className="p-6">
          <p className="text-muted-foreground">{t('assessment.notFound')}</p>
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div className="flex items-start justify-between gap-4">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {assessment.title}
              </h1>
              {assessment.description && (
                <p className="text-muted-foreground mt-1">
                  {assessment.description}
                </p>
              )}
            </div>
            <Button
              onClick={handleStartAttempt}
              disabled={questions.length === 0}
              title={
                questions.length === 0
                  ? t('assessment.noQuestions')
                  : undefined
              }
            >
              {t('assessment.startAttempt')}
            </Button>
          </div>
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold">
                {t('assessment.questions')} ({questions.length})
              </h2>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setAdding((v) => !v)}
                >
                  <Plus className="h-4 w-4 mr-1" />
                  {t('assessment.addQuestion')}
                </Button>
                <Button
                  size="sm"
                  onClick={handleGenerate}
                  disabled={generating || questions.length > 0}
                  title={
                    questions.length > 0
                      ? t('assessment.generationAlreadyHasQuestions')
                      : undefined
                  }
                >
                  {generating
                    ? t('assessment.generatingQuestions')
                    : t('assessment.generateQuestions')}
                </Button>
              </div>
            </div>

            {adding && (
              <QuestionForm
                assessmentId={aid}
                onCancel={() => setAdding(false)}
                onSaved={() => {
                  setAdding(false)
                  fetchAll()
                }}
              />
            )}

            {questions.length === 0 && !adding ? (
              <Card>
                <CardContent className="pt-6">
                  <p className="text-muted-foreground text-center">
                    {t('assessment.noQuestions')}
                  </p>
                </CardContent>
              </Card>
            ) : (
              <div className="space-y-3">
                {questions.map((q) => (
                  <QuestionCard
                    key={q.id}
                    question={q}
                    isEditing={editingId === q.id}
                    onEdit={() => setEditingId(q.id)}
                    onCancelEdit={() => setEditingId(null)}
                    onSaved={() => {
                      setEditingId(null)
                      fetchAll()
                    }}
                    onDeleted={() => fetchAll()}
                  />
                ))}
              </div>
            )}
          </div>

          {/* Attempt history */}
          <div className="space-y-4">
            <h2 className="text-lg font-semibold">
              {t('assessment.attemptHistory')} ({attempts.length})
            </h2>
            {attempts.length === 0 ? (
              <Card>
                <CardContent className="pt-6">
                  <p className="text-muted-foreground text-center">
                    {t('assessment.noAttempts')}
                  </p>
                </CardContent>
              </Card>
            ) : (
              <div className="space-y-2">
                {attempts.map((att) => (
                  <Card
                    key={att.id}
                    className="cursor-pointer hover:border-primary"
                    onClick={() =>
                      router.push(`/assessments/${aid}/take?attempt=${att.id}`)
                    }
                  >
                    <CardContent className="pt-4 flex items-center justify-between">
                      <div>
                        <p className="text-sm font-medium">
                          {att.submitted_at
                            ? t('assessment.submittedAt', {
                                date: new Date(
                                  att.submitted_at,
                                ).toLocaleString(),
                              })
                            : t('assessment.inProgress')}
                        </p>
                        <p className="text-xs text-muted-foreground">
                          {t('assessment.startedAt', {
                            date: new Date(
                              att.started_at,
                            ).toLocaleString(),
                          })}
                        </p>
                      </div>
                      <div className="text-right">
                        {att.score !== null ? (
                          <p className="text-lg font-bold">
                            {Math.round(att.score * 100)}%
                          </p>
                        ) : (
                          <Badge variant="outline">
                            {t('assessment.inProgress')}
                          </Badge>
                        )}
                      </div>
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
          </div>
          <div className="space-y-4">
            <h2 className="text-lg font-semibold">
              {t('assessment.questions')} ({questions.length})
            </h2>
      </div>
        </div>
      </div>
    </AppShell>
  )
}

function QuestionCard({
  question,
  isEditing,
  onEdit,
  onCancelEdit,
  onSaved,
  onDeleted,
}: {
  question: AssessmentQuestion
  isEditing: boolean
  onEdit: () => void
  onCancelEdit: () => void
  onSaved: () => void
  onDeleted: () => void
}) {
  const { t } = useTranslation()
  const options = parseOptions(question.options)

  const handleDelete = async () => {
    try {
      await assessmentsApi.deleteQuestion(question.id)
      onDeleted()
    } catch {
      toast.error(t('assessment.creationFailed'))
    }
  }

  if (isEditing) {
    return (
      <QuestionForm
        assessmentId={question.assessment_id}
        initialQuestion={question}
        onCancel={onCancelEdit}
        onSaved={onSaved}
      />
    )
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">
          {t('assessment.questionOrdinal', { n: question.ordinal + 1 })} —{' '}
          {question.question_type}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-2">
        <p className="text-sm font-medium">{question.question_text}</p>
        {options.length > 0 && (
          <ul className="text-sm text-muted-foreground list-disc pl-5">
            {options.map((o, i) => (
              <li
                key={i}
                className={
                  o === question.correct_answer
                    ? 'font-semibold text-foreground'
                    : ''
                }
              >
                {o}
                {o === question.correct_answer && ' ✓'}
              </li>
            ))}
          </ul>
        )}
        {question.explanation && (
          <p className="text-xs text-muted-foreground italic">
            {question.explanation}
          </p>
        )}
        <div className="flex gap-2 pt-2">
          <Button size="sm" variant="outline" onClick={onEdit}>
            {t('assessment.editQuestion')}
          </Button>
          <Button size="sm" variant="outline" onClick={handleDelete}>
            {t('assessment.deleteQuestion')}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

function QuestionForm({
  assessmentId,
  initialQuestion,
  onCancel,
  onSaved,
}: {
  assessmentId: string
  initialQuestion?: AssessmentQuestion
  onCancel: () => void
  onSaved: () => void
}) {
  const { t } = useTranslation()
  const [questionText, setQuestionText] = useState(
    initialQuestion?.question_text ?? '',
  )
  const [questionType, setQuestionType] = useState(
    initialQuestion?.question_type ?? 'multiple_choice',
  )
  const [optionsText, setOptionsText] = useState(
    initialQuestion
      ? parseOptions(initialQuestion.options).join('\n')
      : '',
  )
  const [correctAnswer, setCorrectAnswer] = useState(
    initialQuestion?.correct_answer ?? '',
  )
  const [explanation, setExplanation] = useState(
    initialQuestion?.explanation ?? '',
  )
  const [saving, setSaving] = useState(false)

  const parsedOptions =
    questionType === 'true_false'
      ? ['true', 'false']
      : optionsText.split('\n').map((s) => s.trim()).filter(Boolean)

  const handleSave = async () => {
    if (!questionText.trim()) {
      toast.error(t('assessment.questionTextRequired'))
      return
    }
    if (parsedOptions.length === 0) {
      toast.error(t('assessment.questionOptionsRequired'))
      return
    }
    if (!parsedOptions.includes(correctAnswer)) {
      toast.error(t('assessment.correctAnswerInvalid'))
      return
    }
    setSaving(true)
    try {
      if (initialQuestion) {
        await assessmentsApi.updateQuestion(initialQuestion.id, {
          question_text: questionText.trim(),
          question_type: questionType,
          options: parsedOptions,
          correct_answer: correctAnswer,
          explanation: explanation.trim() || undefined,
        })
      } else {
        await assessmentsApi.createQuestion(assessmentId, {
          question_text: questionText.trim(),
          question_type: questionType,
          options: parsedOptions,
          correct_answer: correctAnswer,
          explanation: explanation.trim() || undefined,
        })
      }
      onSaved()
    } catch {
      toast.error(t('assessment.creationFailed'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Card>
      <CardContent className="space-y-3 pt-4">
        <Textarea
          value={questionText}
          onChange={(e) => setQuestionText(e.target.value)}
          placeholder={t('assessment.questionTextPlaceholder')}
          rows={2}
        />
        <div className="flex gap-2">
          <select
            value={questionType}
            onChange={(e) => setQuestionType(e.target.value)}
            className="border rounded px-2 py-1 text-sm"
          >
            <option value="multiple_choice">
              {t('assessment.typeMultipleChoice')}
            </option>
            <option value="true_false">
              {t('assessment.typeTrueFalse')}
            </option>
          </select>
        </div>
        {questionType === 'multiple_choice' && (
          <Textarea
            value={optionsText}
            onChange={(e) => setOptionsText(e.target.value)}
            placeholder={t('assessment.questionOptionsPlaceholder')}
            rows={4}
          />
        )}
        <select
          value={correctAnswer}
          onChange={(e) => setCorrectAnswer(e.target.value)}
          className="border rounded px-2 py-1 text-sm w-full"
        >
          <option value="">{t('assessment.correctAnswerPlaceholder')}</option>
          {parsedOptions.map((o, i) => (
            <option key={i} value={o}>
              {o}
            </option>
          ))}
        </select>
        <Textarea
          value={explanation}
          onChange={(e) => setExplanation(e.target.value)}
          placeholder={t('assessment.questionExplanationPlaceholder')}
          rows={2}
        />
        <div className="flex gap-2">
          <Button size="sm" onClick={handleSave} disabled={saving}>
            {t('assessment.saveQuestion')}
          </Button>
          <Button size="sm" variant="outline" onClick={onCancel}>
            {t('assessment.cancel')}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}
