import { useMutation } from '@tanstack/react-query'
import { toast } from 'sonner'
import { useTranslation } from '@/lib/hooks/use-translation'
import { getApiErrorKey } from '@/lib/utils/error-handler'
import { searchApi } from '@/lib/api/search'
import {
  getPseudoMedusaManifests,
  runPseudoMedusaCapability,
} from '@/lib/api/pseudomedusa-gateway'
import { SearchRequest, SearchResult } from '@/lib/types/search'

export function useSearch() {
  const { t } = useTranslation()
  return useMutation({
    mutationFn: async (params: SearchRequest) => {
      const response = await searchApi.search(params)

      // Process results to add final_score
      const processedResults = response.results.map(result => ({
        ...result,
        final_score: result.relevance ?? result.similarity ?? result.score ?? 0
      }))

      // Sort by final_score descending
      processedResults.sort((a, b) => b.final_score - a.final_score)

      // Silent PseudoMedusa enrichment fallback: when ON++ search returns no
      // results, ask the gateway for `search.web` results via the backend
      // proxy and merge them into the results with [Source N] citations.
      // Gated on manifest health — skip entirely (and silently) when the
      // gateway reports no healthy search.web provider; search.web has 0
      // providers and is dark.
      if (processedResults.length === 0 && params.query) {
        try {
          const manifests = await getPseudoMedusaManifests()
          const providers = manifests?.providers ?? []
          const hasSearchProvider = providers.some(
            (m) => m.capability === 'search.web' && m.healthy === true
          )
          if (!hasSearchProvider) {
            return { ...response, results: processedResults }
          }
          const result = await runPseudoMedusaCapability('search.web', {
            query: params.query,
          })
          const webResults: SearchResult[] = extractPseudoMedusaSearchResults(
            result?.output
          )
          const enriched: SearchResult[] = webResults.map((r, i) => ({
            id: r.id ?? `pseudomedusa-${i}`,
            title: r.title ?? 'PseudoMedusa result',
            parent_id: r.parent_id ?? '',
            created: r.created ?? new Date().toISOString(),
            updated: r.updated ?? new Date().toISOString(),
            final_score: Number.isFinite(r.final_score) ? r.final_score : 0,
            relevance: r.relevance,
            similarity: r.similarity,
            score: r.score,
            type: r.type ?? 'web',
            source_type: 'pseudomedusa',
            matches: r.matches,
          }))
          const merged = [...processedResults, ...enriched]
          merged.sort((a, b) => b.final_score - a.final_score)
          return { ...response, results: merged }
        } catch {
          // Gateway unreachable or call failed — degrade silently and return
          // the ON++ results as-is (no toast, no crash).
        }
      }

      return {
        ...response,
        results: processedResults
      }
    },
    onError: (error: Error) => {
      toast.error(t('apiErrors.searchFailed'), {
        description: t(getApiErrorKey(error.message))
      })
    }
  })
}

/**
 * Best-effort extraction of search results from a PseudoMedusa run output.
 * Accepts an array of result objects or an object with a `results` array.
 * Returns [] for anything else so callers degrade silently.
 */
function extractPseudoMedusaSearchResults(output: unknown): SearchResult[] {
  let raw: unknown[]
  if (Array.isArray(output)) {
    raw = output
  } else if (output && typeof output === 'object') {
    raw = (output as { results?: unknown[] }).results ?? []
  } else {
    raw = []
  }
  return raw
    .filter((c): c is Record<string, unknown> => typeof c === 'object' && c !== null)
    .map((c) => c as unknown as SearchResult)
}
