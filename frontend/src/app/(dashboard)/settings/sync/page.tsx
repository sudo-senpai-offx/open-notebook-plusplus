'use client'

import { useCallback, useEffect, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useTranslation } from '@/lib/hooks/use-translation'
import { processingFlags } from '@/lib/api/settings'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { ShieldAlert } from 'lucide-react'
import { Checkbox } from '@/components/ui/checkbox'
import { toast } from 'sonner'

export default function SyncSettingsPage() {
  const { t } = useTranslation()
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)

  // Local form state (edited before save)
  const [syncDir, setSyncDir] = useState('')
  const [syncToken, setSyncToken] = useState('')
  const [syncPairedDevices, setSyncPairedDevices] = useState<string[]>([])
  const [syncAutoSync, setSyncAutoSync] = useState(false)
  const [syncUserspaceOnly, setSyncUserspaceOnly] = useState(false)
  const [syncNotebooks, setSyncNotebooks] = useState(false)
  const [syncSessions, setSyncSessions] = useState(false)
  const [syncAnalyticsEnabled, setSyncAnalyticsEnabled] = useState(false)
  const [syncConflictResolution, setSyncConflictResolution] = useState('last_write_wins')
  const [lastSyncAt, setLastSyncAt] = useState<string | null>(null)

  const fetchFlags = useCallback(async () => {
    setLoading(true)
    try {
      const f = await processingFlags.get()
      setSyncDir(f.sync_dir ?? '')
      setSyncToken(f.sync_token ?? '')
      setSyncPairedDevices(f.sync_paired_devices ?? [])
      setSyncAutoSync(f.sync_auto_sync)
      setSyncUserspaceOnly(f.sync_userspace_only)
      setSyncNotebooks(f.sync_notebooks)
      setSyncSessions(f.sync_sessions)
      setSyncAnalyticsEnabled(f.sync_analytics_enabled)
      setSyncConflictResolution(f.sync_conflict_resolution ?? 'last_write_wins')
      setLastSyncAt(f.sync_last_sync_at ?? null)
    } catch {
      // leave defaults
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchFlags()
  }, [fetchFlags])

  const handleSave = useCallback(async () => {
    setSaving(true)
    try {
      await processingFlags.update({
        sync_dir: syncDir || null,
        sync_token: syncToken || null,
        sync_paired_devices: syncPairedDevices,
        sync_auto_sync: syncAutoSync,
        sync_userspace_only: syncUserspaceOnly,
        sync_notebooks: syncNotebooks,
        sync_sessions: syncSessions,
        sync_analytics_enabled: syncAnalyticsEnabled,
        sync_conflict_resolution: syncConflictResolution,
      })
      toast.success(t('sync.saved'))
      // Refetch to reflect any server-side changes
      await fetchFlags()
    } catch {
      toast.error(t('sync.saveFailed'))
    } finally {
      setSaving(false)
    }
  }, [
    syncDir, syncToken, syncPairedDevices, syncAutoSync, syncUserspaceOnly,
    syncNotebooks, syncSessions, syncAnalyticsEnabled, syncConflictResolution,
    fetchFlags,
  ])

  const handleDeviceAdd = useCallback(() => {
    // prompt-free inline add: append empty, user types in the last input
    setSyncPairedDevices([...syncPairedDevices, ''])
  }, [syncPairedDevices])

  const handleDeviceRemove = useCallback((index: number) => {
    setSyncPairedDevices(syncPairedDevices.filter((_, i) => i !== index))
  }, [syncPairedDevices])

  const handleDeviceChange = useCallback((index: number, value: string) => {
    const next = [...syncPairedDevices]
    next[index] = value
    setSyncPairedDevices(next)
  }, [syncPairedDevices])

  if (loading) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <div className="flex flex-col items-center gap-2">
            <div className="h-8 w-8 rounded-full border-2 border-teal border-t-transparent animate-spin" />
            <span className="text-muted-foreground">{t('sync.loading')}</span>
          </div>
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div>
            <h1 className="font-display text-2xl font-bold tracking-tight">
              {t('sync.title')}
            </h1>
            <p className="text-muted-foreground mt-1">
              {t('sync.desc')}
            </p>
          </div>

          {/* Honest status banner — sync engine not yet implemented */}
          <Alert variant="destructive">
            <ShieldAlert className="h-4 w-4" />
            <AlertTitle>{t('sync.statusTitle')}</AlertTitle>
            <AlertDescription>
              {t('sync.statusDesc')}
            </AlertDescription>
          </Alert>

          {/* Sync directory */}
          <Card>
            <CardHeader>
              <CardTitle>{t('sync.syncDir')}</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="space-y-2">
                <Input
                  value={syncDir}
                  onChange={(e) => setSyncDir(e.target.value)}
                  placeholder={t('sync.syncDirPlaceholder')}
                  disabled={loading}
                  className="w-full border rounded px-3 py-2 text-sm bg-background"
                />
                <p className="text-xs text-muted-foreground">
                  {t('sync.syncDirDesc')}
                </p>
              </div>
            </CardContent>
          </Card>

          {/* Sync token */}
          <Card>
            <CardHeader>
              <CardTitle>{t('sync.syncToken')}</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="space-y-2">
                <Input
                  type="password"
                  value={syncToken}
                  onChange={(e) => setSyncToken(e.target.value)}
                  placeholder={t('sync.syncTokenPlaceholder')}
                  disabled={loading}
                  className="w-full border rounded px-3 py-2 text-sm bg-background font-mono text-xs"
                />
                <p className="text-xs text-muted-foreground">
                  {t('sync.syncTokenDesc')}
                </p>
              </div>
            </CardContent>
          </Card>

          {/* Paired devices */}
          <Card>
            <CardHeader className="flex items-center justify-between">
              <CardTitle>{t('sync.syncPairedDevices')}</CardTitle>
              <Button
                size="sm"
                onClick={handleDeviceAdd}
                disabled={loading || saving}
              >
                {t('sync.addDevice')}
              </Button>
            </CardHeader>
            <CardContent>
              <div className="space-y-2">
                {syncPairedDevices.length === 0 && (
                  <p className="text-xs text-muted-foreground">
                    {t('sync.noDevices')}
                  </p>
                )}
                {syncPairedDevices.map((device, i) => (
                  <div key={i} className="flex items-center gap-2">
                    <Input
                      value={device}
                      onChange={(e) => handleDeviceChange(i, e.target.value)}
                      placeholder={t('sync.deviceNamePlaceholder')}
                      disabled={loading || saving}
                      className="flex-1 border rounded px-3 py-2 text-sm bg-background"
                    />
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => handleDeviceRemove(i)}
                      disabled={loading || saving || syncPairedDevices.length === 1}
                    >
                      {t('sync.remove')}
                    </Button>
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>

          {/* Toggles */}
          <Card>
            <CardHeader>
              <CardTitle>{t('sync.options')}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <Label>{t('sync.syncAutoSync')}</Label>
                  <p className="text-xs text-muted-foreground">
                    {t('sync.syncAutoSyncDesc')}
                  </p>
                </div>
                <Checkbox
                  checked={syncAutoSync}
                  onCheckedChange={(checked) => setSyncAutoSync(checked === true)}
                  disabled={loading || saving}
                />
              </div>
              <div className="flex items-center justify-between">
                <div>
                  <Label>{t('sync.syncUserspaceOnly')}</Label>
                  <p className="text-xs text-muted-foreground">
                    {t('sync.syncUserspaceOnlyDesc')}
                  </p>
                </div>
                <Checkbox
                  checked={syncUserspaceOnly}
                  onCheckedChange={(checked) => setSyncUserspaceOnly(checked === true)}
                  disabled={loading || saving}
                />
              </div>
              <div className="flex items-center justify-between">
                <div>
                  <Label>{t('sync.syncNotebooks')}</Label>
                  <p className="text-xs text-muted-foreground">
                    {t('sync.syncNotebooksDesc')}
                  </p>
                </div>
                <Checkbox
                  checked={syncNotebooks}
                  onCheckedChange={(checked) => setSyncNotebooks(checked === true)}
                  disabled={loading || saving}
                />
              </div>
              <div className="flex items-center justify-between">
                <div>
                  <Label>{t('sync.syncSessions')}</Label>
                  <p className="text-xs text-muted-foreground">
                    {t('sync.syncSessionsDesc')}
                  </p>
                </div>
                <Checkbox
                  checked={syncSessions}
                  onCheckedChange={(checked) => setSyncSessions(checked === true)}
                  disabled={loading || saving}
                />
              </div>
              <div className="flex items-center justify-between">
                <div>
                  <Label>{t('sync.syncAnalyticsEnabled')}</Label>
                  <p className="text-xs text-muted-foreground">
                    {t('sync.syncAnalyticsEnabledDesc')}
                  </p>
                </div>
                <Checkbox
                  checked={syncAnalyticsEnabled}
                  onCheckedChange={(checked) => setSyncAnalyticsEnabled(checked === true)}
                  disabled={loading || saving}
                />
              </div>
            </CardContent>
          </Card>

          {/* Conflict resolution */}
          <Card>
            <CardHeader>
              <CardTitle>{t('sync.syncConflictResolution')}</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="space-y-3">
                <Label>{t('sync.syncConflictResolutionDesc')}</Label>
                <select
                  value={syncConflictResolution}
                  onChange={(e) => setSyncConflictResolution(e.target.value)}
                  disabled={loading || saving}
                  className="w-full border rounded px-3 py-2 text-sm bg-background"
                >
                  <option value="last_write_wins">{t('sync.conflictLastWriteWins')}</option>
                  <option value="remote_wins">{t('sync.conflictRemoteWins')}</option>
                  <option value="local_wins">{t('sync.conflictLocalWins')}</option>
                </select>
              </div>
            </CardContent>
          </Card>

          {/* Last sync */}
          <Card>
            <CardHeader>
              <CardTitle>{t('sync.lastSync')}</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">
                  {t('sync.lastSyncAt')}
                </span>
                <span className="font-mono text-sm">
                  {lastSyncAt ? new Date(lastSyncAt).toLocaleString() : t('sync.neverSynced')}
                </span>
              </div>
            </CardContent>
          </Card>

          {/* Save button */}
          <div className="flex justify-end">
            <Button
              onClick={handleSave}
              disabled={saving || loading}
            >
              {saving ? t('sync.saving') : t('sync.save')}
            </Button>
          </div>
        </div>
      </div>
    </AppShell>
  )
}
