'use client'

import { useRouter, useParams } from 'next/navigation'
import { useCallback } from 'react'
import { Button } from '@/components/ui/button'
import { ArrowLeft } from 'lucide-react'
import { AppShell } from '@/components/layout/AppShell'
import { useSourceChat } from '@/lib/hooks/use-source-chat'
import { ChatPanel } from '@/components/sources/ChatPanel'
import { useNavigation } from '@/lib/hooks/use-navigation'
import { SourceDetailContent } from '@/components/sources/SourceDetailContent'
import { useTranslation } from '@/lib/hooks/use-translation'

export default function SourceDetailPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const params = useParams()
  const sourceId = params?.id ? decodeURIComponent(params.id as string) : ''
  const navigation = useNavigation()

  // Initialize source chat
  const chat = useSourceChat(sourceId)

  const handleBack = useCallback(() => {
    const returnPath = navigation.getReturnPath()
    router.push(returnPath)
    navigation.clearReturnTo()
  }, [navigation, router])

  return (
    <AppShell>
      <div className="flex-1 p-6">
        <div className="flex items-center justify-between mb-6">
          <div>
            <h1 className="font-display text-2xl font-bold tracking-tight">
              {t('sources.detailsTitle')}
            </h1>
            <p className="text-muted-foreground">
              {t('sources.detailsDesc')}
            </p>
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={handleBack}
            className="mb-4"
          >
            <ArrowLeft className="mr-2 h-4 w-4" />
            {navigation.getReturnLabel()}
          </Button>
        </div>

        <div className="grid gap-6 lg:grid-cols-[2fr_1fr] overflow-hidden">
          <div className="overflow-y-auto px-4 pb-6">
            <SourceDetailContent
              sourceId={sourceId}
              showChatButton={false}
              onClose={handleBack}
            />
          </div>

          <div className="overflow-y-auto px-4 pb-6">
            <ChatPanel
              messages={chat.messages}
              isStreaming={chat.isStreaming}
              contextIndicators={chat.contextIndicators}
              onSendMessage={async (message: string, model?: string, historySince?: string, attachments?: File[]) => {
                await chat.sendMessage(message, model, historySince, attachments)
              }}
              modelOverride={chat.currentSession?.model_override}
              onModelChange={(model) => {
                if (chat.currentSessionId) {
                  chat.updateSession(chat.currentSessionId, { model_override: model })
                }
              }}
              sessions={chat.sessions}
              currentSessionId={chat.currentSessionId}
              onCreateSession={(title) => chat.createSession({ title })}
              onSelectSession={chat.switchSession}
              onUpdateSession={(sessionId, title) => chat.updateSession(sessionId, { title })}
              onDeleteSession={chat.deleteSession}
              loadingSessions={chat.loadingSessions}
              historySelection={chat.historySelection}
              fallbackNotification={null}
              cloudExhausted={false}
              localFallbackUsed={false}
              switchToCloudSuggested={false}
              onFallbackAction={() => {}}
            />
          </div>
        </div>
      </div>
    </AppShell>
  )
}
