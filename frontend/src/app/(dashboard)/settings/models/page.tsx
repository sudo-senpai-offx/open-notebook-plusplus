'use client'

import { useMemo } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { QUERY_KEYS } from '@/lib/api/query-client'
import { settingsApi, processingFlags } from '@/lib/api/settings'
import { AppShell } from '@/components/layout/AppShell'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Alert, AlertTitle, AlertDescription } from '@/components/ui/alert'
import { Key, ShieldAlert, AlertCircle, Save, Settings, ChevronUp, ChevronDown, RefreshCw } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import { useModels, useModelDefaults } from '@/lib/hooks/use-models'
import {
  useCredentials,
  useCredentialStatus,
  useEnvStatus,
} from '@/lib/hooks/use-credentials'
import { useProviders } from '@/lib/hooks/use-providers'
import { Credential } from '@/lib/api/credentials'
import { ProviderInfo } from '@/lib/api/providers'
import {
  DefaultModelSelectors,
  MigrationBanner,
  ProviderSection,
} from '@/components/settings'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Badge } from '@/components/ui/badge'
import { useState, useCallback } from 'react'
import { useToast } from '@/lib/hooks/use-toast'
import { useUpdateSettings } from '@/lib/hooks/use-settings'

export default function ApiKeysPage() {
  const { t } = useTranslation()

  // Data
  const { data: credentials, isLoading: credentialsLoading } = useCredentials()
  const { data: models, isLoading: modelsLoading } = useModels()
  const { data: settings, isLoading: settingsLoading } = useQuery({
    queryKey: QUERY_KEYS.settings,
    queryFn: () => settingsApi.get(),
  })

  const { data: defaults, isLoading: defaultsLoading } = useModelDefaults()
  const { data: credentialStatus } = useCredentialStatus()
  const { data: envStatus } = useEnvStatus()
  const {
    data: providers,
    isLoading: providersLoading,
    isError: providersError,
  } = useProviders()

  const encryptionReady = credentialStatus?.encryption_configured ?? true

  // Group credentials by provider
  const credentialsByProvider = useMemo(() => {
    const grouped: Record<string, Credential[]> = {}
    for (const provider of providers ?? []) {
      grouped[provider.name] = []
    }
    if (credentials) {
      for (const cred of credentials) {
        if (!grouped[cred.provider]) grouped[cred.provider] = []
        grouped[cred.provider].push(cred)
      }
    }
    return grouped
  }, [credentials, providers])

  // Providers needing migration
  const providersToMigrate = useMemo(() => {
    if (!envStatus || !credentialStatus) return []
    const result: string[] = []
    for (const provider in envStatus) {
      if (envStatus[provider] && credentialStatus.source[provider] === 'environment') {
        result.push(provider)
      }
    }
    return result
  }, [envStatus, credentialStatus])

  // Sort: configured providers first (the backend registry owns the base order)
  const sortedProviders = useMemo(() => {
    return [...(providers ?? [])].sort((a, b) => {
      const aHas = (credentialsByProvider[a.name]?.length || 0) > 0 ? 1 : 0
      const bHas = (credentialsByProvider[b.name]?.length || 0) > 0 ? 1 : 0
      return bHas - aHas
    })
  }, [providers, credentialsByProvider])

  const { toast } = useToast()
  const updateSettings = useUpdateSettings()

  const isLoading = credentialsLoading || modelsLoading || defaultsLoading || providersLoading

  // Provider URL configuration state
  const [providerConfig, setProviderConfig] = useState<{
    ollama_url: string
    ollama_default_model: string
    google_ai_mode_url: string
    duck_ai_url: string
    duck_ai_default_model: string
    deepseek_pc_url: string
    gemini_api_key: string
  }>({
    ollama_url: '',
    ollama_default_model: '',
    google_ai_mode_url: '',
    duck_ai_url: '',
    duck_ai_default_model: '',
    deepseek_pc_url: '',
    gemini_api_key: '',
  })
  const [savingConfig, setSavingConfig] = useState(false)

  // Load provider config from processing flags
  const { data: flags } = useQuery({
    queryKey: ['processing-flags'],
    queryFn: () => processingFlags.get(),
    enabled: !isLoading,
  })

  useMemo(() => {
    if (flags) {
      setProviderConfig({
        ollama_url: flags.ollama_url ?? '',
        ollama_default_model: flags.ollama_default_model ?? '',
        google_ai_mode_url: flags.google_ai_mode_url ?? '',
        duck_ai_url: flags.duck_ai_url ?? '',
        duck_ai_default_model: flags.duck_ai_default_model ?? '',
        deepseek_pc_url: flags.deepseek_pc_url ?? '',
        gemini_api_key: flags.gemini_api_key ?? '',
      })
    }
  }, [flags])

  // ── Tier 1 Order state (reorderable) ──
  const DEFAULT_TIER_1_ORDER = ['deepseek-web', 'google-ai-mode', 'duck-ai', 'ollama']
  const [tier1Order, setTier1Order] = useState<string[]>(DEFAULT_TIER_1_ORDER)

  // Tier classification for provider routing badges
  const TIER_1_PROVIDERS = new Set(['ai-horde', 'pollinations', 'ovhcloud', 'kilo', 'blockrun', 'meganova'])
  const TIER_2_PROVIDERS = new Set(['google-ai-mode', 'deepseek-web', 'duck-ai'])
  const TIER_4_PROVIDERS = new Set(['ollama'])

  function providerTier(providerId: string): 'tier1' | 'tier2' | 'tier3' | 'tier4' {
    if (TIER_4_PROVIDERS.has(providerId)) return 'tier4'
    if (TIER_1_PROVIDERS.has(providerId)) return 'tier1'
    if (TIER_2_PROVIDERS.has(providerId)) return 'tier2'
    return 'tier3'
  }

  // Compute the effective provider chain used for all AI tasks
  const effectiveChain = useMemo(() => {
    const s = settings
    const tier2Enabled = s?.tier_2_enabled ?? true
    const tier3Enabled = s?.tier_3_enabled ?? true
    const preferApiKey = s?.prefer_api_key_providers ?? false

    let chain = [...tier1Order].filter((p) => {
      const tier = providerTier(p)
      if (tier === 'tier2' && !tier2Enabled) return false
      if (tier === 'tier3' && !tier3Enabled) return false
      return true
    })

    if (preferApiKey) {
      const tier3 = chain.filter((p) => providerTier(p) === 'tier3')
      const tier2 = chain.filter((p) => providerTier(p) === 'tier2')
      const tier1 = chain.filter((p) => providerTier(p) === 'tier1')
      const tier4 = chain.filter((p) => providerTier(p) === 'tier4')
      chain = [...tier1, ...tier3, ...tier2, ...tier4]
    }

    return chain
  }, [tier1Order, settings])

  // Task definitions for Q8 task routing visibility
  const TASKS = [
    {
      id: 'chat',
      label: t('taskRouting.chat'),
      desc: t('taskRouting.chatDesc'),
    },
    {
      id: 'flashcards',
      label: t('taskRouting.flashcards'),
      desc: t('taskRouting.flashcardsDesc'),
    },
    {
      id: 'transformations',
      label: t('taskRouting.transformations'),
      desc: t('taskRouting.transformationsDesc'),
    },
    {
      id: 'insights',
      label: t('taskRouting.insights'),
      desc: t('taskRouting.insightsDesc'),
    },
  ]

  const saveTier1Order = async () => {
    try {
      await updateSettings.mutateAsync({ tier_1_order: tier1Order })
    } catch {
      // error toast handled by useUpdateSettings
    }
  }

  const moveProvider = (index: number, dir: number) => {
    const next = [...tier1Order]
    const target = index + dir
    if (target < 0 || target >= next.length) return
    ;[next[index], next[target]] = [next[target], next[index]]
    setTier1Order(next)
  }

  const resetTier1Order = () => {
    setTier1Order([...DEFAULT_TIER_1_ORDER])
  }

  const saveProviderConfig = async () => {
    setSavingConfig(true)
    try {
      const result = await processingFlags.update({
        ollama_url: providerConfig.ollama_url || null,
        ollama_default_model: providerConfig.ollama_default_model || null,
        google_ai_mode_url: providerConfig.google_ai_mode_url || null,
        duck_ai_url: providerConfig.duck_ai_url || null,
        duck_ai_default_model: providerConfig.duck_ai_default_model || null,
        deepseek_pc_url: providerConfig.deepseek_pc_url || null,
        gemini_api_key: providerConfig.gemini_api_key || null,
      })
      toast({
        title: 'Provider configuration saved',
        description: 'Ollama, Google AI Mode, Duck.ai, and DeepSeek settings updated.',
      })
    } catch (e: any) {
      toast({
        variant: 'destructive',
        title: 'Save failed',
        description: e?.response?.data?.detail || e.message || 'Unknown error',
      })
    } finally {
      setSavingConfig(false)
    }
  }

  if (isLoading) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <LoadingSpinner size="lg" />
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          {/* Header */}
          <div>
            <h1 className="font-display text-2xl font-bold tracking-tight flex items-center gap-2">
              <Key className="h-5 w-5 text-muted-foreground" />
              {t('apiKeys.title')}
            </h1>
            <p className="text-muted-foreground mt-1">{t('apiKeys.description')}</p>
          </div>

          {/* Encryption warning */}
          {!encryptionReady && (
            <Alert className="border-destructive/30 bg-destructive-tint">
              <ShieldAlert className="h-4 w-4 text-destructive" />
              <AlertTitle className="text-destructive">{t('apiKeys.encryptionRequired')}</AlertTitle>
              <AlertDescription className="text-destructive">
                <code className="text-xs bg-destructive-tint px-1 py-0.5 rounded">
                  {t('apiKeys.encryptionRequiredDescription')}
                </code>
              </AlertDescription>
            </Alert>
          )}

          {/* Migration banner */}
          {encryptionReady && <MigrationBanner providersToMigrate={providersToMigrate} />}

          {/* Default Model Selectors */}
          {models && defaults && (
            <DefaultModelSelectors models={models} defaults={defaults} allow_local_processing={settings?.allow_local_processing ?? false} />
          )}

          {/* Provider Cards */}
          {providersError ? (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertTitle>{t('apiKeys.providersLoadFailed')}</AlertTitle>
              <AlertDescription>{t('apiKeys.providersLoadFailedDescription')}</AlertDescription>
            </Alert>
          ) : (
            <div className="grid gap-4">
              {sortedProviders.map((provider: ProviderInfo) => (
                <ProviderSection
                  key={provider.name}
                  provider={provider}
                  credentials={credentialsByProvider[provider.name] || []}
                  models={models || []}
                  defaults={defaults || null}
                  allCredentials={credentials || []}
                  encryptionReady={encryptionReady}
                />
              ))}
            </div>
          )}

          {/* Help link */}
          <div className="border-t pt-4">
            <a
              href="https://github.com/lfnovo/open-notebook/blob/main/docs/5-CONFIGURATION/ai-providers.md"
              target="_blank"
              rel="noopener noreferrer"
              className="text-sm text-primary hover:underline"
            >
              {t('apiKeys.learnMore')}
            </a>
          </div>

          {/* Provider Configuration URLs */}
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Settings className="h-4 w-4" />
                {t('models.providerConfigTitle')}
              </CardTitle>
              <CardDescription>{t('models.providerConfigDesc')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                <div className="space-y-2">
                  <Label htmlFor="ollama_url">{t('models.ollamaUrl')}</Label>
                  <Input
                    id="ollama_url"
                    value={providerConfig.ollama_url}
                    onChange={(e) => setProviderConfig(prev => ({ ...prev, ollama_url: e.target.value }))}
                    placeholder="http://localhost:11434"
                    disabled={savingConfig}
                  />
                  <p className="text-xs text-muted-foreground">{t('models.ollamaUrlHelp')}</p>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="ollama_default_model">{t('models.ollamaDefaultModel')}</Label>
                  <Input
                    id="ollama_default_model"
                    value={providerConfig.ollama_default_model}
                    onChange={(e) => setProviderConfig(prev => ({ ...prev, ollama_default_model: e.target.value }))}
                    placeholder="llama3.2:3b"
                    disabled={savingConfig}
                  />
                  <p className="text-xs text-muted-foreground">{t('models.ollamaModelHelp')}</p>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="google_ai_mode_url">{t('models.googleAiModeUrl')}</Label>
                  <Input
                    id="google_ai_mode_url"
                    value={providerConfig.google_ai_mode_url}
                    onChange={(e) => setProviderConfig(prev => ({ ...prev, google_ai_mode_url: e.target.value }))}
                    placeholder="http://127.0.0.1:18080/v1"
                    disabled={savingConfig}
                  />
                  <p className="text-xs text-muted-foreground">{t('models.googleAiModeUrlHelp')}</p>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="duck_ai_url">{t('models.duckAiUrl')}</Label>
                  <Input
                    id="duck_ai_url"
                    value={providerConfig.duck_ai_url}
                    onChange={(e) => setProviderConfig(prev => ({ ...prev, duck_ai_url: e.target.value }))}
                    placeholder="http://127.0.0.1:8765/v1"
                    disabled={savingConfig}
                  />
                  <p className="text-xs text-muted-foreground">{t('models.duckAiUrlHelp')}</p>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="duck_ai_default_model">{t('models.duckAiDefaultModel')}</Label>
                  <Input
                    id="duck_ai_default_model"
                    value={providerConfig.duck_ai_default_model}
                    onChange={(e) => setProviderConfig(prev => ({ ...prev, duck_ai_default_model: e.target.value }))}
                    placeholder="gpt-6-luna"
                    disabled={savingConfig}
                  />
                  <p className="text-xs text-muted-foreground">{t('models.duckAiModelHelp')}</p>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="deepseek_pc_url">{t('models.deepseekPcUrl')}</Label>
                  <Input
                    id="deepseek_pc_url"
                    value={providerConfig.deepseek_pc_url}
                    onChange={(e) => setProviderConfig(prev => ({ ...prev, deepseek_pc_url: e.target.value }))}
                    placeholder="http://localhost:5055"
                    disabled={savingConfig}
                  />
                  <p className="text-xs text-muted-foreground">{t('models.deepseekPcUrlHelp')}</p>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="gemini_api_key">{t('models.geminiApiKey')}</Label>
                  <Input
                    id="gemini_api_key"
                    type="password"
                    value={providerConfig.gemini_api_key}
                    onChange={(e) => setProviderConfig(prev => ({ ...prev, gemini_api_key: e.target.value }))}
                    placeholder="••••••••"
                    disabled={savingConfig}
                  />
                  <p className="text-xs text-muted-foreground">{t('models.geminiApiKeyHelp')}</p>
                </div>
              </div>
              <Button
                onClick={saveProviderConfig}
                disabled={savingConfig}
                className="w-auto"
              >
                {savingConfig ? <Save className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
                {savingConfig ? t('common.saving') : t('common.save')}
              </Button>
            </CardContent>
          </Card>

          {/* Task Routing — Q8 */}
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <RefreshCw className="h-4 w-4" />
                {t('taskRouting.title')}
              </CardTitle>
              <CardDescription>{t('taskRouting.desc')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="space-y-1">
                <span className="text-xs font-medium text-muted-foreground uppercase tracking-wider">
                  {t('taskRouting.providerChain')}
                </span>
                <div className="flex items-center gap-2 mt-1">
                  <Badge variant="outline" className="text-xs">🟢 {t('taskRouting.tier1')}</Badge>
                  <Badge variant="outline" className="text-xs">🟡 {t('taskRouting.tier2')}</Badge>
                  <Badge variant="outline" className="text-xs">🟠 {t('taskRouting.tier3')}</Badge>
                  <Badge variant="outline" className="text-xs">🔵 {t('taskRouting.tier4')}</Badge>
                </div>
              </div>
              {TASKS.map((task) => (
                <div key={task.id} className="border rounded-lg p-3 space-y-2">
                  <div className="flex items-center justify-between">
                    <div>
                      <span className="text-sm font-medium">{task.label}</span>
                      <p className="text-xs text-muted-foreground">{task.desc}</p>
                    </div>
                    <span className="text-xs font-mono text-muted-foreground">{effectiveChain.length} providers</span>
                  </div>
                  <div className="flex items-center gap-2 overflow-x-auto pb-1 scrollbar-hide">
                    {effectiveChain.map((providerId, i) => {
                      const tier = providerTier(providerId)
                      const tierConfig = {
                        tier1: { variant: 'default' as const, label: t('taskRouting.tier1') },
                        tier2: { variant: 'secondary' as const, label: t('taskRouting.tier2') },
                        tier3: { variant: 'outline' as const, label: t('taskRouting.tier3') },
                        tier4: { variant: 'destructive' as const, label: t('taskRouting.tier4') },
                      }[tier]
                      return (
                        <div key={providerId} className="flex items-center gap-1 px-2 py-1 rounded bg-muted border border-transparent">
                          <span className={`text-xs font-medium ${tierConfig.variant === 'destructive' ? 'text-destructive' : tierConfig.variant === 'default' ? 'text-primary' : ''}`}>
                            {providerId}
                          </span>
                          <Badge variant={tierConfig.variant} className="text-xs">
                            {tierConfig.label}
                          </Badge>
                          {i < effectiveChain.length - 1 && (
                            <span className="text-xs text-muted-foreground mx-1">→</span>
                          )}
                        </div>
                      )
                    })}
                    {effectiveChain.length === 0 && (
                      <span className="text-xs text-muted-foreground">{t('tierOrder.noProviders')}</span>
                    )}
                  </div>
                </div>
              ))}
            </CardContent>
          </Card>

          {/* Tier Priority Order — Q4 */}
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <RefreshCw className="h-4 w-4" />
                {t('tierOrder.title')}
              </CardTitle>
              <CardDescription>{t('tierOrder.desc')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="space-y-2">
                {tier1Order.map((provider, i) => (
                  <div key={provider} className="flex items-center gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      type="button"
                      onClick={() => moveProvider(i, -1)}
                      disabled={i === 0}
                      className="h-8 w-8 p-0"
                      data-testid={`tier-order-move-up-${i}`}
                    >
                      <ChevronUp className="h-3 w-3" />
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      type="button"
                      onClick={() => moveProvider(i, 1)}
                      disabled={i === tier1Order.length - 1}
                      className="h-8 w-8 p-0"
                      data-testid={`tier-order-move-down-${i}`}
                    >
                      <ChevronDown className="h-3 w-3" />
                    </Button>
                    <span className="flex-1 text-sm text-muted-foreground capitalize border-b border-b-transparent pb-1">
                      {provider}
                    </span>
                    <Button
                      variant="destructive"
                      size="sm"
                      type="button"
                      onClick={() => {
                        const next = tier1Order.filter((_, j) => j !== i)
                        setTier1Order(next)
                      }}
                      disabled={tier1Order.length === 1}
                      className="h-8 w-8 p-0"
                      data-testid={`tier-order-remove-${i}`}
                    >
                      <span className="h-3 w-3">×</span>
                    </Button>
                  </div>
                ))}
                <div className="flex items-center gap-2 mt-2">
                  <Button variant="outline" size="sm" type="button" onClick={resetTier1Order}>
                    {t('tierOrder.resetDefaults')}
                  </Button>
                  <Button
                    variant="default"
                    size="sm"
                    type="button"
                    onClick={saveTier1Order}
                    disabled={updateSettings.isPending}
                    data-testid="tier-order-save"
                  >
                    {updateSettings.isPending ? t('common.saving') : t('common.save')}
                  </Button>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Help link */}
          <div className="border-t pt-4">
            <a
              href="https://github.com/lfnovo/open-notebook/blob/main/docs/5-CONFIGURATION/ai-providers.md"
              target="_blank"
              rel="noopener noreferrer"
              className="text-sm text-primary hover:underline"
            >
              {t('apiKeys.learnMore')}
            </a>
          </div>
        </div>
      </div>
    </AppShell>
  )
}
