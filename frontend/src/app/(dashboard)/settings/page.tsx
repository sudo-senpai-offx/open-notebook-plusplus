'use client'

import { useEffect, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { SettingsForm } from './components/SettingsForm'
import { useSettings } from '@/lib/hooks/use-settings'
import { Button } from '@/components/ui/button'
import { RefreshCw, Hammer } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import { getConfig } from '@/lib/config'
import { isFeatureEnabled } from '@/lib/features'
import { ClientWasmToolsDrawer } from '@/components/settings/ClientWasmToolsDrawer'

export default function SettingsPage() {
  const { t } = useTranslation()
  const { refetch } = useSettings()
  const [features, setFeatures] = useState<Record<string, boolean> | null>(null)
  const [navLoaded, setNavLoaded] = useState(false)
  const [wasmDrawerOpen, setWasmDrawerOpen] = useState(false)

  // Load feature flags to gate the client-WASM tools drawer.
  useEffect(() => {
    getConfig()
      .then((cfg) => {
        setFeatures(cfg.features ?? null)
        setNavLoaded(true)
      })
      .catch(() => {
        setFeatures(null)
        setNavLoaded(true)
      })
  }, [])

  const wasmToolsEnabled =
    navLoaded && isFeatureEnabled('client_wasm_tools', features ?? undefined)

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6">
          <div className="max-w-4xl">
            <div className="flex items-center gap-4 mb-6">
              <h1 className="font-display text-2xl font-bold tracking-tight">{t('navigation.settings')}</h1>
              <Button variant="outline" size="sm" onClick={() => refetch()}>
                <RefreshCw className="h-4 w-4" />
              </Button>
              {wasmToolsEnabled && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setWasmDrawerOpen(true)}
                >
                  <Hammer className="h-4 w-4 mr-2" />
                  {t('settings.browserTools')}
                </Button>
              )}
            </div>

            <SettingsForm />

            {wasmToolsEnabled && (
              <ClientWasmToolsDrawer
                open={wasmDrawerOpen}
                onOpenChange={setWasmDrawerOpen}
              />
            )}
          </div>
        </div>
      </div>
    </AppShell>
  )
}
