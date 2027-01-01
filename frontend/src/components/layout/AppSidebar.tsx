'use client'

import { useState, useEffect } from 'react'
import Link from 'next/link'
import { usePathname } from 'next/navigation'

import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { useAuth } from '@/lib/hooks/use-auth'
import { useSidebarStore } from '@/lib/stores/sidebar-store'
import { useCreateDialogs } from '@/lib/hooks/use-create-dialogs'
import { isFeatureEnabled } from '@/lib/features'
import { getConfig } from '@/lib/config'
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { ThemeToggle } from '@/components/common/ThemeToggle'
import { LanguageToggle } from '@/components/common/LanguageToggle'
import type { TFunction } from 'i18next'
import { useTranslation } from '@/lib/hooks/use-translation'
import { Separator } from '@/components/ui/separator'
import { Badge } from '@/components/ui/badge'
import {
  Book,
  Search,
  Bot,
  Shuffle,
  Settings,
  LogOut,
  ChevronLeft,
  Menu,
  FileText,
  Plus,
  Command,
  Share2,
  Wifi,
  Timer,
  Mic,
  BookOpen,
  SlidersHorizontal,
  ListChecks,
  Calendar,
  Sparkles,
  AlarmClock,
  ShieldAlert,
} from 'lucide-react'

interface NavItem {
  name: string
  href: string
  icon?: React.ComponentType<any>
  iconClass?: string
  disabled?: boolean
  badge?: string
}

interface NavSection {
  title: string
  items: NavItem[]
}

const EXPERIMENTAL_NAV_ITEMS: Record<string, 'courses'> = {
  '/courses': 'courses',
}

const getNavigation = (t: TFunction, features?: Record<string, boolean> | null): NavSection[] => {
  const creationItems = [
    { name: t('navigation.dashboard'), href: '/dashboard', icon: Share2, iconClass: undefined, badge: 'New' },
    { name: t('navigation.transformations'), href: '/transformations', icon: Shuffle, iconClass: undefined },
  ].filter((item) => {
    const feature = EXPERIMENTAL_NAV_ITEMS[item.href]
    if (!feature) return true
    return isFeatureEnabled(feature, features)
  })

  return [
    {
      title: t('navigation.workspace'),
      items: [
        { name: t('navigation.notebooks'), href: '/notebooks', icon: Book, iconClass: 'text-teal' },
        { name: t('navigation.study'), href: '/study', icon: Timer, iconClass: 'text-teal' },
        { name: t('navigation.podcasts'), href: '/podcasts', icon: Mic, iconClass: 'text-teal' },
        { name: t('navigation.storytelling'), href: '/storytelling', icon: BookOpen, iconClass: 'text-teal' },
        { name: t('navigation.styleScorer'), href: '/style-scorer', icon: SlidersHorizontal, iconClass: 'text-teal' },
        { name: t('navigation.assessments'), href: '/assessments', icon: ListChecks, iconClass: 'text-teal' },
        { name: t('navigation.timetable'), href: '/timetable', icon: Calendar, iconClass: 'text-teal' },
        { name: t('navigation.focus'), href: '/focus', icon: AlarmClock, iconClass: 'text-teal' },
        { name: t('navigation.training'), href: '/training', icon: Sparkles, iconClass: 'text-teal' },
        { name: t('navigation.courses'), href: '/courses', icon: BookOpen, iconClass: 'text-teal' },
        { name: t('navigation.voicePacks'), href: '/voice-packs', icon: ShieldAlert, iconClass: 'text-teal' },
        { name: t('navigation.search'), href: '/search', icon: Search, iconClass: undefined },
      ],
    },
    {
      title: t('navigation.creation'),
      items: creationItems,
    },
    {
      title: t('navigation.settings'),
      items: [
        { name: t('navigation.settings'), href: '/settings', icon: Settings, iconClass: undefined },
        { name: t('navigation.models'), href: '/settings/models', icon: Bot, iconClass: undefined },
        { name: t('navigation.pseudomedusa'), href: '/settings/pseudomedusa', icon: Wifi, iconClass: undefined },
        { name: t('navigation.sync'), href: '/settings/sync', icon: ShieldAlert, iconClass: undefined },
      ],
    },
  ]
}

// The tri-hue mark recomposed in the owned palette: fern / gold / teal.
function LogoPebbles({ className }: { className?: string }) {
  return (
    <span className={cn('flex items-center gap-[3px]', className)} aria-hidden="true">
      <span className="size-[9px] rounded-[3px] bg-fern" />
      <span className="size-[9px] rounded-[3px] bg-gold" />
      <span className="size-[9px] rounded-[3px] bg-teal" />
    </span>
  )
}

type CreateTarget = 'source' | 'notebook'

interface AppSidebarProps {
  /** Render at full width even when the desktop preference is collapsed. */
  alwaysExpanded?: boolean
  /** Called after a nav link is activated — lets the mobile drawer close. */
  onNavigate?: () => void
}

