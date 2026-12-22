'use client'

import { memo, useCallback, useState, useRef, useEffect, useId } from 'react'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from '@/components/ui/dialog'
import {
  Bot,
  User,
  Send,
  Loader2,
  FileText,
  Lightbulb,
  StickyNote,
  Clock,
  Paperclip,
  Upload,
  ExternalLink,
  Edit,
  RotateCw,
  Scroll,
  AlertTriangle,
  AlertCircle,
} from 'lucide-react'
import { MarkdownRenderer } from '@/components/ui/markdown-renderer'
import {
  SourceChatMessage,
  SourceChatContextIndicator,
  BaseChatSession,
  HistorySelection,
} from '@/lib/types/api'
import { ModelSelector } from './ModelSelector'
import { ContextIndicator } from '@/components/common/ContextIndicator'
import { SessionManager } from '@/components/sources/SessionManager'
import { MessageActions } from '@/components/sources/MessageActions'
import { convertReferencesToCompactMarkdown, createCompactReferenceLinkComponent } from '@/lib/utils/source-references'
import { CitationCard } from './CitationCard'
import { useModalManager } from '@/lib/hooks/use-modal-manager'
import { toast } from 'sonner'
import { useTranslation } from '@/lib/hooks/use-translation'
import { chatApi } from '@/lib/api/settings'

interface NotebookContextStats {
  sourcesInsights: number
  sourcesFull: number
  notesCount: number
  tokenCount?: number
  charCount?: number
}

type HistoryRange = 'all' | '24h' | '7d'

// Approximate token count: ~4 chars per token (rule of thumb for English/mixed text)
function countTokens(text: string): number {
  if (!text) return 0
  return Math.ceil(text.length / 4)
}

interface ChatPanelProps {
  messages: SourceChatMessage[]
  isStreaming: boolean
  contextIndicators: SourceChatContextIndicator | null
  onSendMessage: (message: string, modelOverride?: string, historySince?: string, attachments?: File[]) => void
  modelOverride?: string
  onModelChange?: (model?: string) => void
  historySelection?: HistorySelection | null
  // Session management props
  sessions?: BaseChatSession[]
  currentSessionId?: string | null
  onCreateSession?: (title: string) => void
  onSelectSession?: (sessionId: string) => void
  onDeleteSession?: (sessionId: string) => void
  onUpdateSession?: (sessionId: string, title: string) => void
  loadingSessions?: boolean
  // Generic props for reusability
  title?: string
  contextType?: 'source' | 'notebook'
  // Notebook context stats (for notebook chat)
  notebookContextStats?: NotebookContextStats
  // Notebook ID for saving notes
  notebookId?: string
  // Callback when messages change due to edit (parent refreshes its list)
  onMessagesChanged?: () => void
  // Fallback notification props
  fallbackNotification?: {
    type: string
    message: string
    actions: string[]
  } | null
  cloudExhausted?: boolean
  localFallbackUsed?: boolean
  switchToCloudSuggested?: boolean
  onFallbackAction?: (action: string) => void
}


