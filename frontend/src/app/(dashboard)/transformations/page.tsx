'use client'

import { useCallback, useMemo, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { useTranslation } from '@/lib/hooks/use-translation'
import { transformationsApi } from '@/lib/api/transformations'
import { sourcesApi } from '@/lib/api/sources'
import { useQuery } from '@tanstack/react-query'
import {
  Transformation,
  ArtifactTier,
  ARTIFACT_TIER_OPTIONS,
  TransformationRunResponse,
} from '@/lib/types/transformations'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Accordion,
  AccordionItem,
  AccordionTrigger,
  AccordionContent,
} from '@/components/ui/accordion'
import { Badge } from '@/components/ui/badge'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Input } from '@/components/ui/input'
import {
  Play,
  Loader2,
  Shuffle,
  Layout,
  Trash2,
  ChevronUp,
  ChevronDown,
  Clock,
  RefreshCw,
  Plus,
} from 'lucide-react'
import { MarkdownRenderer } from '@/components/ui/markdown-renderer'
import {
  useExecuteTransformation,
  useExecuteChain,
  useTransformationRuns,
} from '@/lib/hooks/use-transformations'
import { cn } from '@/lib/utils'

/* ─────────────────────────────────────────────────────────────────
   Types
   ───────────────────────────────────────────────────────────────── */

type Mode = 'single' | 'chain'

interface SourceOption {
  id: string
  title: string
  charCount: number
}

interface ChainStepForm {
  transformationId: string
  artifactTier: ArtifactTier
  modelId: string | null
  promptOverride: string
}

/* ─────────────────────────────────────────────────────────────────
   Page
   ───────────────────────────────────────────────────────────────── */

