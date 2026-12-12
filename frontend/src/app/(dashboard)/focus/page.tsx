'use client'

import { useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { FocusTimer } from '@/components/focus/FocusTimer'
import { FocusModeBanner } from '@/components/focus/FocusModeBanner'
import { Button } from '@/components/ui/button'
import { useTranslation } from '@/lib/hooks/use-translation'
import { useFocusModeStore } from '@/lib/stores/focus-mode'

export default function FocusPage() {
  const { t } = useTranslation()
  const { active, activate, deactivate, reason, startedAt } = useFocusModeStore()

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div className="flex items-center justify-between">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {t('focus.title')}
              </h1>
              <p className="text-muted-foreground">{t('focus.desc')}</p>
            </div>
            <Button
              onClick={active ? deactivate : () => activate(t('focus.modeReason'))}
              variant={active ? 'destructive' : 'default'}
              className="px-4 py-2 text-sm font-medium"
            >
              {active ? t('focus.exitFocusMode') : t('focus.enterFocusMode')}
            </Button>
          </div>

          {active && (
            <FocusModeBanner reason={reason} startedAt={startedAt} onExit={deactivate} />
          )}

          <FocusTimer />
        </div>
      </div>
    </AppShell>
  )
}