// Fallback notification banner — non-blocking, user-choice driven
function FallbackNotification({
  notification,
  cloudExhausted,
  localFallbackUsed,
  switchToCloudSuggested,
  onAction,
}: {
  notification: { type: string; message: string; actions: string[] } | null
  cloudExhausted: boolean
  localFallbackUsed: boolean
  switchToCloudSuggested: boolean
  onAction: (action: string) => void
}) {
  const { t } = useTranslation()
  if (!notification && !cloudExhausted && !localFallbackUsed) return null

  const isLocalFallback = notification?.type === 'local_fallback' || localFallbackUsed
  const isAllUnavailable = notification?.type === 'all_providers_unavailable' || cloudExhausted

  return (
    <div className="mb-4 rounded-lg border p-3 animate-in fade-in slide-in-from-top-2 duration-300">
      {isLocalFallback && (
        <div className="flex items-start gap-3 bg-blue-50 border-blue-200 p-3 rounded-lg text-sm">
          <AlertTriangle className="h-4 w-4 text-blue-600 mt-0.5 flex-shrink-0" />
          <div>
            <p className="font-medium text-blue-800">{notification?.message || t('chat.fallbackLocalTitle')}</p>
            <div className="mt-2 flex flex-wrap gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => onAction('continue_local')}
              >
                {t('chat.fallbackContinueLocal')}
              </Button>
              {switchToCloudSuggested && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => onAction('reconnect_cloud')}
                >
                  {t('chat.fallbackReconnectCloud')}
                </Button>
              )}
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onAction('open_settings')}
              >
                {t('chat.fallbackOpenSettings')}
              </Button>
            </div>
          </div>
        </div>
      )}
      {isAllUnavailable && !isLocalFallback && (
        <div className="flex items-start gap-3 bg-destructive/10 border-destructive/20 p-3 rounded-lg text-sm">
          <AlertCircle className="h-4 w-4 text-destructive mt-0.5 flex-shrink-0" />
          <div>
            <p className="font-medium text-destructive">
              {notification?.message || t('chat.fallbackAllUnavailableTitle')}
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => onAction('enable_local')}
              >
                {t('chat.fallbackEnableLocal')}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onAction('open_settings')}
              >
                {t('chat.fallbackOpenSettings')}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export function ChatPanel({
  messages,
  isStreaming,
  contextIndicators,
  onSendMessage,
  modelOverride,
  onModelChange,
  sessions = [],
  currentSessionId,
  onCreateSession,
  onSelectSession,
  onDeleteSession,
  onUpdateSession,
  loadingSessions = false,
  title,
  contextType = 'source',
  notebookContextStats,
  notebookId,
  onMessagesChanged,
  historySelection = null,
  fallbackNotification = null,
  cloudExhausted = false,
  localFallbackUsed = false,
  switchToCloudSuggested = false,
  onFallbackAction = () => {}
}: ChatPanelProps) {
  const { t } = useTranslation()
  const [sessionManagerOpen, setSessionManagerOpen] = useState(false)
  const [editingMessageId, setEditingMessageId] = useState<string | null>(null)
  const [editContent, setEditContent] = useState('')
  const [editDialogOpen, setEditDialogOpen] = useState(false)
  const [editLoading, setEditLoading] = useState(false)
  const [showScrollToBottom, setShowScrollToBottom] = useState(false)

  // Which slice of the conversation the next turn sends. Undefined means
  // the whole history up to the context budget; the shorthands narrow it
  // to a timeframe and travel as history_since on the send.
  const [historyRange, setHistoryRange] = useState<HistoryRange>('all')
  const historySince = historyRange === 'all' ? undefined : historyRange
  const scrollAreaRef = useRef<HTMLDivElement>(null)
  const messageContainerRef = useRef<HTMLDivElement>(null)
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const { openModal } = useModalManager()

  // Stable reference-click handler so memoized messages don't re-render on
  // composer keystrokes (which no longer re-render this component at all, since
  // the input state lives in the ChatComposer child).
  const handleReferenceClick = useCallback((type: string, id: string) => {
    const modalType = type === 'source_insight' ? 'insight' : type as 'source' | 'note' | 'insight'

    try {
      openModal(modalType, id)
      // Note: The modal system uses URL parameters and doesn't throw errors for missing items.
      // The modal component itself will handle displaying "not found" states.
      // This try-catch is here for future enhancements or unexpected errors.
    } catch {
      toast.error(t('common.noResults'))
    }
  }, [openModal, t])

  // Auto-scroll to bottom when new messages arrive
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // Track scroll position to show/hide the scroll-to-bottom button
  const handleScroll = (event: React.UIEvent<HTMLDivElement>) => {
    const el = event.currentTarget
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 20
    setShowScrollToBottom(!atBottom)
  }

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
    setShowScrollToBottom(false)
  }

  // Open the edit dialog for a human message
  const handleEditClick = (message: SourceChatMessage) => {
    setEditingMessageId(message.id)
    setEditContent(message.content)
    setEditDialogOpen(true)
  }

  // Submit the edited message via the edit API
  const handleSubmitEdit = async () => {
    if (!editingMessageId || !currentSessionId || !onMessagesChanged) return
    setEditLoading(true)
    try {
      await chatApi.editMessage(currentSessionId, editingMessageId, {
        message_id: editingMessageId,
        new_content: editContent,
      })
      setEditDialogOpen(false)
      setEditingMessageId(null)
      setEditContent('')
      onMessagesChanged()
    } catch {
      toast.error(t('common.error'))
    } finally {
      setEditLoading(false)
    }
  }

  return (
    <>
    <Card className="flex flex-col h-full flex-1 overflow-hidden">
      <CardHeader className="pb-3 flex-shrink-0">
        <div className="flex items-center justify-between">
          <CardTitle className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.13em] text-muted-foreground">
            <span aria-hidden className="h-3.5 w-[3px] rounded-full bg-teal" />
            {title || (contextType === 'source' ? t('chat.chatWith', { name: t('navigation.sources') }) : t('chat.chatWith', { name: t('common.notebook') }))}
          </CardTitle>
          {onSelectSession && onCreateSession && onDeleteSession && (
            <Dialog open={sessionManagerOpen} onOpenChange={setSessionManagerOpen}>
              <Button
                variant="ghost"
                size="sm"
                className="gap-2 text-muted-foreground"
                onClick={() => setSessionManagerOpen(true)}
                disabled={loadingSessions}
              >
                <Clock className="h-4 w-4" />
                <span className="text-xs">{t('chat.sessions')}</span>
              </Button>
              <DialogContent className="sm:max-w-[420px] p-0 overflow-hidden">
                <DialogTitle className="sr-only">{t('chat.sessionsTitle')}</DialogTitle>
                <SessionManager
                  sessions={sessions}
                  currentSessionId={currentSessionId ?? null}
                  onCreateSession={(title) => onCreateSession?.(title)}
                  onSelectSession={(sessionId) => {
                    onSelectSession(sessionId)
                    setSessionManagerOpen(false)
                  }}
                  onUpdateSession={(sessionId, title) => onUpdateSession?.(sessionId, title)}
                  onDeleteSession={(sessionId) => onDeleteSession?.(sessionId)}
                  loadingSessions={loadingSessions}
                />
              </DialogContent>
            </Dialog>
          )}
        </div>
      </CardHeader>
      <CardContent>
        <ScrollArea>
          <p className="text-xs mt-2">{t('chat.askQuestions')}</p>
          {messages.map((message) => (
            <ChatMessage
              key={message.id}
              message={message}
              notebookId={notebookId}
              onReferenceClick={handleReferenceClick}
              onEditClick={message.type === 'human' ? handleEditClick : undefined}
              citations={message.citations}
            />
          ))}
            {isStreaming && (
              <div className="flex gap-3 justify-start">
                <div className="flex-shrink-0">
                  <div className="h-8 w-8 rounded-full bg-teal-tint flex items-center justify-center">
                    <Bot className="h-4 w-4 text-teal" />
                  </div>
                </div>
                <div className="rounded-lg px-4 py-2 bg-card border">
                  <Loader2 className="h-4 w-4 animate-spin" />
                </div>
              </div>
            )}
            <div ref={messagesEndRef} />
        </ScrollArea>

        {/* Scroll to bottom floating button */}
        {showScrollToBottom && (
          <Button
            onClick={scrollToBottom}
            variant="outline"
            size="icon"
            className="fixed bottom-6 right-6 z-50 h-10 w-10 rounded-full shadow-lg"
            aria-label={t('common.scrollToBottom')}
          >
            <Scroll className="h-5 w-5" />
          </Button>
        )}

        {/* Context Indicators */}
        {contextIndicators && (
          <div className="border-t px-4 py-2">
            <div className="flex flex-wrap gap-2 text-xs">
              {contextIndicators.sources?.length > 0 && (
                <Badge variant="outline" className="gap-1">
                  <FileText className="h-3 w-3" />
                  {contextIndicators.sources.length} {t('navigation.sources')}
                </Badge>
              )}
              {contextIndicators.insights?.length > 0 && (
                <Badge variant="outline" className="gap-1">
                  <Lightbulb className="h-3 w-3" />
                  {contextIndicators.insights.length} {contextIndicators.insights.length === 1 ? t('common.insight') : t('common.insights')}
                </Badge>
              )}
              {contextIndicators.notes?.length > 0 && (
                <Badge variant="outline" className="gap-1">
                  <StickyNote className="h-3 w-3" />
                  {contextIndicators.notes.length} {contextIndicators.notes.length === 1 ? t('common.note') : t('common.notes')}
                </Badge>
              )}
            </div>
          </div>
        )}

        {/* Notebook Context Indicator */}
        {notebookContextStats && (
          <ContextIndicator
            sourcesInsights={notebookContextStats.sourcesInsights}
            sourcesFull={notebookContextStats.sourcesFull}
            notesCount={notebookContextStats.notesCount}
            tokenCount={notebookContextStats.tokenCount}
            charCount={notebookContextStats.charCount}
          />
        )}

        {/* History window: what the model saw last turn, and the range
            for the next one. The range chips always show - a control
            that appears only after trimming would be undiscoverable
            exactly when a conversation grows long. The "last N of M"
            text appears only when a turn actually trimmed something. */}
        <div className="border-t px-4 py-2 flex items-center justify-between gap-2">
          <span className="text-xs text-muted-foreground">
            {historySelection && historySelection.dropped_exchanges > 0
              ? t('chat.historyWindow', {
                  kept: historySelection.kept_exchanges,
                  total: historySelection.total_exchanges
                })
              : null}
          </span>
          <div className="flex gap-1">
            {(['all', '24h', '7d'] as HistoryRange[]).map((range) => (
              <Button
                key={range}
                size="sm"
                variant={historyRange === range ? 'secondary' : 'ghost'}
                className="h-6 px-2 text-xs"
                onClick={() => setHistoryRange(range)}
                disabled={isStreaming}
              >
                {range === 'all' ? t('common.all') : range}
              </Button>
            ))}
          </div>
        </div>

        {/* Token counters: message+attachments, reasoning, response */}
        {messages.length > 0 && (
          <div className="border-t px-4 py-2 flex items-center gap-4 text-xs text-muted-foreground">
            <span className="flex items-center gap-1">
              <FileText className="h-3 w-3" />
              {t('chat.tokenCountMessage')}: {countTokens(messages.map(m => m.content).join(' '))}
            </span>
            {messages.some(m => m.type === 'ai' && m.thinking) && (
              <span className="flex items-center gap-1">
                <Lightbulb className="h-3 w-3" />
                {t('chat.tokenCountReasoning')}: {countTokens(messages.filter(m => m.type === 'ai' && m.thinking).map(m => m.thinking || '').join(' '))}
              </span>
            )}
            {messages.some(m => m.type === 'ai') && (
              <span className="flex items-center gap-1">
                <Bot className="h-3 w-3" />
                {t('chat.tokenCountResponse')}: {countTokens(messages.filter(m => m.type === 'ai').map(m => m.content).join(' '))}
              </span>
            )}
            {/* Collapse all and scroll to bottom buttons */}
            <div className="ml-auto flex items-center gap-2">
              <Button
                variant="ghost"
                size="icon"
                className="h-6 w-6"
                onClick={() => {
                  // Collapse all expanded reasoning/response messages
                  // Individual components manage their own state via useState
                  // This is a UI hint - components reset on re-mount
                  toast.info(t('chat.collapseAllHint'))
                }}
                aria-label={t('chat.collapseAll')}
              >
                <RotateCw className="h-3 w-3" />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                className="h-6 w-6"
                onClick={() => {
                  messageContainerRef.current?.scrollTo?.({ top: 0, behavior: 'smooth' })
                }}
                aria-label={t('chat.scrollToBottom')}
              >
                <Scroll className="h-3 w-3 rotate-180" />
              </Button>
            </div>
          </div>
        )}

        {/* Input Area */}
        <ChatComposer
          onSendMessage={(message: string, modelOverride?: string, historySince?: string, attachments?: File[]) =>
            onSendMessage(message, modelOverride, historySince, attachments)
          }
          isStreaming={isStreaming}
          modelOverride={modelOverride}
          onModelChange={onModelChange}
          historySince={historySince}
        />
      </CardContent>
    </Card>


    {/* Edit message dialog */}
    <Dialog open={editDialogOpen} onOpenChange={setEditDialogOpen}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle className="text-base">{t('common.edit')} {t('chat.message')}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <Textarea
            value={editContent}
            onChange={(e) => setEditContent(e.target.value)}
            rows={5}
            className="resize-none"
            disabled={editLoading}
          />
          <p className="text-xs text-muted-foreground">
            {t('chat.editMessageHint')}
          </p>
        </div>
        <DialogFooter>
          <Button
            variant="outline"
            onClick={() => setEditDialogOpen(false)}
            disabled={editLoading}
          >
            {t('common.cancel')}
          </Button>
          <Button
            onClick={handleSubmitEdit}
            disabled={editLoading || !editContent.trim()}
          >
            {editLoading ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Edit className="h-4 w-4" />
            )}
            {t('common.edit')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>

    </>
  )
}