export default function TransformationsPage() {
  const { t } = useTranslation()
  const [mode, setMode] = useState<Mode>('single')
  const [selectedTransformationId, setSelectedTransformationId] = useState<string>('')
  const [modelId, setModelId] = useState<string>('')
  const [inputText, setInputText] = useState('')
  const [artifactTier, setArtifactTier] = useState<ArtifactTier>('auto')
  const [inputSource, setInputSource] = useState<'adhoc' | 'source'>('adhoc')
  const [selectedSourceId, setSelectedSourceId] = useState<string | null>(null)
  const [runHistoryOpen, setRunHistoryOpen] = useState(false)

  // Chain state
  const [chainSteps, setChainSteps] = useState<ChainStepForm[]>([
    { transformationId: '', artifactTier: 'auto', modelId: null, promptOverride: '' },
  ])

  // Data
  const { data: transformations = [], isLoading: isLoadingTransformations } =
    useQuery({
      queryKey: ['transformations'],
      queryFn: () => transformationsApi.list(),
    })

  const { data: sources = [], isLoading: isLoadingSources } = useQuery({
    queryKey: ['sources'],
    queryFn: () => sourcesApi.list(),
  })

  // Hooks
  const executeTransformation = useExecuteTransformation()
  const executeChain = useExecuteChain()
  const { data: runs = [], isLoading: isLoadingRuns, refetch: refetchRuns } =
    useTransformationRuns(50)

  const selectedTransformation = useMemo(
    () => transformations.find((t) => t.id === selectedTransformationId),
    [transformations, selectedTransformationId],
  )

  const sourceOptions = useMemo<SourceOption[]>(() => {
    return sources.map((s) => ({
      id: s.id,
      title: s.title || t('sources.untitledSource'),
      charCount: 0,
    }))
  }, [sources, t])

  /* ──────── Handlers ──────── */

  const handleExecute = useCallback(async () => {
    if (!selectedTransformationId || !inputText.trim()) return

    const result = await executeTransformation.mutateAsync({
      transformation_id: selectedTransformationId,
      input_text: inputText,
      model_id: modelId || null,
      artifact_tier: artifactTier,
      source_id: selectedSourceId || null,
    })

    setLastRunOutput({
      output: result.output,
      reasoning: result.reasoning ?? undefined,
      provider_used: result.provider_used ?? null,
      artifact_tier_used: result.artifact_tier_used ?? null,
      latency_ms: result.latency_ms ?? null,
      input_chars: result.input_chars ?? null,
      output_chars: result.output_chars ?? null,
    })

    refetchRuns()
  }, [
    selectedTransformationId,
    inputText,
    modelId,
    artifactTier,
    selectedSourceId,
    executeTransformation,
    refetchRuns,
  ])

  const handleExecuteChain = useCallback(async () => {
    if (chainSteps.some((s) => !s.transformationId)) return

    const chain = chainSteps.map((step) => ({
      transformation_id: step.transformationId,
      artifact_tier: step.artifactTier,
      model_id: step.modelId || undefined,
      prompt_override: step.promptOverride || undefined,
    }))

    const result = await executeChain.mutateAsync({
      chain,
      source_id: selectedSourceId || undefined,
      model_tier: 'cloud_free',
    })

    setLastRunOutput({
      output: result.final_output,
      step_outputs: result.step_outputs,
      provider_used: result.step_outputs[0]?.provider_used ?? null,
      artifact_tier_used: result.step_outputs[0]?.artifact_tier_used ?? null,
      latency_ms: result.total_latency_ms ?? null,
    })

    refetchRuns()
  }, [chainSteps, selectedSourceId, executeChain, refetchRuns])

  const handleLoadRun = useCallback((run: TransformationRunResponse) => {
    setSelectedTransformationId(run.template_id || '')
    setInputText('')
    setRunHistoryOpen(false)
  }, [])

  const handleAddStep = () => {
    setChainSteps([
      ...chainSteps,
      { transformationId: '', artifactTier: 'auto', modelId: null, promptOverride: '' },
    ])
  }

  const handleRemoveStep = (index: number) => {
    setChainSteps(chainSteps.filter((_, i) => i !== index))
  }

  const handleMoveStep = (index: number, direction: 'up' | 'down') => {
    const newSteps = [...chainSteps]
    const target = direction === 'up' ? index - 1 : index + 1
    if (target < 0 || target >= newSteps.length) return
    ;[newSteps[index], newSteps[target]] = [newSteps[target], newSteps[index]]
    setChainSteps(newSteps)
  }

  /* ───── Last run result (for telemetry/output display) ───── */
  const [lastRunOutput, setLastRunOutput] = useState<{
  output: string
  reasoning?: string
  provider_used?: string | null
  artifact_tier_used?: string | null
  latency_ms?: number | null
  input_chars?: number | null
  output_chars?: number | null
  step_outputs?: any[]
} | null>(null)

  /* ──────── Render ──────── */

  const canExecute =
    !!selectedTransformationId &&
    !!inputText.trim() &&
    !executeTransformation.isPending &&
    !executeChain.isPending

  const canExecuteChain =
    chainSteps.length > 0 &&
    chainSteps.every((s) => !!s.transformationId) &&
    !executeTransformation.isPending &&
    !executeChain.isPending

  return (
    <AppShell>
      <div className="flex-1 flex h-full">
        <div className="px-6 py-6 space-y-6 h-full overflow-y-auto">
          <header className="space-y-1">
            <h1 className="font-display text-2xl font-bold tracking-tight">
              {t('transformations.testingGround')}
            </h1>
            <p className="text-muted-foreground">
              {t('transformations.desc')}
            </p>
          </header>

          {/* Empty state when no transformations */}
          {transformations.length === 0 && (
            <Card>
              <CardContent className="text-center py-10">
                <p className="text-muted-foreground">
                  {t('transformations.noTransformations')}
                </p>
                <Button
                  className="mt-4"
                >
                  {t('transformations.createNew')}
                </Button>
              </CardContent>
            </Card>
          )}

          {transformations.length > 0 && (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 h-full">
              {/* ────── Left Pane: Input & Chain Controls ────── */}
              <div className="lg:col-span-5 space-y-6">
                <ModeToggle
                  mode={mode}
                  setMode={setMode}
                  t={t}
                />

                <TransformationSelector
                  transformations={transformations}
                  selectedId={selectedTransformationId}
                  onChange={setSelectedTransformationId}
                  t={t}
                />

                <ModelSelectorField
                  modelId={modelId}
                  onChange={setModelId}
                  transformations={transformations}
                  selectedTransformation={selectedTransformation}
                  t={t}
                />

                <InputSourceSelector
                  inputSource={inputSource}
                  setInputSource={setInputSource}
                  sourceOptions={sourceOptions}
                  selectedSourceId={selectedSourceId}
                  setSelectedSourceId={setSelectedSourceId}
                  isLoading={isLoadingSources}
                  t={t}
                />

                <ArtifactTierSelector
                  artifactTier={artifactTier}
                  setArtifactTier={setArtifactTier}
                  t={t}
                />

                {mode === 'chain' && (
                  <ChainBuilder
                    steps={chainSteps}
                    transformations={transformations}
                    onAddStep={handleAddStep}
                    onRemoveStep={handleRemoveStep}
                    onMoveStep={handleMoveStep}
                    onChangeStep={(_index: number, field: keyof ChainStepForm, value: string | null) => {
                      setChainSteps((prev) =>
                        prev.map((step, i) =>
                          i === _index ? { ...step, [field]: value } : step,
                        ),
                      )
                    }}
                    t={t}
                  />
                )}

                <InputTextarea
                  inputText={inputText}
                  setInputText={setInputText}
                  inputSource={inputSource}
                  selectedSource={sourceOptions.find((s) => s.id === selectedSourceId)}
                  t={t}
                />

                <ExecuteButton
                  mode={mode}
                  onExecute={mode === 'single' ? handleExecute : handleExecuteChain}
                  isPending={executeTransformation.isPending || executeChain.isPending}
                  canExecute={
                    mode === 'single' ? canExecute : canExecuteChain
                  }
                  t={t}
                />
              </div>

              {/* ────── Right Pane: Telemetry, Reasoning, Output ────── */}
              <div className="lg:col-span-7 space-y-6">
                {lastRunOutput && (
                  <TelemetryBar
                    provider={lastRunOutput.provider_used ?? '—'}
                    tier={lastRunOutput.artifact_tier_used ?? '—'}
                    latency={lastRunOutput.latency_ms ?? null}
                    inputChars={lastRunOutput.input_chars ?? null}
                    outputChars={lastRunOutput.output_chars ?? null}
                    t={t}
                  />
                )}

                {lastRunOutput && lastRunOutput.output && (
                  <ReasoningBlock
                    reasoning={lastRunOutput.reasoning}
                    t={t}
                  />
                )}

                {lastRunOutput && (
                  <OutputPanel
                    output={lastRunOutput.output}
                    t={t}
                  />
                )}

                {mode === 'chain' && lastRunOutput?.step_outputs && (
                  <ChainInspector
                    stepOutputs={lastRunOutput.step_outputs}
                    t={t}
                  />
                )}
              </div>
            </div>
          )}

          {/* Run History Drawer */}
          <RunHistoryDrawer
            open={runHistoryOpen}
            onOpenChange={setRunHistoryOpen}
            runs={runs}
            isLoading={isLoadingRuns}
            onLoadRun={handleLoadRun}
            refetchRuns={refetchRuns}
            t={t}
          />
        </div>
      </div>
    </AppShell>
  )
}

