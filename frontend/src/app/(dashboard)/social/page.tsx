'use client'

import { useState } from 'react'
import Link from 'next/link'
import { AppShell } from '@/components/layout/AppShell'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { AlertTriangle, Plus, RefreshCw, Image, Video, Link as LinkIcon, ExternalLink, Download } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import { useSocialPlatforms, useSocialAccounts, useConnectAccount, useDisconnectAccount, useSyncAccount, useSocialPosts, useAddPostAsSource, useClassifyLink, SOCIAL_QUERY_KEYS } from '@/lib/hooks/use-social'
import { SocialPlatformInfo, SocialAccount, SocialPost } from '@/lib/types/social'
import { useQueryClient } from '@tanstack/react-query'
import apiClient from '@/lib/api/client'

const generateCsrfState = (): string => {
  const array = new Uint8Array(30)
  if (typeof crypto !== 'undefined' && crypto.getRandomValues) {
    crypto.getRandomValues(array)
  } else {
    for (let i = 0; i < array.length; i++) {
      array[i] = Math.floor(Math.random() * 256)
    }
  }
  return Array.from(array, b => b.toString(16).padStart(2, '0')).join('')
}

export default function SocialPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()

  const { data: platforms, isLoading: platformsLoading } = useSocialPlatforms()
  // /social stays strictly focused on social platforms (Pinterest, Instagram,
  // TikTok). Gmail triage lives under /inbox.
  const socialPlatforms = (platforms || []).filter((p) => p.id !== 'gmail')
  const [selectedPlatform, setSelectedPlatform] = useState<string>('pinterest')
  const [authDialogOpen, setAuthDialogOpen] = useState(false)
  const [csrfState, setCsrfState] = useState<string>(generateCsrfState())

  const { data: accounts, isLoading: accountsLoading } = useSocialAccounts(selectedPlatform)
  const connectAccount = useConnectAccount()
  const disconnectAccount = useDisconnectAccount()
  const syncAccount = useSyncAccount()
  const { data: posts, isLoading: postsLoading, refetch: refetchPosts } = useSocialPosts({
    platform: selectedPlatform,
    limit: 20,
  })
  const addPostAsSource = useAddPostAsSource()
  const classifyLink = useClassifyLink()

  const platformAccounts = accounts?.filter(a => a.platform === selectedPlatform) || []
  const platformInfo = socialPlatforms.find(p => p.id === selectedPlatform)

  const handleConnect = async () => {
    setCsrfState(generateCsrfState())
    setAuthDialogOpen(true)
  }

  const handleSync = async (accountId: string) => {
    await syncAccount.mutateAsync({ accountId, limit: 50 })
    refetchPosts()
  }

  const handleDisconnect = async (accountId: string) => {
    await disconnectAccount.mutateAsync(accountId)
    refetchPosts()
  }

  const handleAddAsSource = async (post: SocialPost) => {
    await addPostAsSource.mutateAsync({
      postId: post.id,
      request: {},
    })
    refetchPosts()
  }

  if (platformsLoading) {
    return (
      <AppShell>
        <div className="flex-1 p-6">
          <div className="flex items-center justify-center py-20">
            <div className="flex items-center gap-2">
              <div className="h-5 w-5 rounded-full border-2 border-primary border-t-transparent animate-spin" />
              <span className="text-sm text-muted-foreground">{t('common.loading')}</span>
            </div>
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
              <h1 className="font-display text-2xl font-bold tracking-tight">{t('social.title')}</h1>
              <p className="text-muted-foreground">{t('social.desc')}</p>
            </div>
            <Button variant="outline" size="sm" onClick={() => queryClient.invalidateQueries({ queryKey: SOCIAL_QUERY_KEYS.platforms })}>
              <RefreshCw className="h-4 w-4" />
            </Button>
          </div>

          {/* Gmail triage banner: Gmail lives under /inbox now */}
          <Alert className="border-l-2 border-l-blue">
            <AlertTriangle className="h-4 w-4" />
            <AlertTitle>{t('social.gmailMovedTitle')}</AlertTitle>
            <AlertDescription>
              {t('social.gmailMovedDesc')} <Link href="/inbox" className="font-medium underline underline-offset-4 hover:text-primary">{t('social.gmailMovedLink')}</Link>
            </AlertDescription>
          </Alert>

          {/* Platform Selector */}
          <Card className="border-t-2 border-t-primary">
            <CardHeader className="flex flex-row items-center space-between p-4">
              <CardTitle className="text-sm font-medium">{t('social.selectPlatform')}</CardTitle>
              <div className="flex gap-2">
                {socialPlatforms.map((p) => (
                  <Button
                    key={p.id}
                    variant={selectedPlatform === p.id ? 'default' : 'outline'}
                    size="sm"
                    onClick={() => setSelectedPlatform(p.id)}
                    className="flex items-center gap-2"
                  >
                    {p.id === 'pinterest' ? <Image className="h-3 w-3" /> : p.id === 'instagram' ? <Image className="h-3 w-3" /> : <Video className="h-3 w-3" />}
                    {p.display_name}
                  </Button>
                ))}
              </div>
            </CardHeader>
          </Card>

          {/* Account Connection Section */}
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Plus className="h-4 w-4" />
                {t('social.accountsTitle')}
              </CardTitle>
              <CardDescription>
                {t('social.accountsDesc', { platform: platformInfo?.display_name || selectedPlatform })}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {platformAccounts.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-8 text-center">
                  <AlertTriangle className="h-8 w-8 text-muted-foreground mb-2" />
                  <h3 className="font-medium">{t('social.noAccounts')}</h3>
                  <p className="text-sm text-muted-foreground mb-4">{t('social.noAccountsDesc')}</p>
                  <Button onClick={handleConnect}>
                    {t('social.connectAccount')}
                  </Button>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                  {platformAccounts.map((account) => (
                    <Card key={account.id} className="border-t-2 border-t-primary">
                      <CardHeader className="flex flex-row items-center space-between p-4">
                        <div className="flex items-center gap-3">
                          {account.profile_image_url ? (
                            <img src={account.profile_image_url} alt={account.platform_username} className="h-8 w-8 rounded-full" />
                          ) : (
                            <div className="h-8 w-8 rounded-full bg-muted flex items-center justify-center">
                              {account.platform_username?.charAt(0).toUpperCase() || '?'}
                            </div>
                          )}
                          <div>
                            <span className="font-medium">{account.platform_username || account.platform_user_id}</span>
                            <p className="text-xs text-muted-foreground">{account.platform}</p>
                          </div>
                        </div>
                        <Badge variant={account.is_active ? 'default' : 'secondary'}>
                          {account.is_active ? t('social.active') : t('social.inactive')}
                        </Badge>
                      </CardHeader>
                      <CardContent className="p-4 space-y-3">
                        {account.sync_error && (
                          <Alert variant="destructive">
                            <AlertTitle>{t('social.syncError')}</AlertTitle>
                            <AlertDescription>{account.sync_error}</AlertDescription>
                          </Alert>
                        )}
                        <div className="flex items-center justify-between">
                          <span className="text-xs text-muted-foreground">
                            {t('social.lastSync', { time: account.last_sync_at || t('social.never') })}
                          </span>
                          <div className="flex items-center gap-2">
                            <Button
                              onClick={() => handleSync(account.id)}
                              disabled={syncAccount.isPending}
                              size="sm"
                            >
                              {syncAccount.isPending ? t('common.syncing') : t('social.sync')}
                            </Button>
                            {account.is_active && (
                              <Button
                                onClick={() => handleDisconnect(account.id)}
                                disabled={disconnectAccount.isPending}
                                variant="destructive"
                                size="sm"
                              >
                                {disconnectAccount.isPending ? t('common.disconnecting') : t('social.disconnect')}
                              </Button>
                            )}
                          </div>
                        </div>
                      </CardContent>
                    </Card>
                  ))}
                </div>
              )}
              {!platformAccounts.some(a => a.is_active) && (
                <Button onClick={handleConnect} className="w-full">
                  {t('social.connectAccount')}
                </Button>
              )}
            </CardContent>
          </Card>

          {/* Feed Section */}
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Download className="h-4 w-4" />
                {t('social.feedTitle', { platform: platformInfo?.display_name || selectedPlatform })}
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              {postsLoading ? (
                <div className="flex items-center justify-center py-8">
                  <div className="flex items-center gap-2">
                    <div className="h-4 w-4 rounded-full border-2 border-primary border-t-transparent animate-spin" />
                    <span className="text-sm text-muted-foreground">{t('common.loading')}</span>
                  </div>
                </div>
              ) : posts && posts.length === 0 ? (
                <div className="flex items-center justify-center py-8 text-center">
                  <p className="text-sm text-muted-foreground">{t('social.noPosts')}</p>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                  {(posts || []).map((post) => (
                    <Card key={post.id} className="border-t-2 border-t-primary hover:border-t-primary/50 transition-colors">
                      <CardHeader className="flex flex-row items-center space-between p-4">
                        <div className="flex items-center gap-3">
                          <div className="h-8 w-8 rounded-full bg-muted flex items-center justify-center text-xs font-medium">
                            {post.author?.charAt(0).toUpperCase() || '?'}
                          </div>
                          <div>
                            <span className="font-medium text-sm">{post.author || t('social.unknownAuthor')}</span>
                            <p className="text-xs text-muted-foreground">
                              {post.media_type || post.platform}
                            </p>
                          </div>
                        </div>
                        {post.source_id && (
                          <Badge variant="secondary">{t('social.addedAsSource')}</Badge>
                        )}
                      </CardHeader>
                      <CardContent className="p-4 space-y-3">
                        {post.caption && (
                          <p className="text-sm font-medium line-clamp-2">{post.caption}</p>
                        )}
                        {post.content_text && (
                          <p className="text-sm text-muted-foreground line-clamp-3">{post.content_text}</p>
                        )}
                        {post.media_url && (
                          <div className="aspect-video bg-muted rounded-lg overflow-hidden">
                            <img
                              src={post.media_url}
                              alt={post.caption || 'Media'}
                              className="w-full h-full object-cover"
                            />
                          </div>
                        )}
                        <div className="flex items-center justify-between pt-2">
                          <div className="flex items-center gap-1 text-xs text-muted-foreground">
                            {(post.engagement_metrics.likes || post.engagement_metrics.repins || 0) > 0 && (
                              <span>❤ {post.engagement_metrics.likes || post.engagement_metrics.repins}</span>
                            )}
                            {(post.engagement_metrics.comments || 0) > 0 && (
                              <span>💬 {post.engagement_metrics.comments}</span>
                            )}
                          </div>
                          <Button
                            onClick={() => handleAddAsSource(post)}
                            disabled={addPostAsSource.isPending || !!post.source_id}
                            size="sm"
                          >
                            {post.source_id ? t('social.added') : t('social.addAsSource')}
                          </Button>
                        </div>
                      </CardContent>
                    </Card>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>

          {/* Link Classification Tool */}
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <LinkIcon className="h-4 w-4" />
                {t('social.linkClassifier')}
              </CardTitle>
              <CardDescription>{t('social.linkClassifierDesc')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-2">
                <Input
                  placeholder={t('social.linkPlaceholder')}
                  className="max-w-md"
                />
                <Button size="sm" onClick={() => {}}>
                  {t('social.classify')}
                </Button>
              </div>
            </CardContent>
          </Card>

          {/* OAuth2 Auth Dialog */}
          <Dialog open={authDialogOpen} onOpenChange={setAuthDialogOpen}>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>{t('social.connectAccount')}</DialogTitle>
                <DialogDescription>
                  {t('social.connectAccountDesc', { platform: platformInfo?.display_name || selectedPlatform })}
                </DialogDescription>
              </DialogHeader>
              <div className="space-y-4 p-4">
                <div className="flex flex-col gap-2">
                  <label className="text-sm font-medium text-muted-foreground">
                    {t('social.redirectUri')}
                  </label>
                  <Input
                    value="http://localhost:5055/api/social/auth/callback"
                    readOnly
                    className="max-w-md"
                  />
                </div>
                <div className="flex flex-col gap-2">
                  <label className="text-sm font-medium text-muted-foreground">
                    {t('social.csrfState')}
                  </label>
                  <Input
                    value={csrfState}
                    readOnly
                    className="max-w-md font-mono text-xs bg-muted"
                  />
                </div>
                <Button
                  onClick={async () => {
                    try {
                      const response = await apiClient.get<{ auth_url: string; platform: string }>(
                        `/social/auth/url/${selectedPlatform}`,
                        {
                          params: { redirect_uri: 'http://localhost:5055/api/social/auth/callback', state: csrfState },
                        }
                      )
                      if (response.data.auth_url) {
                        window.location.href = response.data.auth_url
                      }
                    } catch {
                      // Error handled by toast
                    }
                  }}
                >
                  {t('social.connectAccount')}
                </Button>
              </div>
            </DialogContent>
          </Dialog>
        </div>
      </div>
    </AppShell>
  )
}