// Composer owns the input state so keystrokes (including IME composition) only
// re-render this small component instead of the whole message history.
interface ChatComposerProps {
  onSendMessage: (message: string, modelOverride?: string, historySince?: string, attachments?: File[]) => void
  isStreaming: boolean
  modelOverride?: string
  onModelChange?: (model?: string) => void
  historySince?: string
}

function ChatComposer({
  onSendMessage,
  isStreaming,
  modelOverride,
  onModelChange,
  historySince
}: ChatComposerProps) {
  const { t } = useTranslation()
  const chatInputId = useId()
  const [input, setInput] = useState('')
  const [attachments, setAttachments] = useState<File[]>([])
  const fileInputRef = useRef<HTMLInputElement>(null)

  const handleSend = () => {
    if (input.trim() && !isStreaming) {
      onSendMessage(input.trim(), modelOverride, historySince, attachments.length > 0 ? attachments : undefined)
      setInput('')
      setAttachments([])
      if (fileInputRef.current) {
        fileInputRef.current.value = ''
      }
    }
  }

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files
    if (files) {
      setAttachments(Array.from(files))
    }
  }

  // Extract files from clipboard paste event (e.g. screenshot pasted, file copied)
  const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const items = e.clipboardData?.items || []
    const files: File[] = []
    for (const item of items) {
      if (item.kind === 'file' && item.type) {
        const file = item.getAsFile()
        if (file) {
          files.push(file)
        }
      }
    }
    if (files.length > 0) {
      setAttachments(prev => [...prev, ...files])
    }
  }

  // Handle drag-and-drop file paste
  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    const files = Array.from(e.dataTransfer?.files || [])
    if (files.length > 0) {
      setAttachments(prev => [...prev, ...files])
    }
  }

  const handleDragOver = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault()
  }

  const removeAttachment = (index: number) => {
    setAttachments(attachments.filter((_, i) => i !== index))
  }

  const handleKeyDown = (e: React.KeyboardEvent) => {
    // Detect platform for correct modifier key
    const isMac = typeof navigator !== 'undefined' && navigator.userAgent.toUpperCase().indexOf('MAC') >= 0
    const isModifierPressed = isMac ? e.metaKey : e.ctrlKey

    if (e.key === 'Enter' && isModifierPressed) {
      e.preventDefault()
      handleSend()
    }
  }

  // Detect platform for placeholder text
  const isMac = typeof navigator !== 'undefined' && navigator.userAgent.toUpperCase().indexOf('MAC') >= 0
  const keyHint = isMac ? '⌘+Enter' : 'Ctrl+Enter'

  return (
    <div
      className="flex-shrink-0 p-4 space-y-3 border-t"
      onDrop={handleDrop}
      onDragOver={handleDragOver}
    >
      {/* Model selector */}
      {onModelChange && (
        <div className="flex items-center justify-between">
          <span className="text-xs text-muted-foreground">{t('chat.model')}</span>
          <ModelSelector
            currentModel={modelOverride}
            onModelChange={onModelChange}
            disabled={isStreaming}
          />
        </div>
      )}

      {/* Attachments preview */}
      {attachments.length > 0 && (
        <div className="flex flex-wrap gap-2 max-w-full">
          {attachments.map((file, idx) => (
            <div key={idx} className="flex items-center gap-2 px-2 py-1 bg-muted rounded border border-border">
              <Paperclip className="h-3 w-3 text-muted-foreground" />
              <span className="text-xs text-muted-foreground truncate max-w-[120px]">{file.name}</span>
              <Button
                variant="ghost"
                size="icon"
                className="h-6 w-6 p-0"
                onClick={() => removeAttachment(idx)}
                aria-label={t('common.removeAttachment')}
              >
                ×
              </Button>
            </div>
          ))}
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setAttachments([])
              if (fileInputRef.current) {
                fileInputRef.current.value = ''
              }
            }}
            className="h-7 px-2 text-xs"
          >
            <Upload className="h-3 w-3" /> Clear
          </Button>
        </div>
      )}

      <div className="flex gap-2 items-end min-w-0">
        <Textarea
          id={chatInputId}
          name="chat-message"
          autoComplete="off"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          onPaste={handlePaste}
          placeholder={`${t('chat.sendPlaceholder')} (${t('chat.pressToSend', { key: keyHint })})`}
          disabled={isStreaming}
          className="flex-1 min-h-[40px] max-h-[100px] resize-none py-2 px-3 min-w-0"
          rows={1}
        />
        <Button
          onClick={() => fileInputRef.current?.click()}
          disabled={isStreaming}
          size="icon"
          className="h-[40px] w-[40px] flex-shrink-0"
          aria-label="attach file"
        >
          <Paperclip className="h-4 w-4" />
        </Button>
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept="image/*,.pdf,.txt,.md,.doc,.docx"
          className="hidden"
          onChange={handleFileChange}
          disabled={isStreaming}
        />
        <Button
          onClick={handleSend}
          disabled={!input.trim() || isStreaming}
          size="icon"
          className="h-[40px] w-[40px] flex-shrink-0"
          aria-label="send"
        >
          {isStreaming ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <Send className="h-4 w-4" />
          )}
        </Button>
      </div>
    </div>
  )
}

