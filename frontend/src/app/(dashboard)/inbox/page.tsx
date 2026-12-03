'use client'

import { useCallback, useMemo, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Label } from '@/components/ui/label'
import { Separator } from '@/components/ui/separator'
import {
  Mail,
  Rss,
  Bookmark,
  RefreshCw,
  Plus,
  Link,
  ExternalLink,
  CheckCircle2,
  Archive,
  Check,
  Loader2,
  Send,
} from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import {
  useInboxItems,
  useUpdateInboxStatus,
  usePromoteInboxItem,
  useSyncGmail,
  useSyncRssFeed,
  INBOX_QUERY_KEYS,
} from '@/lib/hooks/use-inbox'
import {
  InboxItem,
  InboxChannel,
  InboxStatus,
  channelLabel,
  statusLabel,
  channelIcon,
} from '@/lib/types/inbox'
import { useQueryClient } from '@tanstack/react-query'
import { notebooksApi } from '@/lib/api/notebooks'
import { NotebookResponse } from '@/lib/types/api'

type ChannelFilter = 'all' | 'email' | 'rss' | 'bookmark'
type StatusFilter = 'all' | 'unread' | 'triaged' | 'promoted' | 'archived'

const CHANNEL_FILTERS: { value: ChannelFilter; labelKey: string; icon: React.ElementType }[] = [
  { value: 'all', labelKey: 'inbox.channelAll', icon: Mail },
  { value: 'email', labelKey: 'inbox.channelEmail', icon: Mail },
  { value: 'rss', labelKey: 'inbox.channelRss', icon: Rss },
  { value: 'bookmark', labelKey: 'inbox.channelBookmark', icon: Bookmark },
]

const STATUS_FILTERS: { value: StatusFilter; labelKey: string }[] = [
  { value: 'all', labelKey: 'inbox.statusAll' },
  { value: 'unread', labelKey: 'inbox.statusUnread' },
  { value: 'triaged', labelKey: 'inbox.statusTriaged' },
  { value: 'promoted', labelKey: 'inbox.statusPromoted' },
  { value: 'archived', labelKey: 'inbox.statusArchived' },
]

const CHANNEL_ICONS: Record<InboxChannel, React.ElementType> = {
  email: Mail,
  rss: Rss,
  bookmark: Bookmark,
  manual: Plus,
}

