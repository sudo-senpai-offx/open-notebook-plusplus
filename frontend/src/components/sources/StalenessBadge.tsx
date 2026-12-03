'use client'

import { Badge } from '@/components/ui/badge'
import { AlertTriangle } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'

interface StalenessBadgeProps {
  last_synced_at?: string | null
  staleness_threshold_hours?: number
  is_stale?: boolean
}

/**
 * Renders a subtle "Stale" warning badge when a synced source hasn't been
 * re-synced within its staleness window.
 *
 * A source is considered stale when ``last_synced_at`` is set and the elapsed
 * time exceeds ``staleness_threshold_hours``. Sources that have never been
 * synced (``last_synced_at`` is null) are never stale. The ``is_stale`` prop
 * (when the backend exposes it) takes precedence over client-side computation.
 */
export function StalenessBadge({
  last_synced_at,
  staleness_threshold_hours,
  is_stale,
}: StalenessBadgeProps) {
  const { t } = useTranslation()

  const stale = is_stale ?? computeStale(last_synced_at, staleness_threshold_hours)

  if (!stale) {
    return null
  }

  return (
    <Badge
      variant="destructive"
      className="flex items-center gap-1.5"
      aria-label={t('inbox.staleDesc')}
    >
      <AlertTriangle className="h-3 w-3" />
      {t('inbox.stale')}
    </Badge>
  )
}

function computeStale(
  last_synced_at?: string | null,
  threshold?: number
): boolean {
  if (!last_synced_at) {
    return false
  }
  if (!threshold || threshold <= 0) {
    return false
  }
  const last = new Date(last_synced_at).getTime()
  if (Number.isNaN(last)) {
    return false
  }
  const elapsedMs = Date.now() - last
  return elapsedMs > threshold * 3600 * 1000
}