// Single chat message row. Memoized so historical messages don't re-render when
// unrelated state (e.g. the composer input) changes.
interface ChatMessageProps {
  message: SourceChatMessage
  notebookId?: string
  onReferenceClick: (type: string, id: string) => void
  onEditClick?: (message: SourceChatMessage) => void
  /** Citations attached to this AI message (may be absent on older history). */
  citations?: SourceChatMessage['citations']
}

const ChatMessage = memo(function ChatMessage({
  message,
  notebookId,
  onReferenceClick,
  onEditClick,
  citations
}: ChatMessageProps) {
  const { t } = useTranslation()
  return (
    <div
      className={`flex gap-3 ${
        message.type === 'human' ? 'justify-end' : 'justify-start'
      }`}
    >
      {message.type === 'ai' && (
        <div className="flex-shrink-0">
          <div className="h-8 w-8 rounded-full bg-teal-tint flex items-center justify-center">
            <Bot className="h-4 w-4 text-teal" />
          </div>
          {message.provider_id && (
            <div className="flex items-center justify-center mt-1">
              <span className="text-[10px] text-teal-600 dark:text-teal-400 bg-teal-tint/50 px-1.5 py-0.5 rounded border border-teal-200/30">
                {message.provider_id}
                {message.model_name && ` (${message.model_name})`}
              </span>
            </div>
          )}
        </div>
      )}
      <div className="flex flex-col gap-2 max-w-[80%]">
        <div
          className={`rounded-lg px-4 py-2 border ${
            message.type === 'human'
              ? 'bg-muted'
              : 'bg-card'
          }`}
        >
          {message.type === 'ai' ? (
            <AIMessageContent
              content={message.content}
              thinking={message.thinking ?? undefined}
              onReferenceClick={onReferenceClick}
              citations={citations}
            />
          ) : (
            <>
              <p className="text-sm break-all">{message.content}</p>
              {message.edit_count && message.edit_count > 0 && (
                <div className="flex items-center gap-1 mt-1">
                  <RotateCw className="h-3 w-3 text-muted-foreground" />
                  <span className="text-[10px] text-muted-foreground">
                    Edit {message.edit_count}/4
                  </span>
                </div>
              )}
              {onEditClick && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => onEditClick(message)}
                  className="w-fit self-end mt-1 px-2 py-1 text-xs"
                >
                  <Edit className="h-3 w-3" /> {t('common.edit')}
                </Button>
              )}
            </>
          )}
        </div>
        {message.type === 'ai' && (
          <MessageActions
            content={message.content}
            notebookId={notebookId}
          />
        )}
      </div>
      {message.type === 'human' && (
        <div className="flex-shrink-0">
          <div className="h-8 w-8 rounded-full bg-muted border flex items-center justify-center">
            <User className="h-4 w-4 text-muted-foreground" />
          </div>
        </div>
      )}
    </div>
  )
})

