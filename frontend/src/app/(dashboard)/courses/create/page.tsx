"use client"

import { useState, useCallback } from "react"
import { AppShell } from "@/components/layout/AppShell"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Label } from "@/components/ui/label"
import { Badge } from "@/components/ui/badge"
import { useTranslation } from "@/lib/hooks/use-translation"
import { courseApi } from "@/lib/api/course"
import type { BloomMix } from "@/lib/types/api"

const STEPS: readonly { number: number; title: string; description: string }[] = [
  { number: 0, title: "Brief", description: "Topic, audience, Bloom mix" },
  { number: 1, title: "Objectives", description: "Measurable learning objectives" },
  { number: 2, title: "Outline", description: "Module and lesson sequence" },
  { number: 3, title: "Lessons", description: "Lesson content and blocks" },
  { number: 4, title: "Assessments", description: "Aligned assessment items" },
  { number: 5, title: "Publish", description: "Alignment audit and export" },
]

const BLOOM_PRESETS: Record<string, BloomMix> = {
  foundational: { remember: 30, understand: 30, apply: 20, analyze: 10, evaluate: 5, create: 5 },
  applied: { remember: 10, understand: 15, apply: 30, analyze: 25, evaluate: 15, create: 5 },
  advanced: { remember: 5, understand: 10, apply: 20, analyze: 25, evaluate: 20, create: 20 },
}

const BLOOM_BADGE: Record<string, string> = {
  remember: "bg-blue-50 text-blue-700 border-blue-200",
  understand: "bg-green-50 text-green-700 border-green-200",
  apply: "bg-amber-50 text-amber-700 border-amber-200",
  analyze: "bg-orange-50 text-orange-700 border-orange-200",
  evaluate: "bg-purple-50 text-purple-700 border-purple-200",
  create: "bg-red-50 text-red-700 border-red-200",
}

