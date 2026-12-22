'use client'

import { Card, CardContent, CardHeader } from '@/components/ui/card'
import { formatPageBadge } from '@/lib/utils/source-references'
import { FileText, Lightbulb } from 'lucide-react'

interface CitationCardProps {
  citation: {
    index: number
    source_id: string | null
    source_title: string | null
    page_number: number | null | undefined
    excerpt: string | null
    unverified?: boolean
  }
}

/**
 * Seam B: per-citation metadata card.
 *
 * Renders `p. N` via `formatPageBadge()` (hidden for null/0/invalid), alongside
 * source title, type, and excerpt. Always mounted when a message has citations,
 * so it is never dead code.
 */
export function CitationCard({ citation }: CitationCardProps) {
  const badge = formatPageBadge(citation.page_number)
  const IconComponent = citation.source_id ? FileText : Lightbulb

  return (
    <Card className="border-border p-3 mb-2">
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <IconComponent className="h-3 w-3 text-muted-foreground" />
            <span className="text-sm font-medium">
              {citation.source_title || 'Untitled source'}
            </span>
          </div>
          {badge && (
            <span className="text-[10px] font-bold text-muted-foreground bg-secondary rounded px-1.5 py-0.5">
              {badge}
            </span>
          )}
        </div>
      </CardHeader>
      <CardContent>
        {citation.excerpt && (
          <p className="text-xs text-muted-foreground leading-relaxed">
            {citation.excerpt}
          </p>
        )}
      </CardContent>
    </Card>
  )
}
