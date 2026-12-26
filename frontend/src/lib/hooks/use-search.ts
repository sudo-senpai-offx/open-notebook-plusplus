import { useMutation } from '@tanstack/react-query'
import { toast } from 'sonner'
import { useTranslation } from '@/lib/hooks/use-translation'
import { getApiErrorKey } from '@/lib/utils/error-handler'
import { searchApi } from '@/lib/api/search'
import { runPseudoMedusaCapability } from '@/lib/api/pseudomedusa-gateway'
import { SearchRequest } from '@/lib/types/search'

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
      // results but the query looks like a fetchable URL, ask the gateway to
      // convert it (web2md). Best-effort only — failures are swallowed so the
      // user never sees a toast or error for an unreachable gateway.
      if (processedResults.length === 0 && params.query) {
        try {
          const url = new URL(params.query)
          if (url.protocol === 'http:' || url.protocol === 'https:') {
            await runPseudoMedusaCapability('web2md', { url: params.query })
          }
        } catch {
          // Not a URL or gateway unavailable — degrade silently.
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
