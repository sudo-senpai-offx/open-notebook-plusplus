"use client"

import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { Alert, AlertTitle, AlertDescription } from '@/components/ui/alert'
import { useSettings, useUpdateSettings } from '@/lib/hooks/use-settings'
import { providersApi } from '@/lib/api/providers'
import {
  SettingsResponse,
  SettingsUpdate,
  SettingsSecretField,
  SETTINGS_SECRET_MASK,
  ProviderHealth,
} from '@/lib/types/api'
import { useCallback, useEffect, useState } from 'react'
import { ChevronUp, ChevronDown, RefreshCw, Key, ShieldAlert, AlertCircle, Wifi } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import { usePseudoMedusaHealth, usePseudoMedusaManifests } from '@/lib/hooks/use-pseudomedusa'
import { isFeatureEnabled } from '@/lib/features'

const SECTION_0 = 'section0'
const SECTION_1 = 'section1'
const SECTION_2 = 'section2'
const SECTION_3 = 'section3'
const SECTION_4 = 'section4'

const DEFAULT_FALLBACK_CHAIN = ['deepseek-web', 'google-ai-mode', 'duck-ai', 'ollama']
const DEFAULT_PODCAST_TTS_PRIORITY = ['piper', 'edge-tts', 'browser']

const SECRET_FIELDS: SettingsSecretField[] = [
  'deepseek_authorization_token',
  'deepseek_ds_session_id',
  'gemini_api_key',
]

export function SettingsForm() {
  const { t } = useTranslation()
  const { data: settings, isLoading, error } = useSettings()
  const updateSettings = useUpdateSettings()

  const [health, setHealth] = useState<ProviderHealth[]>([])
  const [providerInfo, setProviderInfo] = useState<{ name: string; required_env: string[] }[]>([])
  const [healthLoading, setHealthLoading] = useState(false)
  const [activeSection, setActiveSection] = useState(SECTION_1)
  const [formData, setFormData] = useState<Record<string, unknown>>({})

  useEffect(() => {
    let mounted = true
    const loadHealth = async () => {
      setHealthLoading(true)
      try {
        const healthData = await providersApi.health()
        if (mounted) setHealth(healthData)
      } catch {
        if (mounted) setHealth([])
      }
      try {
        const infoData = await providersApi.list()
        if (mounted)
          setProviderInfo(
            infoData.map((p) => ({ name: p.name, required_env: p.required_env ?? [] }))
          )
      } catch {
        if (mounted) setProviderInfo([])
      } finally {
        if (mounted) setHealthLoading(false)
      }
    }
    loadHealth()
    return () => { mounted = false }
  }, [])

  const registerChange = useCallback((field: string, value: unknown) => {
    setFormData(prev => ({ ...prev, [field]: value }))
  }, [])

  const onSubmit = async () => {
    const payload: Partial<SettingsUpdate> = { ...formData }

    // Secret fields: if untouched mask (=== SETTINGS_SECRET_MASK) omit so
    // the backend preserves the existing secret; if edited to "" clear it;
    // otherwise send the new value.
    for (const f of SECRET_FIELDS) {
      if (!(f in payload)) continue
      const v = payload[f]
      if (v === SETTINGS_SECRET_MASK) {
        delete payload[f] // untouched mask → backend preserves existing secret
      } else if (v === '' || v === null) {
        payload[f] = '' // explicit clear
      }
    }

    try {
      await updateSettings.mutateAsync(payload)
    } catch {
      // error toast handled by useUpdateSettings
    }
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-12">
        <RefreshCw className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    )
  }

  if (error) {
    return (
      <Alert variant="destructive">
        <AlertTitle>{t('settings.loadFailed')}</AlertTitle>
        <AlertDescription>
          {error instanceof Error ? error.message : t('common.error')}
        </AlertDescription>
      </Alert>
    )
  }

  const sectionLabels: Record<string, string> = {
    [SECTION_0]: t('sectionProcessingMode'),
    [SECTION_1]: t('sectionProvidersRouting'),
    [SECTION_2]: t('sectionContextPreprocessing'),
    [SECTION_3]: t('sectionLearningGeneration'),
    [SECTION_4]: t('sectionIngestionSync'),
  }

  return (
    <form
      onSubmit={onSubmit}
      className="space-y-6"
      data-testid="settings-form"
    >
      {/* Processing Mode — always visible at top (prominent per Q6) */}
      <ProcessingModeSection settings={settings} registerChange={registerChange} />

      <div className="flex gap-2 overflow-x-auto pb-2 scrollbar-hide">
        {[SECTION_1, SECTION_2, SECTION_3, SECTION_4].map((key) => (
          <Button
            key={key}
            type="button"
            variant={activeSection === key ? 'default' : 'outline'}
            size="sm"
            onClick={() => setActiveSection(key)}
            className="whitespace-nowrap px-3"
          >
            {sectionLabels[key]}
          </Button>
        ))}
      </div>

      {activeSection === SECTION_1 && (
        <Section1 settings={settings} health={health} providerInfo={providerInfo} healthLoading={healthLoading} registerChange={registerChange} />
      )}
      {activeSection === SECTION_2 && <Section2 settings={settings} registerChange={registerChange} />}
      {activeSection === SECTION_3 && <Section3 settings={settings} registerChange={registerChange} />}
      {activeSection === SECTION_4 && <Section4 settings={settings} registerChange={registerChange} />}

      <div className="flex justify-end pt-4">
        <Button type="submit" disabled={updateSettings.isPending}>
          {updateSettings.isPending ? t('common.saving') : t('labelSave')}
        </Button>
      </div>
    </form>
  )
}