export default function CreateCoursePage() {
  const { t } = useTranslation()
  const [notebooks, setNotebooks] = useState<{ id: string; name: string }[]>([])
  const [selectedNotebook, setSelectedNotebook] = useState<string | null>(null)

  // Step 0: Brief
  const [step, setStep] = useState(0)
  const [draft, setDraft] = useState<{
    id: string | null
    stage: string
    status: string
    payload: any
    alignment_report: any
  } | null>(null)
  const [loading, setLoading] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showReasoning, setShowReasoning] = useState<Set<string>>(new Set())

  // Brief form state
  const [topic, setTopic] = useState("")
  const [audience, setAudience] = useState("general")
  const [priorKnowledge, setPriorKnowledge] = useState("beginner")
  const [bloomPreset, setBloomPreset] = useState("foundational")
  const [estimatedDurationDays, setEstimatedDurationDays] = useState("")
  const [customMix, setCustomMix] = useState<BloomMix>({
    remember: 30, understand: 30, apply: 20, analyze: 10, evaluate: 5, create: 5,
  })

  const getBloomMix = useCallback((): BloomMix => {
    if (bloomPreset === "custom") return customMix
    return BLOOM_PRESETS[bloomPreset] || BLOOM_PRESETS.foundational
  }, [bloomPreset, customMix])

  const mixSum = useCallback(() => {
    const mix = getBloomMix()
    return Object.values(mix).reduce((a, b) => a + b, 0)
  }, [getBloomMix])

  // Load notebooks
  const loadNotebooks = useCallback(async () => {
    try {
      const { notebooksApi } = await import("@/lib/api/notebooks")
      const data = await notebooksApi.list()
      setNotebooks(data.map((n: any) => ({ id: n.id, name: n.name })))
    } catch {
      // Notebooks may not be available yet
    }
  }, [])

  const [notebooksLoaded, setNotebooksLoaded] = useState(false)

  const handleNotebookSelect = async () => {
    if (!notebooksLoaded) {
      await loadNotebooks()
      setNotebooksLoaded(true)
    }
  }

  const handleCreateBrief = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setLoading(true)

    if (!selectedNotebook) {
      setError("Please select a notebook")
      setLoading(false)
      return
    }

    if (!topic.trim()) {
      setError("Topic is required")
      setLoading(false)
      return
    }

    if (mixSum() !== 100) {
      setError("Bloom mix must sum to 100%")
      setLoading(false)
      return
    }

    try {
      const result = await courseApi.createDraft(selectedNotebook, {
        course_id: null,
        topic,
        audience,
        prior_knowledge: priorKnowledge,
        bloom_mix: (getBloomMix() as unknown) as Record<string, number>,
        estimated_duration_days: estimatedDurationDays ? parseInt(estimatedDurationDays, 10) : undefined,
        notebook_id: selectedNotebook,
        model_tier: "cloud",
        token_budget: 200000,
      })
      setDraft(result)
      syncEditorsFromDraft(result)
      setStep(1)
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to create draft")
    } finally {
      setLoading(false)
    }
  }

  // ── Stage content editors (C1-C4) ──
  const [objectives, setObjectives] = useState<Array<{
    title: string
    description: string
    bloom_level: string
    bloom_verb: string
    condition: string | null
    criterion: string | null
    order_index: number
  }>>([])

  const [outline, setOutline] = useState<Array<{
    module_title: string
    lessons: Array<{
      title: string
      order_index: number
      objective_ids: string[]
    }>
  }>>([])

  const [lessons, setLessons] = useState<Array<{
    module_title: string
    title: string
    content: string
    order_index: number
    objective_ids: string[]
    block_type: string
    source_id: string | null
    transformation_id: string | null
    ai_generated: boolean
  }>>([])

  const [activeLessonIndex, setActiveLessonIndex] = useState<number | null>(null)
  const [lessonEditMode, setLessonEditMode] = useState<Set<number>>(new Set())

  const [assessments, setAssessments] = useState<Array<{
    objective_id: string
    objective_title: string
    item_type: string
    question: string
    answer: string
    options: string[]
    bloom_level: string
    points: number
    order_index: number
  }>>([])

  const [alignmentReport, setAlignmentReport] = useState<{
    passed: boolean
    defects: Array<{ code: string; message: string; severity: string }>
    stats: any
  } | null>(null)

  // ── Sync draft payload into local editors on step enter ──
  const syncEditorsFromDraft = useCallback((d: { id: string | null; stage: string; status: string; payload: any; alignment_report: any } | null) => {
    if (!d) return
    const p = d.payload as any
    if (p.objectives) {
      setObjectives(
        (p.objectives as any[]).map((o: any, i: number) => ({
          title: o.title || "",
          description: o.description || "",
          bloom_level: o.bloom_level || "understand",
          bloom_verb: o.bloom_verb || "explain",
          condition: o.condition ?? null,
          criterion: o.criterion ?? null,
          order_index: o.order_index ?? i,
        }))
      )
    }
    if (p.outline?.modules) {
      setOutline(
        p.outline.modules.map((m: any, mi: number) => ({
          module_title: m.module_title || `Module ${mi + 1}`,
          lessons: (m.lessons || []).map((l: any, li: number) => ({
            title: l.title || `Lesson ${li + 1}`,
            order_index: l.order_index ?? li,
            objective_ids: l.objective_ids || [],
          })),
        }))
      )
    }
    if (p.lessons) {
      setLessons(
        (p.lessons as any[]).map((l: any) => ({
          module_title: l.module_title || "",
          title: l.title || "",
          content: l.content || "",
          order_index: l.order_index ?? 0,
          objective_ids: l.objective_ids || [],
          block_type: l.block_type || "source_grounded",
          source_id: l.source_id ?? null,
          transformation_id: l.transformation_id ?? null,
          ai_generated: l.ai_generated ?? false,
        }))
      )
    }
    if (p.assessments) {
      setAssessments(
        (p.assessments as any[]).map((a: any) => ({
          objective_id: a.objective_id || "",
          objective_title: a.objective_title || "",
          item_type: a.item_type || "multiple_choice",
          question: a.question || "",
          answer: a.answer || "",
          options: a.options || [],
          bloom_level: a.bloom_level || "understand",
          points: a.points ?? 1,
          order_index: a.order_index ?? 0,
        }))
      )
    }
    setAlignmentReport(p.alignment_report ?? null)
  }, [])

  // ── Generate stage ──
  const handleGenerate = async () => {
    if (!draft?.id) return
    setError(null)
    setGenerating(true)
    try {
      const result = await courseApi.generateStage(draft.id, {
        stage: stageKey,
        artifact_tier: undefined,
        regenerate: false,
      })
      setDraft(result.draft)
      syncEditorsFromDraft(result.draft)
    } catch (err: any) {
      setError(err.response?.data?.detail || "Generation failed")
    } finally {
      setGenerating(false)
    }
  }

  // ── Advance ──
  const handleAdvance = async () => {
    if (!draft?.id) return
    setError(null)
    setLoading(true)
    try {
      const result = await courseApi.advanceDraft(draft.id, {})
      setDraft(result.draft)
      syncEditorsFromDraft(result.draft)
      setStep((s) => Math.min(s + 1, 5))
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to advance")
    } finally {
      setLoading(false)
    }
  }

  // ── Approve ──
  const handleApprove = async (checkpoint: string) => {
    if (!draft?.id) return
    setError(null)
    setLoading(true)
    try {
      const result = await courseApi.approveDraft(draft.id, {
        checkpoint,
        approved: true,
      })
      setDraft(result.draft)
      if (result.message.includes("published")) {
        setStep(5)
      } else {
        setStep((s) => Math.min(s + 1, 5))
      }
    } catch (err: any) {
      const detail = err.response?.data?.detail || "Approval failed"
      if (typeof detail === "object" && detail.defects) {
        setError(
          `Alignment audit blocked: ${detail.defects.length} defect(s). ` +
          detail.defects.map((d: any) => d.message).join("; ")
        )
      } else {
        setError(String(detail))
      }
    } finally {
      setLoading(false)
    }
  }

  const currentStep = STEPS[step]
  const stageKey = currentStep.title.toLowerCase()
  const telemetry = draft?.payload._telemetry?.[stageKey]

  return (
    <AppShell>
      <div className="flex-1 p-6">
        <div className="mb-6">
          <h1 className="font-display text-2xl font-bold tracking-tight">
            {t("courses.createTitle")}
          </h1>
          <p className="text-muted-foreground text-sm">
            {t("courses.createDesc")}
          </p>
        </div>

        {/* Step indicator */}
        <div className="mb-6">
          <div className="flex items-center justify-between mb-3">
            <span className="text-sm font-medium">
              {t("courses.checkpoint", { step: step + 1, total: STEPS.length })}
            </span>
            <Badge variant="outline">
              {currentStep.title}
            </Badge>
          </div>
          <div className="flex gap-1">
            {STEPS.map((s) => {
              const completed = s.number < step
              const active = s.number === step
              return (
                <div
                  key={s.number}
                  className="flex items-center flex-1"
                >
                  <div
                    className={`flex items-center justify-center w-8 h-8 rounded-full border-2 text-sm font-medium transition-colors ${
                      completed
                        ? "bg-primary border-primary text-primary-foreground"
                        : active
                          ? "border-primary text-primary bg-primary/10"
                          : "border-border text-muted-foreground bg-card"
                    }`}
                  >
                    {completed ? "✓" : s.number}
                  </div>
                  <div className="ml-2 min-w-0">
                    <p className={`text-xs font-medium ${
                      active ? "text-foreground" : "text-muted-foreground"
                    }`}>{s.title}</p>
                    <p className={`text-[10px] ${
                      active ? "text-primary" : "text-muted-foreground/80"
                    }`}>{s.description}</p>
                  </div>
                </div>
              )
            })}
          </div>
        </div>

        {/* Step 0: Brief form */}
        {step === 0 && (
          <Card>
            <CardHeader>
              <CardTitle>{t("courses.brief")}</CardTitle>
              <CardDescription>
                {t("courses.briefDesc")}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="notebook">{t("courses.notebook")}</Label>
                <Select
                  value={selectedNotebook || ""}
                  onValueChange={setSelectedNotebook}
                  disabled={loading}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue placeholder={t("courses.selectNotebook")} />
                  </SelectTrigger>
                  <SelectContent>
                    {notebooks.length === 0 && (
                      <SelectItem
                        value=""
                        disabled
                        onSelect={handleNotebookSelect}
                      >
                        {t("courses.loadingNotebooks")}
                      </SelectItem>
                    )}
                    {notebooks.map((n) => (
                      <SelectItem key={n.id} value={n.id}>
                        {n.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-2">
                <Label htmlFor="topic">{t("courses.topic")}</Label>
                <Input
                  id="topic"
                  value={topic}
                  onChange={(e) => setTopic(e.target.value)}
                  placeholder={t("courses.topicPlaceholder")}
                  disabled={loading}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="audience">{t("courses.audience")}</Label>
                <Input
                  id="audience"
                  value={audience}
                  onChange={(e) => setAudience(e.target.value)}
                  placeholder={t("courses.audiencePlaceholder")}
                  disabled={loading}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="priorKnowledge">{t("courses.priorKnowledge")}</Label>
                <Input
                  id="priorKnowledge"
                  value={priorKnowledge}
                  onChange={(e) => setPriorKnowledge(e.target.value)}
                  placeholder={t("courses.priorKnowledgePlaceholder")}
                  disabled={loading}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="bloomPreset">{t("courses.bloomMix")}</Label>
                <Select
                  value={bloomPreset}
                  onValueChange={setBloomPreset}
                  disabled={loading}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue placeholder={t("courses.selectPreset")} />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="foundational">{t("courses.presetFoundational")}</SelectItem>
                    <SelectItem value="applied">{t("courses.presetApplied")}</SelectItem>
                    <SelectItem value="advanced">{t("courses.presetAdvanced")}</SelectItem>
                    <SelectItem value="custom">{t("courses.presetCustom")}</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              {bloomPreset === "custom" && (
                <div className="space-y-2 p-3 bg-muted rounded-lg border">
                  <p className="text-xs text-muted-foreground mb-2">
                    {t("courses.adjustMix")}
                  </p>
                  {Object.entries(customMix).map(([level, value]) => (
                    <div key={level} className="flex items-center gap-2">
                      <span className="text-xs w-16">{level}</span>
                      <input
                        type="range"
                        min="0"
                        max="100"
                        step="5"
                        value={value}
                        onChange={(e) =>
                          setCustomMix({ ...customMix, [level]: parseInt(e.target.value, 10) })
                        }
                        className="flex-1 h-1 bg-primary rounded-lg appearance-none cursor-pointer accent-primary"
                      />
                      <span className="text-xs w-8 text-right">{value}%</span>
                    </div>
                  ))}
                  <div className="text-xs mt-2">
                    {mixSum() !== 100
                      ? `Sum: ${mixSum()}% (must be 100%)`
                      : "Sum: 100% ✓"}
                  </div>
                </div>
              )}
              <div className="space-y-2">
                <Label htmlFor="duration">{t("courses.estimatedDuration")}</Label>
                <Input
                  id="duration"
                  type="number"
                  min="1"
                  value={estimatedDurationDays}
                  onChange={(e) => setEstimatedDurationDays(e.target.value)}
                  placeholder={t("courses.durationPlaceholder")}
                  disabled={loading}
                />
              </div>
              {error && (
                <div className="rounded-md bg-red-50 p-3 text-sm text-red-600">
                  {error}
                </div>
              )}
              <Button
                type="submit"
                onClick={handleCreateBrief}
                disabled={loading || !topic.trim() || !selectedNotebook || mixSum() !== 100}
              >
                {loading ? t("common.creating") : t("courses.createDraft")}
              </Button>
            </CardContent>
          </Card>
        )}

        {/* Steps 1-4: Stage content review & edit */}
        {step >= 1 && step <= 4 && draft && (
          <Card>
            <CardHeader>
              <CardTitle>{currentStep.title}</CardTitle>
              <CardDescription>
                {currentStep.description}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {/* Stage telemetry strip */}
              {telemetry && (
                <div className="flex items-center justify-between gap-4 p-2 rounded border bg-muted/50 text-xs mb-3">
                  <div className="flex items-center gap-2">
                    <Badge variant="secondary">{telemetry.provider_used}</Badge>
                    <Badge variant="outline">{telemetry.artifact_tier_used}</Badge>
                    <span className="text-muted-foreground">
                      {telemetry.latency_ms}ms · {telemetry.input_chars} → {telemetry.output_chars} ch
                    </span>
                  </div>
                  {telemetry.reasoning_content && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => {
                        setShowReasoning((prev) => {
                          const next = new Set(prev)
                          if (next.has(stageKey)) next.delete(stageKey)
                          else next.add(stageKey)
                          return next
                        })
                      }}
                    >
                      {showReasoning.has(stageKey) ? "Hide reasoning" : "Show reasoning"}
                    </Button>
                  )}
                  {telemetry.reasoning_content && showReasoning.has(stageKey) && (
                    <details className="mt-2 text-xs text-muted-foreground w-full">
                      <summary className="cursor-pointer">{t("courses.reasoning")}</summary>
                      <pre className="mt-1 p-2 rounded bg-background border">{telemetry.reasoning_content}</pre>
                    </details>
                  )}
                </div>
              )}

              <div className="flex items-center justify-between gap-2">
                <div className="text-sm text-muted-foreground">
                  {t("courses.stageDesc", { stage: currentStep.title })}
                </div>
                <Button
                  onClick={handleGenerate}
                  disabled={generating || !draft?.id}
                >
                  {generating
                    ? t("courses.generating")
                    : draft.payload?.objectives || draft.payload?.outline || draft.payload?.lessons || draft.payload?.assessments
                      ? t("courses.regenerate", { stage: currentStep.title })
                      : t("courses.generate", { stage: currentStep.title })}
                </Button>
              </div>

              {draft && (
                <div className="mt-3 text-xs text-muted-foreground">
                  <p>{t("courses.draftId")}: {draft.id}</p>
                  <p>{t("courses.draftStage")}: {draft.stage}</p>
                  <p>{t("courses.draftStatus")}: {draft.status}</p>
                </div>
              )}

              {/* C1: Objectives */}
              {step === 1 && (
                <div className="space-y-3">
                  {objectives.length === 0 && (
                    <p className="text-xs text-muted-foreground">
                      No objectives yet. Click "Generate Objectives" to create them.
                    </p>
                  )}
                  {objectives.map((obj, i) => (
                    <Card key={i} className="border-l-2 border-primary p-3">
                      <div className="flex items-center justify-between mb-1">
                        <span className="text-xs font-medium">{obj.title}</span>
                        <Badge variant="secondary" className={BLOOM_BADGE[obj.bloom_level] || "bg-secondary text-secondary-foreground"}>
                          {obj.bloom_level}
                        </Badge>
                      </div>
                      <Textarea
                        value={obj.description}
                        onChange={(e) => {
                          const next = [...objectives]
                          next[i].description = e.target.value
                          setObjectives(next)
                        }}
                        className="text-xs"
                        rows={2}
                        placeholder={t("courses.objectiveDescription")}
                      />
                      <div className="flex items-center gap-2 mt-1">
                        <Label htmlFor={`bloom-${i}`} className="text-[10px] text-muted-foreground">
                          {t("courses.bloomLevel")}
                        </Label>
                        <Select
                          value={obj.bloom_level}
                          onValueChange={(v) => {
                            const next = [...objectives]
                            next[i].bloom_level = v
                            setObjectives(next)
                          }}
                        >
                          <SelectTrigger className="w-24 text-xs" id={`bloom-${i}`}>
                            <SelectValue placeholder={obj.bloom_level} />
                          </SelectTrigger>
                          <SelectContent>
                            {["remember","understand","apply","analyze","evaluate","create"].map((b) => (
                              <SelectItem key={b} value={b}>{b}</SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => setObjectives(objectives.filter((_, j) => j !== i))}
                        >
                          {t("courses.remove")}
                        </Button>
                      </div>
                    </Card>
                  ))}
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setObjectives([...objectives, {
                      title: "", description: "", bloom_level: "understand", bloom_verb: "explain",
                      condition: null, criterion: null, order_index: objectives.length,
                    }])}
                  >
                    {t("courses.addObjective")}
                  </Button>
                  {error && (
                    <div className="rounded-md bg-red-50 p-3 text-sm text-red-600">{error}</div>
                  )}
                </div>
              )}

              {/* C2: Outline */}
              {step === 2 && (
                <div className="space-y-3">
                  {outline.length === 0 && (
                    <p className="text-xs text-muted-foreground">
                      No outline yet. Click "Generate Outline" to create modules and lessons.
                    </p>
                  )}
                  {outline.map((module, mi) => (
                    <Card key={mi} className="p-3">
                      <div className="flex items-center gap-2 mb-2">
                        <Input
                          value={module.module_title}
                          onChange={(e) => {
                            const next = [...outline]
                            next[mi].module_title = e.target.value
                            setOutline(next)
                          }}
                          className="text-sm font-medium"
                          placeholder="Module title"
                        />
                      </div>
                      <div className="space-y-1">
                        {module.lessons.map((lesson, li) => (
                          <div key={li} className="flex items-center gap-2">
                            <span className="text-xs text-muted-foreground">{li + 1}.</span>
                            <Input
                              value={lesson.title}
                              onChange={(e) => {
                                const next = [...outline]
                                next[mi].lessons[li].title = e.target.value
                                setOutline(next)
                              }}
                              className="text-xs w-48"
                              placeholder="Lesson title"
                            />
                            <Select
                              value={lesson.objective_ids.join(",")}
                              onValueChange={(v) => {
                                const next = [...outline]
                                next[mi].lessons[li].objective_ids = v ? v.split(",") : []
                                setOutline(next)
                              }}
                            >
                              <SelectTrigger className="text-xs w-32">
                                <SelectValue placeholder="objectives" />
                              </SelectTrigger>
                              <SelectContent>
                                <SelectItem value="">objectives</SelectItem>
                                {objectives.map((o, oi) => (
                                  <SelectItem key={oi} value={String(oi)}>{o.title}</SelectItem>
                                ))}
                              </SelectContent>
                            </Select>
                          </div>
                        ))}
                      </div>
                    </Card>
                  ))}
                  {error && (
                    <div className="rounded-md bg-red-50 p-3 text-sm text-red-600">{error}</div>
                  )}
                </div>
              )}

              {/* C3: Lessons */}
              {step === 3 && (
                <div className="space-y-4">
                  {lessons.length === 0 && (
                    <p className="text-xs text-muted-foreground">
                      No lessons yet. Click "Generate Lessons" to create lesson content.
                    </p>
                  )}
                  <div className="flex gap-2">
                    {lessons.map((lesson, li) => (
                      <Button
                        key={li}
                        onClick={() => setActiveLessonIndex(activeLessonIndex === li ? null : li)}
                        className={`flex-1 text-left text-xs px-3 py-2 border rounded ${
                          activeLessonIndex === li
                            ? "bg-primary text-primary-foreground border-primary"
                            : "border-border text-muted-foreground hover:bg-muted"
                        }`}
                      >
                        {lesson.order_index + 1}. {lesson.title}
                        {lesson.ai_generated && <span className="text-[10px] ml-1 text-warning-foreground">AI</span>}
                      </Button>
                    ))}
                  </div>
                  {activeLessonIndex !== null && lessons[activeLessonIndex] && (
                    <Card className="p-0">
                      <CardHeader>
                        <CardTitle className="text-sm font-semibold">
                          {lessons[activeLessonIndex].title}
                        </CardTitle>
                        <CardDescription>
                          {lessons[activeLessonIndex].module_title} • {lessons[activeLessonIndex].block_type}
                        </CardDescription>
                      </CardHeader>
                      <CardContent className="p-3">
                        <div className="flex items-center gap-2 mb-2">
                          <Badge variant="secondary">{lessons[activeLessonIndex].block_type}</Badge>
                          <Badge variant="outline">{lessons[activeLessonIndex].objective_ids.length} objective(s)</Badge>
                          {lessons[activeLessonIndex].source_id && <Badge variant="outline">{t("courses.sourceLinked")}</Badge>}
                        </div>
                        {lessonEditMode.has(activeLessonIndex) ? (
                          <Textarea
                            value={lessons[activeLessonIndex].content}
                            onChange={(e) => {
                              const next = [...lessons]
                              next[activeLessonIndex].content = e.target.value
                              setLessons(next)
                            }}
                            className="w-full h-64 text-sm font-mono"
                          />
                        ) : (
                          <div className="whitespace-pre-wrap line-clamp-none text-sm leading-relaxed">
                            {lessons[activeLessonIndex].content.split("\n\n").map((p, pi) => (
                              <p key={pi} className="mb-2">{p}</p>
                            ))}
                          </div>
                        )}
                        <div className="flex gap-2 mt-3">
                          <Button
                            size="sm"
                            onClick={() => setLessonEditMode(prev => {
                              const next = new Set(prev)
                              if (next.has(activeLessonIndex!)) next.delete(activeLessonIndex!)
                              else next.add(activeLessonIndex!)
                              return next
                            })}
                          >
                            {lessonEditMode.has(activeLessonIndex) ? t("courses.preview") : t("courses.edit")}
                          </Button>
                        </div>
                      </CardContent>
                    </Card>
                  )}
                  {error && (
                    <div className="rounded-md bg-red-50 p-3 text-sm text-red-600">{error}</div>
                  )}
                </div>
              )}

              {/* C4: Assessments */}
              {step === 4 && (
                <div className="space-y-3">
                  {assessments.length === 0 && (
                    <p className="text-xs text-muted-foreground">
                      No assessments yet. Click "Generate Assessments" to create aligned items.
                    </p>
                  )}
                  {assessments.map((a, i) => (
                    <Card key={i} className="p-3">
                      <div className="flex items-center justify-between mb-1">
                        <span className="text-xs font-medium">{t("courses.question", { n: i + 1 })}</span>
                        <Badge variant="secondary" className={BLOOM_BADGE[a.bloom_level] || "bg-secondary text-secondary-foreground"}>
                          {a.bloom_level}
                        </Badge>
                      </div>
                      <div className="text-xs">{a.question}</div>
                      <div className="text-xs text-muted-foreground mt-1">
                        {t("courses.answer")}: {a.answer}
                      </div>
                      {a.options.length > 0 && (
                        <div className="text-xs text-muted-foreground mt-1">
                          {t("courses.options")}: {a.options.join(", ")}
                        </div>
                      )}
                    </Card>
                  ))}
                  {error && (
                    <div className="rounded-md bg-red-50 p-3 text-sm text-red-600">{error}</div>
                  )}
                </div>
              )}
            </CardContent>
          </Card>
        )}

        {/* Step 5: Publish */}
        {step === 5 && (
          <Card>
            <CardHeader>
              <CardTitle>{t("courses.publish")}</CardTitle>
              <CardDescription>
                {t("courses.publishDesc")}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="p-4 bg-muted rounded-lg border">
                <p className="text-sm">{t("courses.finalReview")}</p>
                {alignmentReport && (
                  <div className="mt-3">
                    <div className={`flex items-center gap-2 mb-2 ${
                      alignmentReport.passed ? "text-green-700" : "text-red-700"
                    }`}>
                      {alignmentReport.passed
                        ? "✓ " + t("courses.alignmentPassed")
                        : "✗ " + t("courses.alignmentFailed")}
                    </div>
                    {alignmentReport.defects.length > 0 && (
                      <ul className="text-xs text-muted-foreground space-y-1">
                        {alignmentReport.defects.map((d, i) => (
                          <li key={i}>
                            {d.severity === "error" ? "✗" : "⚠"} {d.message}
                          </li>
                        ))}
                      </ul>
                    )}
                    <div className="text-xs text-muted-foreground mt-2">
                      {t("courses.objectives")}: {alignmentReport.stats?.objective_count ?? 0} •
                      {t("courses.lessons")}: {alignmentReport.stats?.lesson_count ?? 0} •
                      {t("courses.assessments")}: {alignmentReport.stats?.assessment_count ?? 0}
                    </div>
                  </div>
                )}
                {draft && (
                  <div className="mt-3 text-xs text-muted-foreground">
                    <p>{t("courses.draftId")}: {draft.id}</p>
                    <p>{t("courses.draftStage")}: {draft.stage}</p>
                    <p>{t("courses.draftStatus")}: {draft.status}</p>
                  </div>
                )}
              </div>
              {error && (
                <div className="rounded-md bg-red-50 p-3 text-sm text-red-600">{error}</div>
              )}
              <div className="flex gap-2 justify-between">
                <Button variant="outline" onClick={() => setStep(4)}>
                  {t("courses.back")}
                </Button>
                <Button
                  onClick={() => handleApprove("publish")}
                  disabled={loading || !draft?.id || Boolean(alignmentReport && !alignmentReport.passed)}
                >
                  {loading ? t("common.publishing") : t("courses.publishCourse")}
                </Button>
              </div>
            </CardContent>
          </Card>
        )}

        {/* Steps 1-4: Approve checkpoint */}
        {step >= 1 && step <= 4 && draft && (
          <div className="mt-6">
            <Button
              variant="outline"
              onClick={() => handleApprove(STEPS[step].title.toLowerCase())}
              disabled={loading}
            >
              {loading ? t("common.approving") : t("courses.approveCheckpoint", { checkpoint: currentStep.title })}
            </Button>
          </div>
        )}
      </div>
    </AppShell>
  )
}

