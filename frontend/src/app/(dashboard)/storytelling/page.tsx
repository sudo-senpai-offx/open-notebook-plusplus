'use client'

import { AppShell } from '@/components/layout/AppShell'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { AlertTriangle } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'

export default function StorytellingPage() {
  const { t } = useTranslation()

  return (
    <AppShell>
      <div className="flex-1 p-6">
        <Alert>
          <AlertTriangle className="h-4 w-4 mr-2" />
          <AlertTitle>{t('comingSoon.title')}</AlertTitle>
          <AlertDescription>
            {t('comingSoon.storytellingDesc')}
          </AlertDescription>
        </Alert>
        <p className="mt-4 text-muted-foreground text-sm">
          {t('comingSoon.genericDesc')}
        </p>
      </div>
    </AppShell>
  )
}
