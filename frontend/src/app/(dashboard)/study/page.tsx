'use client'

import { useCallback, useEffect, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { useTranslation } from '@/lib/hooks/use-translation'
import { studyApi, type StudyDashboard } from '@/lib/api/study'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import {
  Activity,
  Clock,
  Flame,
  Timer,
} from 'lucide-react'

export default function StudyPage() {
  const { t } = useTranslation()
  const [data, setData] = useState<StudyDashboard | null>(null)
  const [loading, setLoading] = useState(true)

  const fetchDashboard = useCallback(async () => {
    setLoading(true)
    try {
      const dashboard = await studyApi.dashboard()
      setData(dashboard)
    } catch {
      // Dashboard is best-effort; show empty state on failure
      setData({
        due: 0,
        new: 0,
        reviewed_today: 0,
        streak_days: 0,
      })
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchDashboard()
  }, [fetchDashboard])

  if (loading && !data) {
    return (
      <AppShell>
        <div className="flex items-center justify-center min-h-[60vh]">
          <LoadingSpinner size="lg" />
        </div>
      </AppShell>
    )
  }

  const d = data ?? { due: 0, new: 0, reviewed_today: 0, streak_days: 0 }

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div>
            <h1 className="font-display text-2xl font-bold tracking-tight">
              {t('study.title')}
            </h1>
            <p className="text-muted-foreground mt-1">{t('study.desc')}</p>
          </div>

          {/* Dashboard stat cards */}
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
            <StatCard
              title={t('study.dueToday')}
              value={d.due}
              icon={<Activity className="h-5 w-5" />}
              variant="destructive"
            />
            <StatCard
              title={t('study.newCards')}
              value={d.new}
              icon={<Timer className="h-5 w-5" />}
              variant="default"
            />
            <StatCard
              title={t('study.reviewedToday')}
              value={d.reviewed_today}
              icon={<Clock className="h-5 w-5" />}
              variant="outline"
            />
            <StatCard
              title={t('study.streakDays')}
              value={d.streak_days}
              icon={<Flame className="h-5 w-5" />}
              variant="secondary"
            />
          </div>

          {/* Quick actions */}
          <div className="space-y-4">
            <Card>
              <CardHeader>
                <CardTitle>{t('study.quickActions')}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2">
                <Button
                  onClick={() => {
                    // Navigate to review queue
                  }}
                  className="w-full justify-start"
                >
                  <Activity className="h-4 w-4 mr-2" />
                  {t('study.reviewDue')}
                </Button>
                <Button
                  onClick={() => {
                    // Generate new cards
                  }}
                  className="w-full justify-start"
                >
                  <Timer className="h-4 w-4 mr-2" />
                  {t('study.startNew')}
                </Button>
              </CardContent>
            </Card>
          </div>
        </div>
      </div>
    </AppShell>
  )
}

function StatCard({
  title,
  value,
  icon,
  variant,
}: {
  title: string
  value: number
  icon: React.ReactNode
  variant: 'default' | 'secondary' | 'destructive' | 'outline'
}) {
  return (
    <Card>
      <CardContent className="space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <p className="text-sm text-muted-foreground">{title}</p>
            <p className="text-2xl font-bold">{value}</p>
          </div>
          <div className="p-2 rounded-lg bg-muted/50">
            {icon}
          </div>
        </div>
      </CardContent>
    </Card>
  )
}