export default function InboxPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()

  const [channelFilter, setChannelFilter] = useState<ChannelFilter>('all')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [rssUrl, setRssUrl] = useState('')

  const channel = channelFilter === 'all' ? undefined : channelFilter
  const status = statusFilter === 'all' ? undefined : statusFilter

  const { data: items = [], isLoading, refetch } = useInboxItems({
    channel,
    status,
    limit: 50,
  })
  const updateStatus = useUpdateInboxStatus()
  const promoteItem = usePromoteInboxItem()
  const syncGmail = useSyncGmail()
  const syncRss = useSyncRssFeed()

  // ── Promotion dialog state ──
  const [promotionOpen, setPromotionOpen] = useState(false)
  const [promotingItem, setPromotingItem] = useState<InboxItem | null>(null)
  const [notebooks, setNotebooks] = useState<NotebookResponse[]>([])
  const [notebooksLoading, setNotebooksLoading] = useState(false)
  const [selectedNotebookId, setSelectedNotebookId] = useState<string>('')

  const loadNotebooks = useCallback(async () => {
    setNotebooksLoading(true)
    try {
      const data = await notebooksApi.list()
      setNotebooks(data)
    } catch {
      setNotebooks([])
    } finally {
      setNotebooksLoading(false)
    }
  }, [])

  const openPromotion = (item: InboxItem) => {
    setPromotingItem(item)
    setSelectedNotebookId('')
    setPromotionOpen(true)
  }

  const handlePromote = async () => {
    if (!promotingItem) return
    try {
      await promoteItem.mutateAsync({
        id: promotingItem.id,
        notebookId: selectedNotebookId || undefined,
      })
      setPromotionOpen(false)
      setPromotingItem(null)
      queryClient.invalidateQueries({ queryKey: INBOX_QUERY_KEYS.items() })
      refetch()
    } catch {
      // Error toast handled by the mutation
    }
  }

  const handleStatusChange = async (item: InboxItem, nextStatus: InboxStatus) => {
    try {
      await updateStatus.mutateAsync({ id: item.id, status: nextStatus })
      refetch()
    } catch {
      // Error toast handled by the mutation
    }
  }

  const handleSyncGmail = async () => {
    await syncGmail.mutateAsync()
    refetch()
  }

  const handleSyncRss = async () => {
    if (!rssUrl.trim()) return
    await syncRss.mutateAsync(rssUrl.trim())
    setRssUrl('')
    refetch()
  }

  const filteredItems = useMemo(() => {
    return items.filter((item) => {
      if (channel && item.channel !== channel) return false
      if (status && item.status !== status) return false
      return true
    })
  }, [items, channel, status])

  if (isLoading) {
    return (
      <AppShell>
        <div className="flex-1 p-6">
          <div className="flex items-center justify-center py-20">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground mr-2" />
            <span className="text-sm text-muted-foreground">{t('common.loading')}</span>
          </div>
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6">
          <div className="flex items-center justify-between">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {t('inbox.title')}
              </h1>
              <p className="text-muted-foreground">{t('inbox.desc')}</p>
            </div>
            <Button variant="outline" size="sm" onClick={() => refetch()}>
              <RefreshCw className="h-4 w-4" />
            </Button>
          </div>

          {/* Channel & triage filters */}
          <Card>
            <CardHeader className="p-4">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                <div className="flex flex-wrap gap-2">
                  <Tabs defaultValue="all" onValueChange={(v) => setChannelFilter(v as ChannelFilter)}>
                    <TabsList className="grid w-full grid-cols-1 sm:grid-cols-auto">
                      {CHANNEL_FILTERS.map((filter) => (
                        <TabsTrigger key={filter.value} value={filter.value}>
                          <filter.icon className="mr-2 h-3 w-3" />
                          {t(filter.labelKey)}
                        </TabsTrigger>
                      ))}
                    </TabsList>
                  </Tabs>
                </div>
                <div className="flex flex-wrap gap-2">
                  {STATUS_FILTERS.map((filter) => (
                    <Button
                      key={filter.value}
                      onClick={() => setStatusFilter(filter.value)}
                      variant={
                        statusFilter === filter.value ? 'default' : 'outline'
                      }
                      size="sm"
                    >
                      {t(filter.labelKey)}
                    </Button>
                  ))}
                </div>
              </div>
            </CardHeader>
          </Card>

          {/* Quick sync actions */}
          <Card className="border-t-2 border-t-fern">
            <CardHeader className="flex flex-row items-center space-between p-4">
              <CardTitle className="text-sm font-medium">{t('inbox.syncGmail')}</CardTitle>
              <CardDescription className="text-xs">
                {t('inbox.syncRss')}
              </CardDescription>
            </CardHeader>
            <CardContent className="p-4 space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <Button
                  onClick={handleSyncGmail}
                  disabled={syncGmail.isPending}
                  className="w-full"
                >
                  {syncGmail.isPending ? (
                    <>
                      <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                      {t('common.syncing')}
                    </>
                  ) : (
                    <>
                      <Mail className="mr-2 h-4 w-4" />
                      {t('inbox.syncGmail')}
                    </>
                  )}
                </Button>
                <div className="flex items-center gap-2 w-full">
                  <Input
                    value={rssUrl}
                    onChange={(e) => setRssUrl(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        void handleSyncRss()
                      }
                    }}
                    placeholder={t('inbox.rssUrlPlaceholder')}
                    disabled={syncRss.isPending}
                  />
                  <Button
                    onClick={handleSyncRss}
                    disabled={syncRss.isPending || !rssUrl.trim()}
                  >
                    {syncRss.isPending ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <Send className="h-4 w-4" />
                    )}
                  </Button>
                </div>
              </div>
              <p className="text-xs text-muted-foreground">
                {t('inbox.desc')}
              </p>
            </CardContent>
          </Card>

          {/* Inbox items */}
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {filteredItems.length === 0 ? (
              <div className="col-span-full flex flex-col items-center justify-center py-16 text-center">
                <div className="flex flex-col items-center justify-center py-8 text-center">
                  <p className="text-sm text-muted-foreground">{t('inbox.noItems')}</p>
                  <p className="text-xs text-muted-foreground mt-2">
                    {t('inbox.noItemsDesc')}
                  </p>
                </div>
              </div>
            ) : (
              filteredItems.map((item) => (
                <InboxCard
                  key={item.id}
                  item={item}
                  onPromote={openPromotion}
                  onStatusChange={handleStatusChange}
                  t={t}
                />
              ))
            )}
          </div>

          {/* Promotion dialog */}
          <Dialog open={promotionOpen} onOpenChange={(open) => {
            if (!open) {
              setPromotionOpen(false)
              setPromotingItem(null)
              setSelectedNotebookId('')
            } else {
              void loadNotebooks()
            }
          }}>
            <DialogContent className="sm:max-w-[480px]">
              <DialogHeader>
                <DialogTitle>{t('inbox.promoteToSource')}</DialogTitle>
                <DialogDescription>{t('inbox.promoteDesc')}</DialogDescription>
              </DialogHeader>
              <div className="space-y-4 p-4">
                <div>
                  <Label>{t('common.notebook')}</Label>
                  <Select
                    value={selectedNotebookId}
                    onValueChange={setSelectedNotebookId}
                    disabled={notebooksLoading}
                  >
                    <SelectTrigger>
                      <SelectValue placeholder={t('common.selectNotebook')} />
                    </SelectTrigger>
                    <SelectContent>
                      {notebooksLoading ? (
                        <SelectItem disabled value="">
                          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                          {t('common.loading')}
                        </SelectItem>
                      ) : notebooks.length === 0 ? (
                        <SelectItem disabled value="">{t('common.noNotebooks')}</SelectItem>
                      ) : (
                        notebooks.map((nb) => (
                          <SelectItem key={nb.id} value={nb.id}>
                            {nb.name}
                          </SelectItem>
                        ))
                      )}
                    </SelectContent>
                  </Select>
                </div>
                <div className="text-xs text-muted-foreground">
                  {t('inbox.artifactsReady')}
                </div>
              </div>
              <DialogFooter>
                <Button variant="outline" onClick={() => setPromotionOpen(false)} disabled={promoteItem.isPending}>
                  {t('common.cancel')}
                </Button>
                <Button
                  onClick={handlePromote}
                  disabled={promoteItem.isPending || !promotingItem || !selectedNotebookId}
                >
                  {promoteItem.isPending ? (
                    <>
                      <Loader2 className="mr-2 h-3 w-3 animate-spin" />
                      {t('common.promoting')}
                    </>
                  ) : (
                    <>
                      <CheckCircle2 className="mr-2 h-3 w-3" />
                      {t('inbox.promoteToSource')}
                    </>
                  )}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        </div>
      </div>
    </AppShell>
  )
}