// Helper component to render AI messages with clickable references
function AIMessageContent({
  content,
  thinking,
  onReferenceClick,
  citations
}: {
  content: string
  thinking?: string
  onReferenceClick: (type: string, id: string) => void
  citations?: SourceChatMessage['citations']
}) {
  const { t } = useTranslation()
  const [thinkingExpanded, setThinkingExpanded] = useState(false)
  const [responseExpanded, setResponseExpanded] = useState(false)
  // Convert references to compact markdown with numbered citations
  const markdownWithCompactRefs = convertReferencesToCompactMarkdown(content, t('common.references'))

  // Build pageMap from citations so inline badges render `p. N` (hidden when
  // page_number is null/0/invalid). Skip citations without a usable id.
  const pageMap = new Map<string, number | null>()
  const cits = citations ?? []
  for (const c of cits) {
    if (c.source_id) {
      pageMap.set(`source:${c.source_id}`, c.page_number ?? null)
    }
  }

  // Create custom link component for compact references (pageMap wires page badges)
  const LinkComponent = createCompactReferenceLinkComponent(onReferenceClick, pageMap)

  return (
    <>
      {thinking && (
        <div className="mt-2 pt-2 border-t border-border/50">
          {/* Reasoning message - individually collapsible dropdown */}
          <div className="flex items-center justify-between mb-1">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setThinkingExpanded(!thinkingExpanded)}
              className="w-full text-left text-xs text-muted-foreground hover:text-foreground"
            >
              <span className="flex items-center gap-1">
                {thinkingExpanded ? '▾' : '▸'}
                {t('chat.reasoning')}
              </span>
            </Button>
          </div>
          {thinkingExpanded && (
            <div className="mt-1 p-3 bg-muted/50 rounded text-xs text-muted-foreground whitespace-pre-wrap break-words max-h-[300px] overflow-y-auto border border-border/30">
              {thinking}
            </div>
          )}
        </div>
      )}
      {/* Response message - collapsible with line truncation */}
      <div className="mt-1 relative">
        {!responseExpanded && content.split('\n').length > 4 && (
          <div className="absolute inset-0 bg-gradient-to-t from-card via-card to-transparent/0 pointer-events-none" />
        )}
        <MarkdownRenderer components={{
          a: LinkComponent
        }}>
          {responseExpanded
            ? markdownWithCompactRefs
            : markdownWithCompactRefs.split('\n').slice(0, 4).join('\n') + (markdownWithCompactRefs.split('\n').length > 4 ? '\n...' : '')}
        </MarkdownRenderer>
        {cits.length > 0 && (
          <div className="mt-3 space-y-2">
            {cits.map((c) => (
              <CitationCard
                key={c.chunk_id ?? c.source_id ?? c.index}
                citation={{
                  index: c.index,
                  source_id: c.source_id,
                  source_title: c.source_title,
                  page_number: c.page_number,
                  excerpt: c.excerpt,
                  unverified: c.unverified,
                }}
              />
            ))}
          </div>
        )}
        {!responseExpanded && content.split('\n').length > 4 && (
          <Button
            variant="ghost"
            size="icon"
            className="absolute bottom-0 right-0 h-6 w-6 rounded-full bg-card/90 border border-border/50 hover:bg-card hover:text-primary transition-colors"
            onClick={() => setResponseExpanded(true)}
            aria-label={t('chat.expandResponse')}
          >
            <Scroll className="h-3 w-3 rotate-180" />
          </Button>
        )}
        {responseExpanded && (
          <Button
            variant="ghost"
            size="icon"
            className="mt-1 text-left text-xs text-muted-foreground hover:text-foreground"
            onClick={() => setResponseExpanded(false)}
            aria-label={t('chat.collapseResponse')}
          >
            ▲ {t('chat.collapseResponse')}
          </Button>
        )}
      </div>
    </>
  )
}