/* ─────────────────────────────────────────────────────────────────
   Sub-components
   ───────────────────────────────────────────────────────────────── */

function ModeToggle({
  mode,
  setMode,
  t,
}: {
  mode: Mode
  setMode: (m: Mode) => void
  t: (key: string) => string
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t('transformations.testingGround')}</CardTitle>
      </CardHeader>
      <CardContent className="pt-0">
        <div className="grid grid-cols-2 gap-2">
          <Button
            variant={mode === 'single' ? 'default' : 'outline'}
            onClick={() => setMode('single')}
            className="w-full justify-start gap-2 text-sm"
          >
            <Shuffle className="h-4 w-4" />
            {t('transformations.singleMode')}
          </Button>
          <Button
            variant={mode === 'chain' ? 'default' : 'outline'}
            onClick={() => setMode('chain')}
            className="w-full justify-start gap-2 text-sm"
          >
            <Layout className="h-4 w-4" />
            {t('transformations.chainMode')}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

function TransformationSelector({
  transformations,
  selectedId,
  onChange,
  t,
}: {
  transformations: Transformation[]
  selectedId: string
  onChange: (id: string) => void
  t: (key: string) => string
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t('navigation.transformation')}</CardTitle>
      </CardHeader>
      <CardContent>
        <Select value={selectedId} onValueChange={onChange}>
          <SelectTrigger className="w-full">
            <SelectValue placeholder={t('transformations.selectToStart')} />
          </SelectTrigger>
          <SelectContent>
            {transformations.map((t) => (
              <SelectItem key={t.id} value={t.id}>
                {t.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </CardContent>
    </Card>
  )
}

function ModelSelectorField({
  modelId,
  onChange,
  transformations,
  selectedTransformation,
  t,
}: {
  modelId: string
  onChange: (id: string) => void
  transformations: Transformation[]
  selectedTransformation: Transformation | undefined
  t: (key: string) => string
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t('transformations.model')}</CardTitle>
      </CardHeader>
      <CardContent>
        <Select value={modelId || ''} onValueChange={onChange}>
          <SelectTrigger className="w-full">
            <SelectValue placeholder={t('transformations.selectModel')} />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="">{t('transformations.systemDefault')}</SelectItem>
            {selectedTransformation?.model_id && (
              <SelectItem value={selectedTransformation.model_id}>
                {t('transformations.sessionUseReplacement').replace('{{name}}', selectedTransformation.model_id)}
              </SelectItem>
            )}
          </SelectContent>
        </Select>
      </CardContent>
    </Card>
  )
}

function InputSourceSelector({
  inputSource,
  setInputSource,
  sourceOptions,
  selectedSourceId,
  setSelectedSourceId,
  isLoading,
  t,
}: {
  inputSource: 'adhoc' | 'source'
  setInputSource: (s: 'adhoc' | 'source') => void
  sourceOptions: { id: string; title: string; charCount: number }[]
  selectedSourceId: string | null
  setSelectedSourceId: (id: string | null) => void
  isLoading: boolean
  t: (key: string) => string
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t('transformations.inputSource')}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex items-center gap-3">
          <button
            role="radio"
            aria-checked={inputSource === 'adhoc'}
            onClick={() => {
              setInputSource('adhoc')
              setSelectedSourceId(null)
            }}
            className={cn(
              'flex-1 rounded-lg border px-3 py-2 text-sm transition-colors',
              inputSource === 'adhoc'
                ? 'bg-primary text-primary-foreground border-primary'
                : 'border-input hover:bg-accent',
            )}
          >
            {t('transformations.adhocText')}
          </button>
          <button
            role="radio"
            aria-checked={inputSource === 'source'}
            onClick={() => setInputSource('source')}
            className={cn(
              'flex-1 rounded-lg border px-3 py-2 text-sm transition-colors',
              inputSource === 'source'
                ? 'bg-primary text-primary-foreground border-primary'
                : 'border-input hover:bg-accent',
            )}
          >
            {t('transformations.notebookSource')}
          </button>
        </div>

        {inputSource === 'source' && (
          <Select
            value={selectedSourceId || ''}
            onValueChange={(v) => setSelectedSourceId(v || null)}
            disabled={isLoading}
          >
            <SelectTrigger className="w-full">
              <SelectValue placeholder={t('transformations.selectSource')} />
            </SelectTrigger>
            <SelectContent>
              {sourceOptions.map((s) => (
                <SelectItem key={s.id} value={s.id}>
                  {s.title}
                  <span className="ml-auto text-xs text-muted-foreground">
                    {s.charCount} {t('transformations.charCount')}
                  </span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      </CardContent>
    </Card>
  )
}

function ArtifactTierSelector({
  artifactTier,
  setArtifactTier,
  t,
}: {
  artifactTier: ArtifactTier
  setArtifactTier: (tier: ArtifactTier) => void
  t: (key: string) => string
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t('transformations.artifactTier')}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-2">
        {ARTIFACT_TIER_OPTIONS.map((option) => (
          <Button
            key={option.value}
            variant={artifactTier === option.value ? 'default' : 'outline'}
            onClick={() => setArtifactTier(option.value)}
            className="w-full justify-between text-sm"
          >
            <span>
              {option.value === 'auto'
                ? t('transformations.tierAuto')
                : option.value === 'raw'
                  ? t('transformations.tierRaw')
                  : option.value === 'dense_facts'
                    ? t('transformations.tierDenseFacts')
                    : t('transformations.tierSummary')}
            </span>
            {artifactTier === option.value && (
              <span className="text-xs font-bold">✓</span>
            )}
          </Button>
        ))}
      </CardContent>
    </Card>
  )
}

function ChainBuilder({
  steps,
  transformations,
  onAddStep,
  onRemoveStep,
  onMoveStep,
  onChangeStep,
  t,
}: {
  steps: { transformationId: string; artifactTier: ArtifactTier; modelId: string | null; promptOverride: string }[]
  transformations: Transformation[]
  onAddStep: () => void
  onRemoveStep: (index: number) => void
  onMoveStep: (index: number, direction: 'up' | 'down') => void
  onChangeStep: (index: number, field: keyof typeof steps[0], value: string | null) => void
  t: (key: string) => string
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm flex items-center justify-between">
          {t('transformations.chainSteps')}
          <Button variant="outline" size="sm" onClick={onAddStep}>
            <Plus className="h-3 w-3" />
            {t('transformations.addStep')}
          </Button>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 pt-0">
        {steps.map((step, index) => {
          const transformation = transformations.find((t) => t.id === step.transformationId)
          return (
            <Card key={index} className="border p-3 bg-muted/50">
              <div className="flex items-center justify-between mb-2">
                <span className="text-xs font-medium text-muted-foreground">
                  {t('transformations.step')} {index + 1}
                </span>
                <div className="flex items-center gap-1">
                  {index > 0 && (
                    <Button
                      variant="ghost"
                      size="icon"
                      onClick={() => onMoveStep(index, 'up')}
                      className="h-6 w-6 p-0"
                    >
                      <ChevronUp className="h-3 w-3" />
                    </Button>
                  )}
                  {index < steps.length - 1 && (
                    <Button
                      variant="ghost"
                      size="icon"
                      onClick={() => onMoveStep(index, 'down')}
                      className="h-6 w-6 p-0"
                    >
                      <ChevronDown className="h-3 w-3" />
                    </Button>
                  )}
                  <Button
                    variant="destructive"
                    size="icon"
                    onClick={() => onRemoveStep(index)}
                    aria-label={t('transformations.removeStep')}
                    className="h-6 w-6 p-0"
                  >
                    <Trash2 className="h-3 w-3" />
                  </Button>
                </div>
              </div>
              <div className="space-y-2">
                <Select
                  value={step.transformationId}
                  onValueChange={(v) =>
                    onChangeStep(index, 'transformationId', v || null)
                  }
                >
                  <SelectTrigger className="w-full">
                    <SelectValue placeholder={t('transformations.selectToStart')} />
                  </SelectTrigger>
                  <SelectContent>
                    {transformations.map((t) => (
                      <SelectItem key={t.id} value={t.id}>
                        {t.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>

                <div className="grid grid-cols-2 gap-2">
                  <Select
                    value={step.artifactTier}
                    onValueChange={(v) =>
                      onChangeStep(index, 'artifactTier', v as ArtifactTier | null)
                    }
                  >
                    <SelectTrigger className="w-full">
                      <SelectValue placeholder={t('transformations.artifactTier')} />
                    </SelectTrigger>
                    <SelectContent>
                      {ARTIFACT_TIER_OPTIONS.map((o) => (
                        <SelectItem key={o.value} value={o.value}>
                          {o.value === 'auto'
                            ? t('transformations.tierAuto')
                            : o.value === 'raw'
                              ? t('transformations.tierRaw')
                              : o.value === 'dense_facts'
                                ? t('transformations.tierDenseFacts')
                                : t('transformations.tierSummary')}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Input
                    value={step.promptOverride}
                    onChange={(e) =>
                      onChangeStep(index, 'promptOverride', e.target.value || null)
                    }
                    placeholder="Prompt override (optional)"
                    className="text-xs"
                  />
                </div>
                {transformation && (
                  <p className="text-xs text-muted-foreground">
                    {transformation.prompt.slice(0, 80)}{transformation.prompt.length > 80 ? '…' : ''}
                  </p>
                )}
              </div>
            </Card>
          )
        })}
      </CardContent>
    </Card>
  )
}

function InputTextarea({
  inputText,
  setInputText,
  inputSource,
  selectedSource,
  t,
}: {
  inputText: string
  setInputText: (text: string) => void
  inputSource: 'adhoc' | 'source'
  selectedSource: { id: string; title: string; charCount: number } | undefined
  t: (key: string) => string
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm flex items-center justify-between">
          {inputSource === 'source' && selectedSource
            ? selectedSource.title
            : t('transformations.inputLabel')}
        </CardTitle>
      </CardHeader>
      <CardContent>
        {inputSource === 'adhoc' ? (
          <Textarea
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            placeholder={t('transformations.inputPlaceholder')}
            rows={10}
            className="font-mono text-sm"
          />
        ) : (
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">
              {selectedSource?.charCount ?? 0} {t('transformations.charCount')} available
            </p>
            <Textarea
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              placeholder={t('transformations.inputPlaceholder')}
              rows={10}
              className="font-mono text-sm"
              readOnly
            />
            <p className="text-xs text-muted-foreground">
              Edit the source content in the source editor, or switch to ad-hoc mode to paste custom text.
            </p>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

function ExecuteButton({
  mode,
  onExecute,
  isPending,
  canExecute,
  t,
}: {
  mode: Mode
  onExecute: () => Promise<void>
  isPending: boolean
  canExecute: boolean
  t: (key: string) => string
}) {
  return (
    <div className="flex justify-center">
      <Button
        onClick={onExecute}
        disabled={!canExecute || isPending}
        size="lg"
        className="w-full"
      >
        {isPending ? (
          <>
            <Loader2 className="h-4 w-4 mr-2 animate-spin" />
            {t('transformations.executing')}
          </>
        ) : mode === 'chain' ? (
          <>
            <Shuffle className="h-4 w-4 mr-2" />
            {t('transformations.runTest')}
          </>
        ) : (
          <>
            <Play className="h-4 w-4 mr-2" />
            {t('transformations.runTest')}
          </>
        )}
      </Button>
    </div>
  )
}

function TelemetryBar({
  provider,
  tier,
  latency,
  inputChars,
  outputChars,
  t,
}: {
  provider: string
  tier: string
  latency: number | null
  inputChars: number | null
  outputChars: number | null
  t: (key: string) => string
}) {
  const compressionRatio = useMemo(() => {
    if (!inputChars || !outputChars || inputChars === 0) return null
    return ((outputChars / inputChars) * 100).toFixed(0)
  }, [inputChars, outputChars])

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t('transformations.telemetry')}</CardTitle>
      </CardHeader>
      <CardContent className="grid grid-cols-2 md:grid-cols-4 gap-3 pt-0">
        <div className="space-y-1">
          <span className="text-xs text-muted-foreground">{t('transformations.provider')}</span>
          <span className="text-sm font-mono font-medium">{provider}</span>
        </div>
        <div className="space-y-1">
          <span className="text-xs text-muted-foreground">{t('transformations.tierUsed')}</span>
          <span className="text-sm font-mono font-medium">{tier}</span>
        </div>
        <div className="space-y-1">
          <span className="text-xs text-muted-foreground">{t('transformations.latencyMs')}</span>
          <span className="text-sm font-mono font-medium">
            {latency !== null && latency !== undefined ? `${latency}ms` : '—'}
          </span>
        </div>
        <div className="space-y-1">
          <span className="text-xs text-muted-foreground">{t('transformations.compressionRatio')}</span>
          <span className="text-sm font-mono font-medium">
            {compressionRatio ? `${compressionRatio}%` : '—'}
          </span>
        </div>
      </CardContent>
    </Card>
  )
}

function ReasoningBlock({
  reasoning,
  t,
}: {
  reasoning?: string
  t: (key: string) => string
}) {
  if (!reasoning) return null

  return (
    <Collapsible>
      <CollapsibleTrigger className="w-full">
        <CardHeader className="cursor-pointer flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Clock className="h-4 w-4" />
            <span className="text-sm font-medium">{t('transformations.reasoning')}</span>
          </div>
        </CardHeader>
      </CollapsibleTrigger>
      <CollapsibleContent>
        <CardContent className="space-y-2 pt-4">
          <div className="bg-muted rounded-md p-3 text-xs font-mono text-muted-foreground max-h-[300px] overflow-y-auto">
            {reasoning}
          </div>
        </CardContent>
      </CollapsibleContent>
    </Collapsible>
  )
}

function OutputPanel({
  output,
  t,
}: {
  output: string
  t: (key: string) => string
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t('transformations.outputLabel')}</CardTitle>
      </CardHeader>
      <CardContent>
        <ScrollArea className="h-[500px]">
          <div className="prose prose-sm max-w-none dark:prose-invert">
            <MarkdownRenderer>{output}</MarkdownRenderer>
          </div>
        </ScrollArea>
      </CardContent>
    </Card>
  )
}

function ChainInspector({
  stepOutputs,
  t,
}: {
  stepOutputs: any[]
  t: (key: string) => string
}) {
  if (!stepOutputs || stepOutputs.length === 0) return null

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t('transformations.chainSteps')}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 pt-0">
        <Accordion type="single" collapsible>
          {stepOutputs.map((step, index) => (
            <AccordionItem key={index} value={`step-${index}`}>
              <AccordionTrigger className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <span className="text-xs font-medium text-muted-foreground">
                    {t('transformations.step')} {index + 1}
                  </span>
                  <Badge variant="secondary">
                    {step.provider_used ?? '—'} • {step.artifact_tier_used ?? '—'}
                  </Badge>
                </div>
                <span className="text-xs text-muted-foreground">
                  {step.latency_ms !== null && step.latency_ms !== undefined
                    ? `${step.latency_ms}ms`
                    : '—'}
                </span>
              </AccordionTrigger>
              <AccordionContent className="pt-4">
                <div className="space-y-3">
                  <div className="bg-muted rounded-md p-3 text-xs font-mono text-muted-foreground max-h-[200px] overflow-y-auto">
                    {step.output || '(no output)'}
                  </div>
                </div>
              </AccordionContent>
            </AccordionItem>
          ))}
        </Accordion>
      </CardContent>
    </Card>
  )
}

function RunHistoryDrawer({
  open,
  onOpenChange,
  runs,
  isLoading,
  onLoadRun,
  refetchRuns,
  t,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  runs: TransformationRunResponse[]
  isLoading: boolean
  onLoadRun: (run: TransformationRunResponse) => void
  refetchRuns: () => void
  t: (key: string) => string
}) {
  if (!open) return null

  return (
    <>
      <div
        className="fixed inset-0 z-40 bg-black/40"
        onClick={() => onOpenChange(false)}
      />
      <Card className="fixed bottom-6 right-6 z-50 w-[420px] h-[500px] flex flex-col shadow-2xl">
        <CardHeader className="flex items-center justify-between pb-3">
          <CardTitle className="text-sm">{t('transformations.runHistory')}</CardTitle>
          <Button
            variant="ghost"
            size="icon"
            onClick={refetchRuns}
            className="h-7 w-7 p-0"
          >
            <RefreshCw className="h-4 w-4" />
          </Button>
        </CardHeader>
        <CardContent className="flex-1 overflow-y-auto space-y-2">
          {isLoading ? (
            <div className="flex items-center justify-center py-10">
              <Loader2 className="h-5 w-5 animate-spin" />
            </div>
          ) : runs.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-10 text-center">
              <p className="text-muted-foreground text-sm">{t('transformations.noRuns')}</p>
            </div>
          ) : (
            <div className="space-y-2">
              {runs.map((run) => (
                <Button
                  key={run.id}
                  variant="ghost"
                  onClick={() => onLoadRun(run)}
                  title={t('transformations.loadRun')}
                  className="w-full justify-between text-left text-sm border-b border-border/50 pb-2"
                >
                  <div className="flex items-center gap-2">
                    <span className="font-medium truncate">
                      {run.template_id || 'Unknown transformation'}
                    </span>
                    <Badge variant="secondary">
                      {run.artifact_tier_used ?? 'auto'}
                    </Badge>
                  </div>
                  <span className="text-xs text-muted-foreground">
                    {new Date(run.created_at || '').toLocaleString()}
                  </span>
                </Button>
              ))}
            </div>
          )}
        </CardContent>
        <CardFooter className="px-4 py-2">
          <Button
            variant="outline"
            onClick={() => onOpenChange(false)}
            className="w-full"
          >
            {t('common.close')}
          </Button>
        </CardFooter>
      </Card>
    </>
  )
}