interface InboxCardProps {
  item: InboxItem
  onPromote: (item: InboxItem) => void
  onStatusChange: (item: InboxItem, status: InboxStatus) => void
  t: ReturnType<typeof useTranslation>['t']
}

function InboxCard({ item, onPromote, onStatusChange, t }: InboxCardProps) {
  const isPromoted = item.is_promoted || !!item.promoted_source_id
  const promoted = item.status === 'promoted'

  const statusBadgeVariant = (status: InboxStatus) => {
    switch (status) {
      case 'unread':
        return 'default'
      case 'triaged':
        return 'secondary'
      case 'archived':
        return 'outline'
      case 'promoted':
        return 'destructive'
    }
  }

  return (
    <Card className="border-t-2 border-t-primary hover:border-t-primary/50 transition-colors">
      <CardHeader className="flex flex-row items-center space-between p-4">
        <div className="flex items-center gap-3">
          <div className="h-8 w-8 rounded-full bg-muted flex items-center justify-center text-xs font-medium">
            {(() => {
              const Icon = CHANNEL_ICONS[item.channel]
              return <Icon className="h-4 w-4" />
            })()}
          </div>
          <div>
            <span className="font-medium text-sm">{item.title}</span>
            {item.sender_or_feed && (
              <p className="text-xs text-muted-foreground">
                {item.sender_or_feed}
              </p>
            )}
          </div>
        </div>
        <Badge variant={statusBadgeVariant(item.status)} className="text-xs">
          {statusLabel(item.status)}
        </Badge>
      </CardHeader>
      <CardContent className="p-4 space-y-3">
        {item.content && (
          <p className="text-sm text-muted-foreground line-clamp-2">
            {item.content}
          </p>
        )}
        {item.url && (
          <a
            href={item.url}
            target="_blank"
            rel="noopener noreferrer"
            className="text-xs text-primary underline underline-offset-4 hover:text-primary/80"
          >
            <Link className="mr-1 h-3 w-3" /> {t('inbox.viewSource')}
          </a>
        )}
        <div className="flex items-center justify-between pt-2">
          {isPromoted ? (
            <div className="flex items-center gap-2">
              <Badge variant="secondary" className="text-xs">
                {t('inbox.artifactsReady')}
              </Badge>
              {item.promoted_source_id && (
                <Button
                  asChild
                  size="sm"
                  variant="ghost"
                >
                  <Link href={`/sources/${item.promoted_source_id}`}>
                    <ExternalLink className="h-3 w-3" />
                    {t('inbox.viewSource')}
                  </Link>
                </Button>
              )}
            </div>
          ) : (
            <>
              <Button
                onClick={() => onStatusChange(item, 'triaged')}
                size="sm"
                disabled={promoted}
              >
                <Check className="mr-1 h-3 w-3" />
                {t('common.triage')}
              </Button>
              <Button
                onClick={() => onStatusChange(item, 'archived')}
                size="sm"
                variant="outline"
                disabled={promoted}
              >
                <Archive className="mr-1 h-3 w-3" />
                {t('common.archive')}
              </Button>
            </>
          )}
          <Button
            onClick={() => onPromote(item)}
            size="sm"
            disabled={promoted}
            className="ml-auto"
          >
            {promoted ? t('inbox.promoted') : t('inbox.promoteToSource')}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}
