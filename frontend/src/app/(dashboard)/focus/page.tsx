'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useTranslation } from '@/lib/hooks/use-translation'
import { Play, Pause, FastForward, RefreshCw, AlarmClock, Bell } from 'lucide-react'

// ── Types ──────────────────────────────────────────────────────────────

type Phase = 'focus' | 'shortBreak' | 'longBreak'

interface FocusDurations {
  focus: number      // minutes
  shortBreak: number // minutes
  longBreak: number  // minutes
}

interface FocusState {
  phase: Phase
  timeRemaining: number // seconds
  isRunning: boolean
  cycleCount: number    // completed focus sessions (0-4)
  durations: FocusDurations
  startedAt: number | null // epoch ms when current phase started
}

// ── Defaults ───────────────────────────────────────────────────────────

const DEFAULT_DURATIONS: FocusDurations = {
  focus: 25,
  shortBreak: 5,
  longBreak: 15,
}

const STORAGE_KEY = 'onpp_focus_state'

function emptyState(durations: FocusDurations): FocusState {
  return {
    phase: 'focus',
    timeRemaining: durations.focus * 60,
    isRunning: false,
    cycleCount: 0,
    durations,
    startedAt: null,
  }
}

function loadState(): FocusState {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return emptyState(DEFAULT_DURATIONS)
    const parsed = JSON.parse(raw) as Partial<FocusState>
    return {
      phase: (parsed.phase ?? 'focus') as Phase,
      timeRemaining: parsed.timeRemaining ?? DEFAULT_DURATIONS.focus * 60,
      isRunning: false, // never auto-resume on load — user must restart
      cycleCount: parsed.cycleCount ?? 0,
      durations: parsed.durations ?? DEFAULT_DURATIONS,
      startedAt: null,
    }
  } catch {
    return emptyState(DEFAULT_DURATIONS)
  }
}

function saveState(state: FocusState): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state))
  } catch {
    // localStorage full or blocked — proceed without persistence
  }
}

// ── Helpers ────────────────────────────────────────────────────────────

function formatTime(seconds: number): string {
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return `${m}:${s.toString().padStart(2, '0')}`
}

function phaseLabel(phase: Phase, t: ReturnType<typeof useTranslation>['t']): string {
  switch (phase) {
    case 'focus': return t('focus.phase_focus')
    case 'shortBreak': return t('focus.phase_short_break')
    case 'longBreak': return t('focus.phase_long_break')
  }
}

// ── Component ──────────────────────────────────────────────────────────