/* ══════════════════════════════════════════════════════════════════════
   Section 1 — Providers & Routing
   ═════════════════════════════════════════════════════════════════════ */

function Section1({ settings, health, providerInfo, healthLoading, registerChange }: {
  settings: SettingsResponse | undefined
  health: ProviderHealth[]
  providerInfo: { name: string; required_env: string[] }[]
  healthLoading: boolean
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const s = settings as unknown as Record<string, unknown>

  // Per-secret-field edit state: { edited: boolean; value: string }
  const [secretEdits, setSecretEdits] = useState<Record<string, { edited: boolean; value: string }>>({})

  useEffect(() => {
    for (const f of SECRET_FIELDS) {
      if (!(f in secretEdits)) {
        const val = s[f] as string | null | undefined
        const configured = s[`${f}_configured`] as boolean | undefined
        setSecretEdits(prev => ({ ...prev, [f]: {
          edited: false,
          value: configured ? SETTINGS_SECRET_MASK : (val ?? ''),
        } }))
      }
    }
  }, [s])

  const startEditing = (field: string) => {
    setSecretEdits(prev => ({ ...prev, [field]: { ...prev[field]!, edited: true } }))
  }

  const onSecretChange = (field: string, value: string) => {
    setSecretEdits(prev => ({ ...prev, [field]: { ...prev[field]!, edited: true, value } }))
    registerChange(field, value)
  }

  const onSecretClear = (field: string) => {
    setSecretEdits(prev => ({ ...prev, [field]: { edited: true, value: '' } }))
    registerChange(field, '')
  }

  const secretValue = (field: string) => secretEdits[field]?.value ?? ''

  return (
    <div className="space-y-6">
      {/* Health strip */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ShieldAlert className="h-5 w-5" />
            {t('healthStripTitle')}
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
            {health.map((p) => {
              const info = providerInfo.find((i) => i.name === p.provider_id)
              const requiredEnv = info?.required_env
              const isKnownZeroConfig = requiredEnv !== undefined && requiredEnv.length === 0
              const credentialsOk = p.available && (isKnownZeroConfig || p.credentials_configured)
              return (
                <div key={p.provider_id} className="border rounded-lg p-3 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-medium capitalize">{p.provider_id}</span>
                    <Badge variant={p.available ? 'default' : 'destructive'} className="text-xs">
                      {p.available ? t('healthStripAvailable') : t('healthStripUnavailable')}
                    </Badge>
                  </div>
                  <div className="flex items-center justify-between text-xs text-muted-foreground mb-1">
                    <span>{t('healthStripCredentials')}</span>
                    <Badge
                      variant={credentialsOk ? 'default' : 'secondary'}
                      className="text-xs"
                    >
                      {isKnownZeroConfig
                        ? t('healthStripZeroConfig') || 'Zero-config (active)'
                        : credentialsOk
                        ? t('labelConfigured')
                        : t('labelNotConfigured')}
                    </Badge>
                  </div>
                <div className="flex items-center justify-between text-xs text-muted-foreground mb-1">
                  <span>{t('healthStripCircuitBreaker')}</span>
                  <span className="font-mono">{p.circuit_breaker}</span>
                </div>
                <div className="flex items-center justify-between text-xs text-muted-foreground">
                  <span>{t('healthStripRpm')}</span>
                  <span className="font-mono">{p.rpm_remaining} / {p.rpm_limit}</span>
                </div>
              </div>
              )})}
              {health.length === 0 && (
              <div className="col-span-full text-sm text-muted-foreground text-center py-4">
                {healthLoading ? t('common.loading') : t('common.error')}
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Category 1 — AI Providers */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Key className="h-5 w-5" />
            {t('catAiProviders')}
          </CardTitle>
          <CardDescription>{t('catAiProvidersDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <ProviderInput
            label={t('labelLightpandaCdpUrl')}
            help={t('labelLightpandaCdpUrlHelp')}
            field="lightpanda_cdp_url"
            configured={Boolean(s['lightpanda_cdp_url_configured'] ?? s['lightpanda_cdp_url'])}
            value={String(s['lightpanda_cdp_url'] ?? '')}
            registerChange={registerChange}
          />
          <ProviderInput
            label={t('labelGoogleAiModeUrl')}
            help={t('labelGoogleAiModeUrlHelp')}
            field="google_ai_mode_url"
            configured={Boolean(s['google_ai_mode_url_configured'] ?? s['google_ai_mode_url'])}
            value={String(s['google_ai_mode_url'] ?? '')}
            registerChange={registerChange}
          />
          <ProviderInput
            label={t('labelDuckAiUrl')}
            help={t('labelDuckAiUrlHelp')}
            field="duck_ai_url"
            configured={Boolean(s['duck_ai_url_configured'] ?? s['duck_ai_url'])}
            value={String(s['duck_ai_url'] ?? '')}
            registerChange={registerChange}
          />
          <ProviderInput
            label={t('labelOllamaUrl')}
            help={t('labelOllamaUrlHelp')}
            field="ollama_base_url"
            configured={Boolean(s['ollama_base_url_configured'] ?? s['ollama_base_url'])}
            value={String(s['ollama_base_url'] ?? '')}
            registerChange={registerChange}
          />
          <SecretInput
            label={t('labelDeepseekSessionId')}
            help={t('labelDeepseekSessionIdHelp')}
            field="deepseek_ds_session_id"
            configured={Boolean(s['deepseek_ds_session_id_configured'])}
            value={secretValue('deepseek_ds_session_id')}
            onChange={(v) => onSecretChange('deepseek_ds_session_id', v)}
            onClear={() => onSecretClear('deepseek_ds_session_id')}
            onEdit={() => startEditing('deepseek_ds_session_id')}
          />
          <SecretInput
            label={t('labelDeepseekAuthToken')}
            help={t('labelDeepseekAuthTokenHelp')}
            field="deepseek_authorization_token"
            configured={Boolean(s['deepseek_authorization_token_configured'])}
            value={secretValue('deepseek_authorization_token')}
            onChange={(v) => onSecretChange('deepseek_authorization_token', v)}
            onClear={() => onSecretClear('deepseek_authorization_token')}
            onEdit={() => startEditing('deepseek_authorization_token')}
          />
          <SecretInput
            label={t('labelGeminiApiKey')}
            help={t('labelGeminiApiKeyHelp')}
            field="gemini_api_key"
            configured={Boolean(s['gemini_api_key_configured'])}
            value={secretValue('gemini_api_key')}
            onChange={(v) => onSecretChange('gemini_api_key', v)}
            onClear={() => onSecretClear('gemini_api_key')}
            onEdit={() => startEditing('gemini_api_key')}
          />
        </CardContent>
      </Card>

      {/* Category 2 — Provider Routing */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">{t('catProviderRouting')}</CardTitle>
          <CardDescription>{t('catProviderRoutingDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <FallbackChainInput
            value={Array.isArray(s['fallback_chain']) ? (s['fallback_chain'] as string[]) : DEFAULT_FALLBACK_CHAIN}
            registerChange={registerChange}
          />
        </CardContent>
      </Card>

      {/* Category 3 — Rate Limits */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <AlertCircle className="h-5 w-5" />
            {t('catRateLimits')}
          </CardTitle>
          <CardDescription>{t('catRateLimitsDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <RateLimitInputs health={health} settings={settings} registerChange={registerChange} />
        </CardContent>
      </Card>

      {/* Category 3b — Provider Tiers */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ShieldAlert className="h-5 w-5" />
            {t('catProviderTiers')}
          </CardTitle>
          <CardDescription>{t('catProviderTiersDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <BooleanRow
            label={t('labelTier2Enabled')}
            field="tier_2_enabled"
            defaultValue={true}
            settings={s}
            registerChange={registerChange}
          />
          <p className="text-xs text-muted-foreground">{t('labelTier2EnabledHelp')}</p>
          <BooleanRow
            label={t('labelTier3Enabled')}
            field="tier_3_enabled"
            defaultValue={true}
            settings={s}
            registerChange={registerChange}
          />
          <p className="text-xs text-muted-foreground">{t('labelTier3EnabledHelp')}</p>
          <BooleanRow
            label={t('labelPreferApiKeyProviders')}
            field="prefer_api_key_providers"
            defaultValue={false}
            settings={s}
            registerChange={registerChange}
          />
          <p className="text-xs text-muted-foreground">{t('labelPreferApiKeyProvidersHelp')}</p>
        </CardContent>
      </Card>

      {/* Category 3c — Retry Behavior */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <RefreshCw className="h-5 w-5" />
            {t('catRetryBehavior')}
          </CardTitle>
          <CardDescription>{t('catRetryBehaviorDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <NumberInput
            label={t('labelCloudRetryIntervalSeconds')}
            field="cloud_retry_interval_seconds"
            value={s['cloud_retry_interval_seconds'] as number | undefined}
            registerChange={registerChange}
          />
          <p className="text-xs text-muted-foreground">{t('labelCloudRetryIntervalSecondsHelp')}</p>
          <NumberInput
            label={t('labelCloudRetryMaxMinutes')}
            field="cloud_retry_max_minutes"
            value={s['cloud_retry_max_minutes'] as number | undefined}
            registerChange={registerChange}
          />
          <p className="text-xs text-muted-foreground">{t('labelCloudRetryMaxMinutesHelp')}</p>
        </CardContent>
      </Card>

      {/* Category 3d — Vault Retention */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ShieldAlert className="h-5 w-5" />
            {t('catVaultRetention')}
          </CardTitle>
          <CardDescription>{t('catVaultRetentionDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <NumberInput
            label={t('labelVaultRetentionDays')}
            field="vault_retention_days"
            value={s['vault_retention_days'] as number | undefined}
            registerChange={registerChange}
          />
          <p className="text-xs text-muted-foreground">{t('labelVaultRetentionDaysHelp')}</p>
        </CardContent>
      </Card>
    </div>
  )
}

/* ══════════════════════════════════════════════════════════════════════
   Processing Mode Section — standalone, always visible at top
   ══════════════════════════════════════════════════════════════════════ */

function ProcessingModeSection({ settings, registerChange }: {
  settings: SettingsResponse | undefined
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const s = settings as unknown as Record<string, unknown>

  const currentMode = String(s['processing_mode'] ?? 'local_first_escalate')

  const modes: { value: string; label: string; help: string }[] = [
    {
      value: 'cloud_first_immediate',
      label: t('modeCloudFirstImmediate'),
      help: t('modeCloudFirstImmediateHelp'),
    },
    {
      value: 'cloud_first_wait',
      label: t('modeCloudFirstWait'),
      help: t('modeCloudFirstWaitHelp'),
    },
    {
      value: 'local_only',
      label: t('modeLocalOnly'),
      help: t('modeLocalOnlyHelp'),
    },
    {
      value: 'pause_on_cloud_fail',
      label: t('modePauseOnCloudFail'),
      help: t('modePauseOnCloudFailHelp'),
    },
    {
      value: 'local_first_escalate',
      label: t('modeLocalFirstEscalate'),
      help: t('modeLocalFirstEscalateHelp'),
    },
  ]

  return (
    <Card className="space-y-4">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <AlertCircle className="h-5 w-5" />
          {t('catProcessingMode')}
        </CardTitle>
        <CardDescription>{t('catProcessingModeDesc')}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="space-y-1">
          <Label className="text-sm font-medium">{t('labelProcessingMode')}</Label>
          <p className="text-xs text-muted-foreground">{t('labelProcessingModeHelp')}</p>
        </div>
        <div className="grid gap-2 md:grid-cols-2">
          {modes.map((m) => (
            <div
              key={m.value}
              className={`flex items-center gap-3 rounded-lg border p-3 transition-all ${
                currentMode === m.value
                  ? 'ring-2 ring-primary bg-primary/5'
                  : 'bg-muted hover:bg-muted/50'
              }`}
            >
              <input
                type="radio"
                name="processing_mode"
                value={m.value}
                data-testid={`mode-${m.value}`}
                checked={currentMode === m.value}
                onChange={() => registerChange('processing_mode', m.value)}
                className="h-4 w-4 shrink-0 text-primary"
              />
              <div className="flex-1">
                <span className="text-sm font-medium">{m.label}</span>
                <p className="text-xs text-muted-foreground">{m.help}</p>
              </div>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  )
}

/* ══════════════════════════════════════════════════════════════════════
   Section 2 — Context & Preprocessing
   ═══════════════════════════════════════════════════════════════════════ */

/* ══════════════════════════════════════════════════════════════════════
   Section 2 — Context & Preprocessing
   ═════════════════════════════════════════════════════════════════════ */

function Section2({ settings, registerChange }: {
  settings: SettingsResponse | undefined
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const s = settings as unknown as Record<string, unknown>

  return (
    <div className="space-y-6">
      {/* Category 4 — Context Windows */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">{t('catContextWindows')}</CardTitle>
          <CardDescription>{t('catContextWindowsDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <NumberInput
            label={t('labelDeepseekMaxSingleTurnChars')}
            field="deepseek_max_single_turn_chars"
            value={s['deepseek_max_single_turn_chars'] as number | undefined}
            registerChange={registerChange}
          />
          <NumberInput
            label={t('labelAckChunkChars')}
            field="ack_chunk_chars"
            value={s['ack_chunk_chars'] as number | undefined}
            registerChange={registerChange}
          />
          <NumberInput
            label={t('labelRollingHistoryTurns')}
            field="rolling_history_turns"
            value={s['rolling_history_turns'] as number | undefined}
            registerChange={registerChange}
          />
        </CardContent>
      </Card>

      {/* Category 5 — Artifact Tiers */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">{t('catArtifactTiers')}</CardTitle>
          <CardDescription>{t('catArtifactTiersDesc')}</CardDescription>
        </CardHeader>
        <CardContent>
          <SelectField
            label={t('labelDefaultArtifactTier')}
            field="default_artifact_tier"
            value={String(s['default_artifact_tier'] ?? '')}
            items={[
              { value: 'dense_facts', label: t('labelArtifactTierDenseFacts') },
              { value: 'auto', label: t('labelArtifactTierAuto') },
              { value: 'raw', label: t('labelArtifactTierRaw') },
              { value: 'hierarchical_summary', label: t('labelArtifactTierHierarchicalSummary') },
            ]}
            registerChange={registerChange}
          />
        </CardContent>
      </Card>

      {/* Category 6 — Preprocessor Groups */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">{t('catPreprocessorGroups')}</CardTitle>
          <CardDescription>{t('catPreprocessorGroupsDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <BooleanRow
            label={t('preprocessorDocuments')}
            field="preprocess_documents"
            defaultValue={true}
            settings={s}
            registerChange={registerChange}
          />
          <BooleanRow
            label={t('preprocessorAudio')}
            field="preprocess_audio"
            defaultValue={true}
            settings={s}
            registerChange={registerChange}
          />
          <BooleanRow
            label={t('preprocessorImage')}
            field="preprocess_image"
            defaultValue={true}
            settings={s}
            registerChange={registerChange}
          />
          <BooleanRow
            label={t('preprocessorVideo')}
            field="preprocess_video"
            defaultValue={true}
            settings={s}
            registerChange={registerChange}
          />
          <BooleanRow
            label={t('preprocessorForceEnabled')}
            field="preprocess_force_enabled"
            defaultValue={true}
            settings={s}
            registerChange={registerChange}
          />
        </CardContent>
      </Card>
    </div>
  )
}

/* ══════════════════════════════════════════════════════════════════════
   Section 3 — Learning & Generation Pipelines
   ═════════════════════════════════════════════════════════════════════ */

function Section3({ settings, registerChange }: {
  settings: SettingsResponse | undefined
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const s = settings as unknown as Record<string, unknown>

  return (
    <div className="space-y-6">
      {/* Category 7 — FSRS Learning */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">{t('catFsrsLearning')}</CardTitle>
          <CardDescription>{t('catFsrsLearningDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <NumberInput
            label={t('labelFsrsDesiredRetention')}
            field="fsrs_desired_retention"
            value={s['fsrs_desired_retention'] as number | undefined}
            registerChange={registerChange}
          />
          <NumberInput
            label={t('labelFsrsNewCardsPerDay')}
            field="fsrs_new_cards_per_day"
            value={s['fsrs_new_cards_per_day'] as number | undefined}
            registerChange={registerChange}
          />
          <NumberInput
            label={t('labelFsrsLeechThreshold')}
            field="fsrs_leech_threshold"
            value={s['fsrs_leech_threshold'] as number | undefined}
            registerChange={registerChange}
          />
        </CardContent>
      </Card>

      {/* Category 8 — Storytelling */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">{t('catStorytelling')}</CardTitle>
          <CardDescription>{t('catStorytellingDesc')}</CardDescription>
        </CardHeader>
        <CardContent>
          <NumberInput
            label={t('labelStorytellingDiversionBudget')}
            field="storytelling_diversion_budget_max"
            value={s['storytelling_diversion_budget_max'] as number | undefined}
            registerChange={registerChange}
          />
        </CardContent>
      </Card>

      {/* Category 9 — Style Scorer */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">{t('catStyleScorer')}</CardTitle>
          <CardDescription>{t('catStyleScorerDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-2">
            <Label className="text-sm font-medium">{t('labelStyleScorerLLMWeight')}</Label>
            <div className="flex items-center gap-3 text-sm">
              <span className="w-24 font-mono" data-testid="llm-weight-value">
                {Number(s['style_scorer_llm_weight'] ?? 0.60).toFixed(2)}
              </span>
              <span className="text-xs text-muted-foreground" data-testid="deterministic-weight-value">
                {t('labelDeterministicWeight')}: {Number(1 - Number(s['style_scorer_llm_weight'] ?? 0.60)).toFixed(2)}
              </span>
            </div>
            <input
              type="range"
              min="0"
              max="1"
              step="0.05"
              defaultValue={String(s['style_scorer_llm_weight'] ?? 0.60)}
              className="w-full h-2 bg-surface-recessed rounded-lg appearance-none cursor-pointer accent-primary"
            />
            <p className="text-xs text-muted-foreground">{t('labelStyleScorerLLMWeightHelp')}</p>
          </div>
        </CardContent>
      </Card>

      {/* Category 10 — Podcast */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">{t('catPodcast')}</CardTitle>
          <CardDescription>{t('catPodcastDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <FallbackChainInput
            value={Array.isArray(s['podcast_tts_priority']) ? (s['podcast_tts_priority'] as string[]) : DEFAULT_PODCAST_TTS_PRIORITY}
            registerChange={registerChange}
          />
        </CardContent>
      </Card>
    </div>
  )
}

/* ══════════════════════════════════════════════════════════════════════
   Section 4 — Ingestion, Sync & System
   ═════════════════════════════════════════════════════════════════════ */

function Section4({ settings, registerChange }: {
  settings: SettingsResponse | undefined
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const s = settings as unknown as Record<string, unknown>

  return (
    <div className="space-y-6">
      {/* Category 11 — Ingestion & Sync */}
      <Card className="space-y-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">{t('catIngestionSync')}</CardTitle>
          <CardDescription>{t('catIngestionSyncDesc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <NumberInput
            label={t('labelSourceStalenessThreshold')}
            field="source_staleness_threshold_hours"
            value={s['source_staleness_threshold_hours'] as number | undefined}
            registerChange={registerChange}
          />
          <BooleanRow
            label={t('labelInboxAutoSync')}
            field="inbox_auto_sync_enabled"
            defaultValue={false}
            settings={s}
            registerChange={registerChange}
          />
        </CardContent>
      </Card>

      {/* PseudoMedusa Gateway capabilities badge (feature-gated) */}
      {isFeatureEnabled('web2md') && (
        <Card className="space-y-4">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Wifi className="h-5 w-5" />
              {t('catPseudoMedusa')}
            </CardTitle>
            <CardDescription>{t('catPseudoMedusaDesc')}</CardDescription>
          </CardHeader>
          <PseudoMedusaBadgeCard />
        </Card>
      )}
    </div>
  )
}

function PseudoMedusaBadgeCard() {
  const { t } = useTranslation()
  const health = usePseudoMedusaHealth()
  const manifests = usePseudoMedusaManifests()

  const capabilityNames: string[] = []
  const caps = manifests?.data?.capabilities
  if (caps) {
    for (const key of Object.keys(caps)) {
      if (caps[key] === true) capabilityNames.push(key)
    }
  }

  return (
    <CardContent className="space-y-3">
      <div className="flex items-center gap-3">
        <Badge
          variant={health.data?.ok ? 'default' : 'secondary'}
          className="text-xs px-3"
        >
          {health.data?.ok
            ? t('pseudoMedusa.gatewayOnline')
            : t('pseudoMedusa.gatewayOffline')}
        </Badge>
        <span className="text-xs text-muted-foreground font-mono">
          {health.data?.status ?? '-'}
        </span>
      </div>

      <div className="flex flex-wrap gap-2">
        {capabilityNames.length === 0 ? (
          <span className="text-xs text-muted-foreground">
            {t('pseudoMedusa.noCapabilities')}
          </span>
        ) : (
          capabilityNames.map(([name]) => (
            <Badge key={name} variant="outline" className="text-xs">
              {String(name).replace(/_/g, ' ').replace(/\b\w/g, (c) =>
                c.toUpperCase(),
              )}
            </Badge>
          ))
        )}
      </div>
    </CardContent>
  )
}

/* ══════════════════════════════════════════════════════════════════════
   Sub-components — Section 1
   ═════════════════════════════════════════════════════════════════════ */

function ProviderInput({ label, help, field, configured, value, registerChange }: {
  label: string
  help: string
  field: string
  configured: boolean
  value: string
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const [edited, setEdited] = useState(false)
  const [inputValue, setInputValue] = useState(value)

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <Label htmlFor={field} className="text-sm font-medium">{label}</Label>
        <Badge variant={configured ? 'default' : 'secondary'} className="text-xs px-2 py-1">
          {configured ? t('labelConfigured') : t('labelNotConfigured')}
        </Badge>
      </div>
      {edited ? (
        <Input
          id={field}
          value={inputValue}
          onChange={(e) => {
            setInputValue(e.target.value)
            registerChange(field, e.target.value)
          }}
          placeholder={t('labelClear')}
          className="text-sm"
        />
      ) : (
        <div className="flex items-center gap-2 text-sm text-muted-foreground bg-muted rounded p-2">
          <span className="font-mono">{value || '—'}</span>
          <Button variant="ghost" size="sm" type="button" onClick={() => { setEdited(true); setInputValue(value) }}>{t('labelEdit')}</Button>
          <Button variant="destructive" size="sm" type="button" onClick={() => { setEdited(true); setInputValue(''); registerChange(field, '') }}>{t('labelClear')}</Button>
        </div>
      )}
      <p className="text-xs text-muted-foreground">{help}</p>
    </div>
  )
}

function SecretInput({ label, help, field, configured, value, onChange, onClear, onEdit }: {
  label: string
  help: string
  field: string
  configured: boolean
  value: string
  onChange: (v: string) => void
  onClear: () => void
  onEdit: () => void
}) {
  const { t } = useTranslation()
  const [edited, setEdited] = useState(false)
  const [inputValue, setInputValue] = useState(value)

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <Label htmlFor={field} className="text-sm font-medium">{label}</Label>
        <Badge variant={configured ? 'default' : 'secondary'} className="text-xs px-2 py-1">
          {configured ? t('labelConfigured') : t('labelNotConfigured')}
        </Badge>
      </div>
      {edited ? (
        <Input
          id={field}
          type="password"
          value={inputValue}
          onChange={(e) => {
            setInputValue(e.target.value)
            onChange(e.target.value)
          }}
          placeholder={configured ? SETTINGS_SECRET_MASK : ''}
          className="text-sm"
        />
      ) : (
        <div className="flex items-center gap-2 text-sm text-muted-foreground bg-muted rounded p-2">
          <span className="font-mono">{SETTINGS_SECRET_MASK}</span>
          <Button variant="ghost" size="sm" type="button" onClick={() => { setEdited(true); setInputValue(value); onEdit() }}>{t('labelEdit')}</Button>
          <Button variant="destructive" size="sm" type="button" data-testid={`clear-${field}`} onClick={() => { setEdited(true); setInputValue(''); onClear() }}>{t('labelClear')}</Button>
        </div>
      )}
      <p className="text-xs text-muted-foreground">{help}</p>
    </div>
  )
}

function FallbackChainInput({ value, registerChange }: {
  value: string[]
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const [chain, setChain] = useState(value)
  const providers = ['deepseek-web', 'google-ai-mode', 'duck-ai', 'ollama', 'groq', 'nvidia', 'openrouter']

  const move = (index: number, dir: number) => {
    const next = [...chain]
    const target = index + dir
    if (target < 0 || target >= next.length) return
    ;[next[index], next[target]] = [next[target], next[index]]
    setChain(next)
    registerChange('fallback_chain', next)
  }

  const reset = () => {
    const next = [...DEFAULT_FALLBACK_CHAIN]
    setChain(next)
    registerChange('fallback_chain', next)
  }

  const addProvider = (val: string) => {
    if (val && !chain.includes(val)) {
      const next = [...chain, val]
      setChain(next)
      registerChange('fallback_chain', next)
    }
  }

  return (
    <div className="space-y-3">
      <div className="space-y-1">
        {chain.map((provider, i) => (
          <div key={provider} className="flex items-center gap-2">
            <Button variant="outline" size="sm" type="button" onClick={() => move(i, -1)} disabled={i === 0}>
              <ChevronUp className="h-3 w-3" />
            </Button>
            <Button variant="outline" size="sm" type="button" onClick={() => move(i, 1)} disabled={i === chain.length - 1}>
              <ChevronDown className="h-3 w-3" />
            </Button>
            <span className="flex-1 text-sm text-muted-foreground capitalize">{provider}</span>
            <Button variant="destructive" size="sm" type="button" onClick={() => {
              const next = chain.filter((_, j) => j !== i)
              setChain(next)
              registerChange('fallback_chain', next)
            }} disabled={chain.length === 1}>
              <span className="h-3 w-3">×</span>
            </Button>
          </div>
        ))}
        <div className="flex items-center gap-2">
          <Select
            value=""
            onValueChange={addProvider}
          >
            <SelectTrigger className="w-48">
              <SelectValue placeholder="Add provider" />
            </SelectTrigger>
            <SelectContent>
              {providers.filter((p) => !chain.includes(p)).map((p) => (
                <SelectItem key={p} value={p}>{p}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
      <div className="flex gap-2">
        <Button variant="outline" size="sm" type="button" onClick={reset}>{t('labelResetDefaults')}</Button>
      </div>
    </div>
  )
}

function RateLimitInputs({ health, settings, registerChange }: {
  health: ProviderHealth[]
  settings: SettingsResponse | undefined
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const s = settings as unknown as Record<string, unknown>
  const rpmLimits = s['provider_rpm_limits'] as Record<string, number> | undefined
  const [edits, setEdits] = useState<Record<string, number>>({})

  useEffect(() => {
    if (rpmLimits) setEdits({ ...rpmLimits })
  }, [rpmLimits])

  const providersWithRpm = health.map((h) => h.provider_id)

  return (
    <div className="space-y-2">
      {providersWithRpm.map((p) => (
        <div key={p} className="flex items-center justify-between gap-2">
          <span className="text-sm capitalize">{p}</span>
          <Input
            type="number"
            value={edits[p] ?? ''}
            onChange={(e) => {
              const v = Number(e.target.value) || 0
              setEdits(prev => ({ ...prev, [p]: v }))
              registerChange('provider_rpm_limits', { ...edits, [p]: v })
            }}
            className="w-24 text-sm"
          />
          <span className="text-xs text-muted-foreground">RPM</span>
        </div>
      ))}
    </div>
  )
}

/* ══════════════════════════════════════════════════════════════════════
   Shared form primitives
   ═════════════════════════════════════════════════════════════════════ */

function NumberInput({ label, field, value, registerChange }: {
  label: string
  field: string
  value: number | undefined
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const [inputValue, setInputValue] = useState(value ?? '')

  return (
    <div className="space-y-1">
      <Label htmlFor={field} className="text-sm font-medium">{label}</Label>
      <Input
        id={field}
        data-testid={`number-${field}`}
        type="number"
        value={inputValue}
        onChange={(e) => {
          setInputValue(e.target.value)
          registerChange(field, e.target.value)
        }}
        className="text-sm"
      />
    </div>
  )
}

function SelectField({ label, field, value, items, registerChange }: {
  label: string
  field: string
  value: string
  items: { value: string; label: string }[]
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const [inputValue, setInputValue] = useState(value)

  return (
    <div className="space-y-1">
      <Label htmlFor={field} className="text-sm font-medium">{label}</Label>
      <Select
        value={inputValue}
        onValueChange={(val) => {
          setInputValue(val)
          registerChange(field, val)
        }}
      >
        <SelectTrigger className="w-full">
          <SelectValue placeholder={inputValue || ''} />
        </SelectTrigger>
        <SelectContent>
          {items.map((item) => (
            <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  )
}

function BooleanRow({ label, field, defaultValue, settings, registerChange }: {
  label: string
  field: string
  defaultValue: boolean
  settings: Record<string, unknown>
  registerChange: (field: string, value: unknown) => void
}) {
  const { t } = useTranslation()
  const [checked, setChecked] = useState<boolean>(Boolean(settings[field] ?? defaultValue))

  return (
    <div className="flex items-center justify-between space-y-0">
      <Label htmlFor={field} className="text-sm font-medium">{label}</Label>
      <Checkbox
        id={field}
        data-testid={`boolean-${field}`}
        checked={checked}
        onCheckedChange={(val) => {
          setChecked(Boolean(val))
          registerChange(field, val)
        }}
      />
    </div>
  )
}
