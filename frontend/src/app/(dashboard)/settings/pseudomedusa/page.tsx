'use client'

import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AppShell } from '@/components/layout/AppShell'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { Alert, AlertTitle, AlertDescription } from '@/components/ui/alert'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Badge } from '@/components/ui/badge'
import { Textarea } from '@/components/ui/textarea'
import { useTranslation } from '@/lib/hooks/use-translation'
import {
  usePseudoMedusaHealth,
  usePseudoMedusaManifests,
  usePseudoMedusaRun,
  usePseudoMedusaPipeline,
} from '@/lib/hooks/use-pseudomedusa'
import { useToast } from '@/lib/hooks/use-toast'
import {
  Wifi,
  CircuitBoard,
  Play,
  Terminal,
  RefreshCw,
  Copy,
  CheckCircle,
  AlertCircle,
  AlertTriangle,
} from 'lucide-react'

export default function PseudoMedusaPage() {
  const { t } = useTranslation()
  const { toast } = useToast()
  const queryClient = useQueryClient()

  const healthQuery = usePseudoMedusaHealth()
  const manifestsQuery = usePseudoMedusaManifests()
  const runMutation = usePseudoMedusaRun()
  const pipelineMutation = usePseudoMedusaPipeline()

  const health = healthQuery.data
  const manifests = manifestsQuery.data
  const capabilities = manifests?.providers ?? []

  const isLoading = healthQuery.isLoading || manifestsQuery.isLoading

  if (isLoading) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <LoadingSpinner size="lg" />
        </div>
      </AppShell>
    )
  }

  const healthyCapabilities = capabilities.filter((c) => c.healthy === true)
  const capabilityIds = healthyCapabilities.map((c) => c.capability ?? '').filter(Boolean)

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          {/* Header */}
          <div>
            <h1 className="font-display text-2xl font-bold tracking-tight flex items-center gap-2">
              <Wifi className="h-5 w-5 text-muted-foreground" />
              {t('pseudoMedusaSettingsTitle')}
            </h1>
            <p className="text-muted-foreground mt-1">{t('pseudoMedusaSettingsDesc')}</p>
          </div>

          {/* Gateway Health Card */}
          <Card className="space-y-4">
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <CircuitBoard className="h-5 w-5" />
                {t('pseudoMedusaGatewayHealth')}
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="flex items-center justify-between gap-4">
                <div className="flex items-center gap-3">
                  <Badge
                    variant={
                      health?.ok ? 'default' : health === null ? 'secondary' : 'destructive'
                    }
                    className="text-xs px-3"
                  >
                    {health?.ok
                      ? t('pseudoMedusaGatewayOnline')
                      : health === null
                      ? t('pseudoMedusaGatewayUnreachable')
                      : t('pseudoMedusaGatewayOffline')}
                  </Badge>
                  <span className="text-xs text-muted-foreground font-mono">
                    {health?.status ?? '-'}
                  </span>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    queryClient.invalidateQueries({
                      queryKey: ['pseudomedusa', 'health'],
                    })
                    queryClient.invalidateQueries({
                      queryKey: ['pseudomedusa', 'manifests'],
                    })
                  }}
                >
                  <RefreshCw className="h-4 w-4" />
                </Button>
              </div>
            </CardContent>
          </Card>

          {/* Capabilities Card */}
          <Card className="space-y-4">
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Play className="h-5 w-5" />
                {t('pseudoMedusaCapabilities')}
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              {capabilities.length === 0 ? (
                <div className="text-center py-4">
                  <AlertTriangle className="h-5 w-5 text-muted-foreground mx-auto mb-2" />
                  <p className="text-xs text-muted-foreground">
                    {t('pseudoMedusaNoCapabilities')}
                  </p>
                </div>
              ) : (
                <div className="grid gap-2 md:grid-cols-3">
                  {capabilities.map((cap) => (
                    <div
                      key={cap.capability ?? cap.id ?? 'unknown'}
                      className="flex items-center justify-between p-2 rounded border bg-muted/50"
                    >
                      <span
                        className={`text-xs font-medium capitalize ${
                          cap.healthy === true ? 'text-fern' : 'text-muted-foreground'
                        }`}
                      >
                        {cap.capability ?? cap.id ?? 'unknown'}
                      </span>
                      <Badge
                        variant={
                          cap.healthy === true ? 'default' : 'secondary'
                        }
                        className="text-xs px-2"
                      >
                        {cap.healthy === true ? 'Healthy' : 'Unhealthy'}
                      </Badge>
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>

          {/* Test Capability */}
          {capabilityIds.length > 0 && (
            <Card className="space-y-4">
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Terminal className="h-5 w-5" />
                  {t('pseudoMedusaTestCapability')}
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid gap-4 md:grid-cols-2">
                  <div className="space-y-2">
                    <Label className="text-sm font-medium">
                      {t('pseudoMedusaCapabilityLabel')}
                    </Label>
                    <SelectCapability
                      capabilities={capabilityIds}
                      onRun={async (capability) => {
                        const result = await runMutation.mutateAsync({
                          capability,
                          payload: undefined,
                        })
                        if (result?.ok) {
                          toast({
                            title: t('pseudoMedusaResult'),
                            description: `Capability "${capability}" executed successfully`,
                          })
                        } else {
                          toast({
                            variant: 'destructive',
                            title: t('pseudoMedusaError'),
                            description: result?.error ?? t('common.error'),
                          })
                        }
                      }}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label className="text-sm font-medium">
                      {t('pseudoMedusaPayloadLabel')}
                    </Label>
                    <Textarea
                      placeholder='{"key": "value"}'
                      className="h-32 font-mono text-xs"
                    />
                  </div>
                </div>
              </CardContent>
            </Card>
          )}

          {/* Test Pipeline */}
          <Card className="space-y-4">
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Play className="h-5 w-5" />
                {t('pseudoMedusaTestPipeline')}
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <Button
                onClick={async () => {
                  const result = await pipelineMutation.mutateAsync({ payload: undefined })
                  if (result?.ok) {
                    toast({
                      title: t('pseudoMedusaResult'),
                      description: 'Pipeline executed successfully',
                    })
                  } else {
                    toast({
                      variant: 'destructive',
                      title: t('pseudoMedusaError'),
                      description: result?.error ?? t('common.error'),
                    })
                  }
                }}
                disabled={pipelineMutation.isPending}
                className="w-auto"
              >
                {pipelineMutation.isPending ? (
                  <RefreshCw className="h-4 w-4 animate-spin" />
                ) : (
                  <Play className="h-4 w-4" />
                )}
                {t('pseudoMedusaExecute')}
              </Button>
            </CardContent>
          </Card>

          {/* Powered by badge */}
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <CircleDot className="h-2 w-2 rounded-full bg-teal" />
            {t('pseudoMedusaPoweredBy')}
          </div>
        </div>
      </div>
    </AppShell>
  )
}

function SelectCapability({
  capabilities,
  onRun,
}: {
  capabilities: string[]
  onRun: (capability: string) => void | Promise<void>
}) {
  const { t } = useTranslation()
  const [selected, setSelected] = useState<string>('')

  return (
    <div className="space-y-2">
      <select
        value={selected}
        onChange={(e) => setSelected(e.target.value)}
        className="w-full border rounded-lg p-2 text-sm bg-input"
      >
        <option value="">{t('common.select')}</option>
        {capabilities.map((cap) => (
          <option key={cap} value={cap}>
            {cap}
          </option>
        ))}
      </select>
      <Button
        onClick={() => {
          if (!selected) return
          onRun(selected)
        }}
        disabled={!selected}
        size="sm"
        className="w-auto"
      >
        {t('pseudoMedusaExecute')}
      </Button>
    </div>
  )
}

function CircleDot({ className }: { className?: string }) {
  return <span className={className} />
}