export function AppSidebar({ alwaysExpanded = false, onNavigate }: AppSidebarProps = {}) {
  const { t } = useTranslation()
  const [features, setFeatures] = useState<Record<string, boolean> | null>(null)
  const [navLoaded, setNavLoaded] = useState(false)

  // Load feature flags from backend config to gate experimental nav items
  useEffect(() => {
    getConfig().then((cfg) => {
      setFeatures(cfg.features ?? null)
      setNavLoaded(true)
    }).catch(() => {
      setFeatures(null)
      setNavLoaded(true)
    })
  }, [])

  const navigation = navLoaded ? getNavigation(t, features) : getNavigation(t, null)
  const pathname = usePathname()
  const { logout } = useAuth()
  const { isCollapsed: persistedCollapsed, toggleCollapse } = useSidebarStore()
  // A slide-over drawer at w-16 is a column of icons with no labels and no
  // room for a close affordance, so the drawer forces the full width.
  const isCollapsed = alwaysExpanded ? false : persistedCollapsed
  const { openSourceDialog, openNotebookDialog } = useCreateDialogs()

  // The active item is the longest href that prefixes the current path.
  // Longest-wins keeps `/settings` from also highlighting on `/settings/models`
  // (the Models page is a URL child of the Settings page but a distinct item).
  const activeHref = navigation
    .map((section) => section.items)
    .flat()
    .filter((item) => pathname === item.href || pathname?.startsWith(`${item.href}/`))
    .sort((a, b) => b.href.length - a.href.length)[0]?.href

  const [createMenuOpen, setCreateMenuOpen] = useState(false)
  const [isMac, setIsMac] = useState(true) // Default to Mac for SSR

  // Detect platform for keyboard shortcut display
  useEffect(() => {
    setIsMac(navigator.platform.toLowerCase().includes('mac'))
  }, [])

  const handleCreateSelection = (target: CreateTarget) => {
    setCreateMenuOpen(false)

    if (target === 'source') {
      openSourceDialog()
    } else if (target === 'notebook') {
      openNotebookDialog()
    }
  }

  return (
    <TooltipProvider delayDuration={0}>
      <div
        className={cn(
          'app-sidebar flex h-full flex-col bg-sidebar border-sidebar-border border-r transition-all duration-300',
          isCollapsed ? 'w-16' : 'w-64'
        )}
      >
        <div
          className={cn(
            'flex h-16 items-center group',
            isCollapsed ? 'justify-center px-2' : 'justify-between px-4'
          )}
        >
          {isCollapsed ? (
            <div className="relative flex items-center justify-center w-full">
              <LogoPebbles className="flex-col gap-[3px] transition-opacity group-hover:opacity-0" />
              <Button
                variant="ghost"
                size="sm"
                onClick={toggleCollapse}
                className="absolute text-sidebar-foreground hover:bg-sidebar-accent opacity-0 group-hover:opacity-100 transition-opacity"
              >
                <Menu className="h-4 w-4" />
              </Button>
            </div>
          ) : (
            <>
              <div className="flex items-center gap-2.5">
                <LogoPebbles />
                <span className="font-display text-[15px] font-bold tracking-tight text-sidebar-foreground">
                  {t('common.appName')}
                </span>
              </div>
              <Button
                variant="ghost"
                size="sm"
                onClick={toggleCollapse}
                className="text-sidebar-foreground hover:bg-sidebar-accent"
                data-testid="sidebar-toggle"
              >
                <ChevronLeft className="h-4 w-4" />
              </Button>
            </>
          )}
        </div>

        <nav
          className={cn(
            'flex-1 space-y-1 py-4 overflow-y-auto min-h-0',
            isCollapsed ? 'px-2' : 'px-3'
          )}
        >
          <div
            className={cn(
              'mb-4',
              isCollapsed ? 'px-0' : 'px-3'
            )}
          >
            <DropdownMenu open={createMenuOpen} onOpenChange={setCreateMenuOpen}>
              {isCollapsed ? (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <DropdownMenuTrigger asChild>
                      <Button
                        onClick={() => setCreateMenuOpen(true)}
                        variant="default"
                        size="sm"
                        className="w-full justify-center px-2 font-display font-bold"
                        aria-label={t('common.create')}
                      >
                        <Plus className="h-4 w-4" />
                      </Button>
                    </DropdownMenuTrigger>
                  </TooltipTrigger>
                   <TooltipContent side="right">{t('common.create')}</TooltipContent>
                </Tooltip>
              ) : (
                <DropdownMenuTrigger asChild>
                  <Button
                    onClick={() => setCreateMenuOpen(true)}
                    variant="default"
                    size="sm"
                    className="w-full justify-start font-display font-bold"
                   >
                    <Plus className="h-4 w-4 mr-2" />
                    {t('common.create')}
                  </Button>
                </DropdownMenuTrigger>
              )}

              <DropdownMenuContent
                align={isCollapsed ? 'end' : 'start'}
                side={isCollapsed ? 'right' : 'bottom'}
                className="w-48"
              >
                <DropdownMenuItem
                  onSelect={(event) => {
                    event.preventDefault()
                    handleCreateSelection('source')
                  }}
                  className="gap-2"
                >
                   <FileText className="h-4 w-4" />
                  {t('common.source')}
                </DropdownMenuItem>
                <DropdownMenuItem
                  onSelect={(event) => {
                    event.preventDefault()
                    handleCreateSelection('notebook')
                  }}
                  className="gap-2"
                >
                   <Book className="h-4 w-4" />
                  {t('common.notebook')}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>

          {navigation.map((section, index) => (
            <div key={section.title}>
              {index > 0 && (
                <Separator className="my-3" />
              )}
              <div className="space-y-1">
                {!isCollapsed && (
                  <h3 className="mb-1.5 px-3 text-[10.5px] font-bold uppercase tracking-[0.14em] text-sidebar-foreground/40">
                    {section.title}
                  </h3>
                )}

                {section.items.map((item) => {
                  const isActive = item.href === activeHref
                  const isDisabled = !!item.disabled
                  const Icon = item.icon
                  const buttonContent = (
                    <>
                      {Icon && (
                        <Icon
                          className={cn(
                            'h-4 w-4 opacity-85',
                            item.iconClass,
                            isDisabled && 'opacity-50'
                          )}
                        />
                      )}
                      {!isCollapsed && (
                        <>
                          <span className={isDisabled ? 'opacity-50' : ''}>
                            {item.name}
                          </span>
                          {item.badge && (
                            <Badge
                              variant="secondary"
                              className="ml-auto text-[10px]"
                            >
                              {item.badge}
                            </Badge>
                          )}
                        </>
                      )}
                    </>
                  )
                  const button = (
                    <Button
                      variant="ghost"
                      className={cn(
                        'w-full gap-2.5 text-[13px] font-medium text-sidebar-foreground/80 sidebar-menu-item relative',
                        isDisabled && 'opacity-50 cursor-not-allowed',
                        isActive &&
                          'bg-popover font-semibold text-sidebar-foreground ring-1 ring-inset ring-border before:absolute before:-left-1.5 before:top-[7px] before:bottom-[7px] before:w-[3px] before:rounded-[2px] before:bg-fern',
                        isCollapsed ? 'justify-center px-2' : 'justify-start'
                      )}
                      disabled={isDisabled}
                    >
                      {buttonContent}
                    </Button>
                  )

                  if (isCollapsed) {
                    return (
                      <Tooltip key={item.name}>
                        <TooltipTrigger asChild>
                          {isDisabled ? (
                            <span>{button}</span>
                          ) : (
                            <Link href={item.href} onClick={onNavigate}>
                              {button}
                            </Link>
                          )}
                        </TooltipTrigger>
                        <TooltipContent side="right">{item.name}</TooltipContent>
                      </Tooltip>
                    )
                  }

                  return (
                    <Link key={item.name} href={item.href} onClick={onNavigate}>
                      {isDisabled ? <span>{button}</span> : button}
                    </Link>
                  )
                })}
              </div>
            </div>
          ))}
        </nav>

        <div
          className={cn(
            'border-t border-sidebar-border p-3 space-y-2',
            isCollapsed && 'px-2'
          )}
        >
          {/* Command Palette hint */}
          {!isCollapsed && (
            <div className="px-3 py-1.5 text-xs text-sidebar-foreground/60">
              <div className="flex items-center justify-between">
                 <span className="flex items-center gap-1.5">
                  <Command className="h-3 w-3" />
                  {t('common.quickActions')}
                </span>
                <kbd className="pointer-events-none inline-flex h-5 select-none items-center gap-1 rounded border bg-muted px-1.5 font-mono text-[10px] font-medium text-muted-foreground">
                  {isMac ? <span className="text-xs">⌘</span> : <span>Ctrl+</span>}K
                </kbd>
              </div>
               <p className="mt-1 text-[10px] text-sidebar-foreground/40">
                {t('common.quickActionsDesc')}
              </p>
            </div>
          )}

           <div
            className={cn(
              'flex flex-col gap-2',
              isCollapsed ? 'items-center' : 'items-stretch'
            )}
          >
            {isCollapsed ? (
              <>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <div>
                      <ThemeToggle iconOnly />
                    </div>
                  </TooltipTrigger>
                  <TooltipContent side="right">{t('common.theme')}</TooltipContent>
                </Tooltip>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <div>
                      <LanguageToggle iconOnly />
                    </div>
                  </TooltipTrigger>
                  <TooltipContent side="right">{t('common.language')}</TooltipContent>
                </Tooltip>
              </>
            ) : (
              <>
                <ThemeToggle />
                <LanguageToggle />
              </>
            )}
          </div>

          {isCollapsed ? (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="outline"
                  className="w-full justify-center sidebar-menu-item"
                  onClick={logout}
                  aria-label={t('common.signOut')}
                >
                  <LogOut className="h-4 w-4" />
                </Button>
              </TooltipTrigger>
               <TooltipContent side="right">{t('common.signOut')}</TooltipContent>
            </Tooltip>
          ) : (
            <Button
              variant="outline"
              className="w-full justify-start gap-2 sidebar-menu-item"
              onClick={logout}
              aria-label={t('common.signOut')}
             >
              <LogOut className="h-4 w-4" />
              {t('common.signOut')}
            </Button>
          )}
        </div>
      </div>
    </TooltipProvider>
  )
}