export default function FocusPage() {
  const { t } = useTranslation()
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const audioRef = useRef<AudioContext | null>(null)

  const [state, setState] = useState<FocusState>(() => loadState())
  const [notificationPermission, setNotificationPermission] = useState<
    'granted' | 'denied' | 'default'
  >('default')
  const [editing, setEditing] = useState<Phase | null>(null)

  // ── Load + reconcile on mount ─────────────────────────────────────
  useEffect(() => {
    const loaded = loadState()
    let remaining = loaded.timeRemaining

    // If a timer was running when the page was closed, recompute remaining.
    if (loaded.isRunning && loaded.startedAt) {
      const elapsed = Math.floor((Date.now() - loaded.startedAt) / 1000)
      remaining = Math.max(0, loaded.timeRemaining - elapsed)
    }

    setState((prev) => ({
      ...prev,
      ...loaded,
      timeRemaining: remaining,
      isRunning: false,
      startedAt: null,
    }))
  }, [])

  // ── Persist on every state change ─────────────────────────────────
  useEffect(() => {
    saveState(state)
  }, [state])

  // ── Timer tick ─────────────────────────────────────────────────────
  useEffect(() => {
    if (!state.isRunning || state.timeRemaining <= 0) {
      if (intervalRef.current) {
        clearInterval(intervalRef.current)
        intervalRef.current = null
      }
      return
    }

    intervalRef.current = setInterval(() => {
      setState((prev) => {
        if (!prev.isRunning || prev.timeRemaining <= 1) {
          clearInterval(intervalRef.current!)
          intervalRef.current = null
          return {
            ...prev,
            isRunning: false,
            timeRemaining: 0,
            startedAt: null,
          }
        }
        return { ...prev, timeRemaining: prev.timeRemaining - 1 }
      })
    }, 1000)

    return () => {
      if (intervalRef.current) {
        clearInterval(intervalRef.current)
        intervalRef.current = null
      }
    }
  }, [state.isRunning, state.timeRemaining])

  // ── Phase end → auto-advance + notify ─────────────────────────────
  useEffect(() => {
    if (state.isRunning || state.timeRemaining > 0) return

    // Timer just hit zero — advance phase
    const { phase, cycleCount, durations } = state

    let nextPhase: Phase
    let nextCycleCount = cycleCount

    if (phase === 'focus') {
      nextCycleCount = cycleCount + 1
      nextPhase = nextCycleCount >= 4 ? 'longBreak' : 'shortBreak'
    } else if (phase === 'shortBreak') {
      nextPhase = 'focus'
    } else {
      // longBreak → back to focus, reset cycle
      nextPhase = 'focus'
      nextCycleCount = 0
    }

    const nextDuration =
      nextPhase === 'focus'
        ? durations.focus
        : nextPhase === 'shortBreak'
        ? durations.shortBreak
        : durations.longBreak

    // Beep
    try {
      if (!audioRef.current) audioRef.current = new AudioContext()
      const osc = audioRef.current.createOscillator()
      const gain = audioRef.current.createGain()
      osc.connect(gain)
      gain.connect(audioRef.current.destination)
      osc.frequency.setValueAtTime(880, audioRef.current.currentTime)
      osc.frequency.exponentialRampToValueAtTime(440, audioRef.current.currentTime + 0.3)
      gain.gain.setValueAtTime(0.1, audioRef.current.currentTime)
      gain.gain.exponentialRampToValueAtTime(0.01, audioRef.current.currentTime + 0.3)
      osc.start()
      osc.stop(audioRef.current.currentTime + 0.3)
    } catch {
      // AudioContext not available — silently skip
    }

    // Notification
    if (notificationPermission === 'granted') {
      try {
        new Notification(t('focus.phaseComplete', { phase: phaseLabel(phase, t) }), {
          body: t('focus.nextPhase', { next: phaseLabel(nextPhase, t) }),
          icon: '/favicon.ico',
        })
      } catch {
        // Notifications blocked
      }
    } else if (notificationPermission === 'default') {
      // Prompt once
      try {
        Notification.requestPermission().then((perm) => {
          setNotificationPermission(perm as 'granted' | 'denied' | 'default')
        })
      } catch {
        // Notifications not supported
      }
    }

    setState({
      phase: nextPhase,
      timeRemaining: nextDuration * 60,
      isRunning: false,
      cycleCount: nextCycleCount,
      durations,
      startedAt: null,
    })
  }, [state, notificationPermission, t])

  // ── Handlers ───────────────────────────────────────────────────────

  const handleStart = useCallback(() => {
    if (state.timeRemaining <= 0) return
    // Request notification permission on first start
    if (notificationPermission === 'default') {
      try {
        Notification.requestPermission().then((perm) => {
          setNotificationPermission(perm as 'granted' | 'denied' | 'default')
        })
      } catch {}
    }
    setState((prev) => ({
      ...prev,
      isRunning: true,
      startedAt: Date.now(),
    }))
  }, [state.timeRemaining, notificationPermission])

  const handlePause = useCallback(() => {
    setState((prev) => ({ ...prev, isRunning: false, startedAt: null }))
  }, [])

  const handleReset = useCallback(() => {
    setState(emptyState(state.durations))
  }, [state.durations])

  const handleSkip = useCallback(() => {
    // Advance to next phase without waiting
    const { phase, cycleCount, durations } = state
    let nextPhase: Phase
    let nextCycleCount = cycleCount

    if (phase === 'focus') {
      nextCycleCount = cycleCount + 1
      nextPhase = nextCycleCount >= 4 ? 'longBreak' : 'shortBreak'
    } else if (phase === 'shortBreak') {
      nextPhase = 'focus'
    } else {
      nextPhase = 'focus'
      nextCycleCount = 0
    }

    const nextDuration =
      nextPhase === 'focus'
        ? durations.focus
        : nextPhase === 'shortBreak'
        ? durations.shortBreak
        : durations.longBreak

    setState({
      phase: nextPhase,
      timeRemaining: nextDuration * 60,
      isRunning: false,
      cycleCount: nextCycleCount,
      durations,
      startedAt: null,
    })
  }, [state])

  const handleDurationChange = useCallback(
    (phase: Phase, value: string) => {
      const minutes = Math.max(1, Math.min(120, parseInt(value, 10) || 1))
      setState((prev) => {
        const next = { ...prev.durations }
        if (phase === 'focus') next.focus = minutes
        else if (phase === 'shortBreak') next.shortBreak = minutes
        else next.longBreak = minutes

        // If editing the current phase's duration, update timeRemaining too
        let nextRemaining = prev.timeRemaining
        if (prev.phase === phase && !prev.isRunning) {
          nextRemaining = minutes * 60
        }

        return { ...prev, durations: next, timeRemaining: nextRemaining }
      })
    },
    []
  )

  const handleCancelEditing = useCallback(() => {
    setEditing(null)
  }, [])

  const handleStartEditing = useCallback((phase: Phase) => {
    setEditing(phase)
  }, [])

  // ── Render ─────────────────────────────────────────────────────────

  const isFocus = state.phase === 'focus'
  const cycleDisplay = isFocus ? state.cycleCount + 1 : state.cycleCount
  const totalCycles = 4
  const progressPct =
    ((state.durations[state.phase] * 60 - state.timeRemaining) /
      (state.durations[state.phase] * 60)) *
    100

  if (state.timeRemaining <= 0 && !state.isRunning) {
    // Just finished — show completion
    return (
      <AppShell>
        <div className="flex-1">
          <div className="p-6 space-y-6 max-w-xl">
            <div className="text-center">
              <h1 className="font-display text-3xl font-bold tracking-tight">
                {t('focus.phaseComplete', { phase: phaseLabel(state.phase, t) })}
              </h1>
              <p className="text-muted-foreground mt-2">
                {t('focus.timeUp')}
              </p>
            </div>

            <div className="flex justify-center pt-4">
              <Button onClick={handleSkip} variant="outline">
                {t('focus.nextPhase')} ▸
              </Button>
              <Button
                onClick={handleReset}
                variant="ghost"
                className="ml-2"
              >
                {t('focus.reset')}
              </Button>
            </div>
          </div>
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      <div className="flex-1">
        <div className="p-6 space-y-6 max-w-xl">
          {/* Header */}
          <div className="flex items-start justify-between gap-4">
            <div>
              <h1 className="font-display text-2xl font-bold tracking-tight">
                {t('focus.title')}
              </h1>
              <p className="text-muted-foreground mt-1">
                {t('focus.currentDurations', {
                  focus: state.durations.focus,
                  short: state.durations.shortBreak,
                  long: state.durations.longBreak,
                })}
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Button
                onClick={() => {
                  if (notificationPermission === 'granted') {
                    setNotificationPermission('denied')
                  } else if (notificationPermission === 'denied') {
                    setNotificationPermission('default')
                  } else {
                    try {
                      Notification.requestPermission().then((perm) => {
                        setNotificationPermission(perm as 'granted' | 'denied' | 'default')
                      })
                    } catch {}
                  }
                }}
                variant="ghost"
                size="icon"
                aria-label={notificationPermission === 'granted' ? t('focus.notificationDenied') : t('focus.notificationGranted')}
              >
                <Bell className="h-4 w-4" />
              </Button>
            </div>
          </div>

          {/* Big timer */}
          <div className="flex flex-col items-center justify-center pt-8">
            <div className="relative">
              <svg
                className="w-48 h-48 transform -rotate-90"
                viewBox="0 0 240 240"
              >
                <circle
                  cx="120"
                  cy="120"
                  r="100"
                  stroke="currentColor"
                  strokeWidth="12"
                  fill="none"
                  className="opacity-20"
                />
                <circle
                  cx="120"
                  cy="120"
                  r="100"
                  stroke="currentColor"
                  strokeWidth="12"
                  fill="none"
                  className={`text-teal transition-all duration-1000 ${
                    isFocus ? 'text-teal' : 'text-blue'
                  }`}
                  style={{ strokeDasharray: '628', strokeDashoffset: 628 - (628 * progressPct) / 100 }}
                />
              </svg>
              <div className="absolute inset-0 flex flex-col items-center justify-center">
                <span className="text-6xl font-mono font-bold tracking-tighter">
                  {formatTime(state.timeRemaining)}
                </span>
                <span className="mt-2 text-lg font-semibold capitalize">
                  {phaseLabel(state.phase, t)}
                </span>
                {isFocus && (
                  <span className="mt-1 text-xs text-muted-foreground">
                    {t('focus.setProgress', {
                      done: cycleDisplay,
                      total: totalCycles,
                    })}
                  </span>
                )}
              </div>
            </div>

            <div className="mt-6 flex items-center gap-2">
              <Button
                onClick={state.isRunning ? handlePause : handleStart}
                disabled={state.timeRemaining <= 0}
                variant="default"
                className="px-8"
              >
                {state.isRunning ? (
                  <>
                    <Pause className="h-5 w-5 mr-2" />
                    {t('focus.pauseFocusMode')}
                  </>
                ) : (
                  <>
                    <Play className="h-5 w-5 mr-2" />
                    {t('focus.start')}
                  </>
                )}
              </Button>
              <Button
                onClick={handleSkip}
                variant="outline"
                disabled={state.timeRemaining <= 0 && !state.isRunning}
              >
                <FastForward className="h-5 w-5 mr-2" />
                {t('focus.complete')}
              </Button>
              <Button
                onClick={handleReset}
                variant="ghost"
              >
                <RefreshCw className="h-5 w-5 mr-2" />
                {t('focus.reset')}
              </Button>
            </div>
          </div>

          {/* Durations editor */}
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <AlarmClock className="h-4 w-4" />
                {t('focus.durationsLabel')}
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              {[
                { phase: 'focus' as Phase, label: t('focus.phase_focus') },
                { phase: 'shortBreak' as Phase, label: t('focus.phase_short_break') },
                { phase: 'longBreak' as Phase, label: t('focus.phase_long_break') },
              ].map(({ phase, label }) => {
                const isEditing = editing === phase
                const minutes = state.durations[phase]
                return (
                  <div
                    key={phase}
                    className="flex items-center justify-between gap-3 p-2 rounded border border-transparent hover:border-muted/50"
                  >
                    <span className="text-sm font-medium">{label}</span>
                    {isEditing ? (
                      <Input
                        type="number"
                        min="1"
                        max="120"
                        value={minutes}
                        onChange={(e) =>
                          handleDurationChange(phase, e.target.value)
                        }
                        onBlur={handleCancelEditing}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') handleCancelEditing()
                        }}
                        className="w-20 text-center"
                      />
                    ) : (
                      <span className="text-sm text-muted-foreground">
                        {minutes} min
                      </span>
                    )}
                    <Button
                      onClick={() => handleStartEditing(phase)}
                      variant="ghost"
                      size="icon"
                      className="h-8 w-8 p-0"
                      disabled={isEditing}
                    >
                      <span className="sr-only">
                        {isEditing ? t('focus.cancel') : t('focus.enterFocusMode')}
                      </span>
                    </Button>
                  </div>
                )
              })}
            </CardContent>
          </Card>

          {/* Progress */}
          <div className="space-y-2">
            <div className="flex justify-between text-sm">
              <span className="text-muted-foreground">
                {t('focus.cyclesCompleted', { count: state.cycleCount })}
              </span>
              <span className="font-medium">
                {state.cycleCount}/{totalCycles}
              </span>
            </div>
            <div className="w-full bg-muted/50 rounded-full h-2">
              <div
                className={`bg-teal h-2 rounded-full transition-all duration-1000`}
                style={{ width: `${Math.min(100, (state.cycleCount / totalCycles) * 100)}%` }}
              />
            </div>
          </div>
        </div>
      </div>
    </AppShell>
  )
}
