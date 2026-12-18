'use client'

import Link from 'next/link'
import { useCallback, useEffect, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Alert, AlertTitle, AlertDescription } from '@/components/ui/alert'
import { useVisiblePolling } from '@/lib/hooks/use-visible-polling'
import apiClient from '@/lib/api/client'
import { providersApi } from '@/lib/api/providers'
import type { ProviderCurrentState, ProviderHealth } from '@/lib/types/api'
import { AlertCircle } from 'lucide-react'

type HealthStatus = 'healthy' | 'degraded' | 'down'

const MAX_RETRIES = 24

interface MetricCardProps {
  title: string
  value: string | number
  subtitle?: string
  status?: HealthStatus
}

function MetricCard({ title, value, subtitle, status }: MetricCardProps) {
  const statusColor = status === 'healthy' ? 'bg-green-500' : status === 'degraded' ? 'bg-yellow-500' : 'bg-red-500'
  return (
    <Card>
      <CardContent className="p-4">
        <div className="flex items-between justify-between">
          <div>
            <p className="text-xs text-muted-foreground">{title}</p>
            <p className="text-2xl font-bold">{value}</p>
            {subtitle && <p className="text-xs text-muted-foreground">{subtitle}</p>}
          </div>
          <div className={`h-3 w-3 rounded-full ${statusColor}`} />
        </div>
      </CardContent>
    </Card>
  )
}

/* ══════════════════════════════════════════════════════════════════════
   Live Mode Indicator (Q7: 🟢 cloud / 🟡 fallback / 🔴 local)
   ══════════════════════════════════════════════════════════════════════ */

function computeModeIndicator(
  state: ProviderCurrentState | undefined,
) {
  const mode = state?.mode ?? 'local_first_escalate'
  const tier = state?.current_tier ?? null
  const escalated = state?.escalation_count_24h ?? 0
  const passRate = state?.local_pass_rate_24h ?? 0

  if (mode === 'local_only') {
    return {
      key: 'local_only',
      dotClass: 'text-red-500',
      title: 'Local only',
      subtitle: 'Forced local-only — cloud providers disabled',
    }
  }
  if (mode === 'local_first_escalate') {
    if (tier === 'tier_4') {
      return {
        key: 'local_first',
        dotClass: 'text-green-500',
        title: 'Local-first',
        subtitle: `Local passing verification (${Math.round(passRate * 100)}% pass rate, ${escalated} escalated today)`,
      }
    }
    return {
      key: 'local_escalated',
      dotClass: 'text-yellow-500',
      title: 'Local → Cloud',
      subtitle: 'Local failed verification — escalated to cloud',
    }
  }
  if (tier === 'tier_4') {
    return {
      key: 'fallback',
      dotClass: 'text-yellow-500',
      title: 'Fallback',
      subtitle: 'Running on local Ollama fallback (Tier 4)',
    }
  }
  if (mode === 'pause_on_cloud_fail' && state?.switch_reason?.includes('paused')) {
    return {
      key: 'paused',
      dotClass: 'text-red-500',
      title: 'Paused',
      subtitle: 'Job paused — waiting for cloud to recover',
    }
  }
  return {
    key: 'cloud',
    dotClass: 'text-green-500',
    title: 'Cloud',
    subtitle: 'Routing through cloud providers (Tier 1-3)',
  }
}

