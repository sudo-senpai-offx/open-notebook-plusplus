'use client'

import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { useTranslation } from '@/lib/hooks/use-translation'

// TODO: Implement real per-source breakdown for today's reviews.
// Currently a stub placeholder showing "no cards due today" regardless of actual state.
// See KNOWN_ISSUES.md: /study/today is a placeholder until review-history-based analytics are wired.
export default function StudyTodayPage() {
  const { t } = useTranslation()

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div>
            <h1 className="font-display text-2xl font-bold tracking-tight">
              {t('study.todayTitle')}
            </h1>
            <p className="text-muted-foreground mt-1">
              {t('study.todayDesc')}
            </p>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>{t('study.todayCard')}</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-muted-foreground">
                {t('study.todayEmpty')}
              </p>
            </CardContent>
          </Card>
        </div>
      </div>
    </AppShell>
  )
}