export default function DashboardPage() {
  const [metrics, setMetrics] = useState<any>(null)
  const [errors, setErrors] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [providerState, setProviderState] = useState<ProviderCurrentState | undefined>(undefined)
  const [providerHealth, setProviderHealth] = useState<ProviderHealth[]>([])
  const [pendingJobs, setPendingJobs] = useState<any[]>([])

  const fetchData = useCallback(async () => {
    try {
      const [metricsResp, errorsResp] = await Promise.all([
        apiClient.get('/metrics/summary'),
        apiClient.get('/errors?limit=10'),
      ])
      setMetrics(metricsResp.data)
      setErrors(errorsResp.data)
    } catch (e) {
      console.error('Dashboard fetch failed', e)
    } finally {
      setLoading(false)
    }
  }, [])

  const fetchProviderState = useCallback(async () => {
    try {
      const state = await providersApi.currentState()
      setProviderState(state)
    } catch {
      setProviderState(undefined)
    }
  }, [])

  const fetchProviderHealth = useCallback(async () => {
    try {
      const health = await providersApi.health()
      setProviderHealth(health)
    } catch {
      setProviderHealth([])
    }
  }, [])

  const fetchPendingJobs = useCallback(async () => {
    try {
      const jobs = await apiClient.get<any[]>('/jobs/pending')
      setPendingJobs(Array.isArray(jobs.data) ? jobs.data : [])
    } catch {
      setPendingJobs([])
    }
  }, [])

  // Poll every 30s when tab is visible; pauses when hidden (low-end device friendly)
  useVisiblePolling(fetchData, 30000, { enabled: true })
  useVisiblePolling(fetchProviderState, 15000, { enabled: true })
  useVisiblePolling(fetchProviderHealth, 30000, { enabled: true })
  useVisiblePolling(fetchPendingJobs, 30000, { enabled: true })

  useEffect(() => {
    fetchData()
    fetchProviderState()
    fetchProviderHealth()
    fetchPendingJobs()
  }, [fetchData, fetchProviderState, fetchProviderHealth, fetchPendingJobs])

  const indicator = computeModeIndicator(providerState)

  if (loading) {
    return (
      <AppShell>
        <div className="flex-1 p-6 flex items-center justify-center">
          <div className="flex flex-col items-center gap-4">
            <div className="h-8 w-8 animate-spin rounded-full border-4 border-border border-t-primary" />
            <p className="text-muted-foreground">Loading dashboard...</p>
          </div>
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      <div className="flex-1 p-6">
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-bold tracking-tight">Dashboard</h1>
            <Badge variant="secondary">Verbose metrics + error capture</Badge>
          </div>
          <div className="flex items-center gap-3 border-l border-muted pl-4">
            <span
              className={`inline-block h-3 w-3 rounded-full ${indicator.dotClass}`}
              data-testid={`mode-dot-${indicator.key}`}
            />
            <div className="text-right hidden sm:block">
              <p className="text-sm font-medium">{indicator.title}</p>
              <p className="text-xs text-muted-foreground">{indicator.subtitle}</p>
            </div>
          </div>
        </div>

        {/* Dead-letter notification */}
        {pendingJobs.some((j: any) => j.status === 'dead_letter_cloud_unavailable') && (
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" />
            <AlertTitle className="text-destructive">Paused jobs exhausted retries</AlertTitle>
            <AlertDescription className="text-destructive">
              {pendingJobs.filter((j: any) => j.status === 'dead_letter_cloud_unavailable').length} job(s) have exhausted all {MAX_RETRIES} auto-resume attempts. Check the Paused Jobs panel below and retry manually when cloud providers are available.
            </AlertDescription>
          </Alert>
        )}
        <Card>
          <CardHeader>
            <CardTitle>System Health</CardTitle>
          </CardHeader>
          <CardContent className="p-4">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <MetricCard title="Backend API" value="Online" status="healthy" />
              <MetricCard title="SurrealDB" value="Online" status="healthy" />
              <MetricCard title="Ollama" value="Online" status="healthy" />
            </div>
          </CardContent>
        </Card>

        {/* Providers */}
        <Card>
          <CardHeader>
            <CardTitle>AI Providers</CardTitle>
          </CardHeader>
          <CardContent className="p-4">
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {providerHealth.map((p: ProviderHealth) => (
                <div key={p.provider_id} className="flex items-center justify-between p-2 border rounded bg-muted/50">
                  <div>
                    <p className="text-xs font-medium">{p.provider_id}</p>
                    <p className="text-xs text-muted-foreground">
                      {p.credentials_configured ? 'Configured' : 'Not configured'}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <span
                      className={`inline-block h-3 w-3 rounded-full ${
                        p.available ? 'bg-green-500' : p.credentials_configured ? 'bg-yellow-500' : 'bg-red-500'
                      }`}
                    />
                    <Badge
                      variant={p.available ? 'secondary' : 'outline'}
                      className="text-xs"
                    >
                      {p.available ? 'Reachable' : 'Unreachable'}
                    </Badge>
                  </div>
                </div>
              ))}
              {providerHealth.length === 0 && (
                <p className="text-muted-foreground text-sm">No provider health data.</p>
              )}
            </div>
          </CardContent>
        </Card>

        {/* Study Queue */}
        <Card>
          <CardHeader>
            <CardTitle>Study Queue</CardTitle>
          </CardHeader>
          <CardContent className="p-4">
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
              <MetricCard title="Cards Due" value={metrics?.due_count ?? 0} />
              <MetricCard title="Cards Graded Today" value={metrics?.reviews_today ?? 0} />
              <MetricCard title="Lapses (7d)" value={metrics?.lapses_7d ?? 0} />
              <MetricCard title="Focus Minutes (7d)" value={metrics?.focus_minutes_7d ?? 0} />
            </div>
          </CardContent>
        </Card>

        {/* Paused Jobs */}
        <Card>
          <CardHeader className="flex items-center justify-between">
            <CardTitle>Paused Jobs</CardTitle>
            <Badge
              variant={pendingJobs.some((j: any) => j.status === 'dead_letter_cloud_unavailable') ? 'destructive' : 'secondary'}
            >
              {pendingJobs.length} paused
            </Badge>
          </CardHeader>
          <CardContent className="p-4">
            {pendingJobs.length === 0 ? (
              <p className="text-muted-foreground text-sm">No paused jobs.</p>
            ) : (
              <div className="space-y-2">
                {pendingJobs.map((job: any) => (
                  <div key={job.job_id} className="p-2 border rounded bg-muted/50">
                    <div className="flex items-center justify-between mb-1">
                      <span className="font-mono text-xs">{job.job_id}</span>
                      <Badge
                        variant={
                          job.status === 'dead_letter_cloud_unavailable'
                            ? 'destructive'
                            : 'secondary'
                        }
                      >
                        {job.status.replace('_', ' ')}
                      </Badge>
                    </div>
                    <p className="text-xs text-muted-foreground">
                      Source: {job.source_id ?? '—'} · Retries: {job.retry_count}/{MAX_RETRIES}
                    </p>
                    {job.next_retry_at && (
                      <p className="text-xs text-muted-foreground">
                        Next retry: {new Date(job.next_retry_at).toLocaleTimeString()}
                      </p>
                    )}
                    {job.error && (
                      <p className="text-xs text-destructive truncate">{job.error}</p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Recent Errors */}
        <Card>
          <CardHeader className="flex items-center justify-between">
            <CardTitle>Recent Errors</CardTitle>
          </CardHeader>
          <CardContent className="p-4">
            {errors.length === 0 ? (
              <p className="text-muted-foreground text-sm">No errors captured.</p>
            ) : (
              <div className="space-y-2">
                {errors.map((err: any) => (
                  <Link key={err.fingerprint} href={`/dashboard/errors/${err.fingerprint}`}>
                    <div className="p-3 border rounded bg-card text-sm cursor-pointer hover:bg-accent/50 transition-colors">
                    <div className="flex items-center justify-between mb-1">
                      <span className="font-mono text-xs text-muted-foreground">{err.exception_type}</span>
                      <Badge variant="destructive">{err.severity}</Badge>
                    </div>
                    <p className="text-xs text-muted-foreground truncate">{err.exception_message}</p>
                    <p className="text-xs text-muted-foreground">{err.endpoint}</p>
                    <p className="text-xs text-muted-foreground">Count: {err.count} · Last: {err.last_seen_at}</p>
                  </div>
                  </Link>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </AppShell>
  )
}
