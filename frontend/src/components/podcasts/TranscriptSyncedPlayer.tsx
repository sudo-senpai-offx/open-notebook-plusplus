'use client'

import { useCallback, useEffect, useRef, useState } from 'react'

import { Speaker } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import { ScrollArea } from '@/components/ui/scroll-area'
import { resolvePodcastAssetUrl } from '@/lib/api/podcasts'
import type { PodcastSegment } from '@/lib/types/podcasts'
import { cn } from '@/lib/utils'
import { useTranslation } from '@/lib/hooks/use-translation'

interface TranscriptSyncedPlayerProps {
  audioUrl?: string | null
  segments: PodcastSegment[]
  className?: string
}

function formatTimestamp(ms: number): string {
  const totalSeconds = Math.floor(ms / 1000)
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  return `${minutes}:${seconds.toString().padStart(2, '0')}`
}

export function TranscriptSyncedPlayer({
  audioUrl,
  segments,
  className,
}: TranscriptSyncedPlayerProps) {
  const { t, language } = useTranslation()
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [currentTime, setCurrentTime] = useState(0)
  const [activeSegmentIndex, setActiveSegmentIndex] = useState<number | null>(
    null
  )
  const [isPlaying, setIsPlaying] = useState(false)
  const [duration, setDuration] = useState(0)
  const [volume, setVolume] = useState(1)
  const [isMuted, setIsMuted] = useState(false)
  const lastAnnouncedIndexRef = useRef<number | null>(null)

  const sortedSegments = useCallback(() => {
    return [...segments].sort((a, b) => a.start_ms - b.start_ms)
  }, [segments])

  const handleTimeUpdate = useCallback(() => {
    const audio = audioRef.current
    if (!audio) return
    const time = audio.currentTime
    setCurrentTime(time)

    const timeMs = time * 1000
    const segs = sortedSegments()
    let foundIndex: number | null = null
    for (let i = 0; i < segs.length; i++) {
      if (segs[i].start_ms <= timeMs && timeMs < segs[i].end_ms) {
        foundIndex = i
        break
      }
    }
    if (foundIndex !== null && foundIndex !== lastAnnouncedIndexRef.current) {
      setActiveSegmentIndex(foundIndex)
      lastAnnouncedIndexRef.current = foundIndex
      // Auto-scroll the active segment into view
      const el = containerRef.current?.querySelector(
        `[data-segment-index="${foundIndex}"]`
      )
      if (el instanceof HTMLElement) {
        el.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
      }
    }
  }, [sortedSegments])

  const handleLoadedMetadata = useCallback(() => {
    const audio = audioRef.current
    if (audio) {
      setDuration(audio.duration)
    }
  }, [])

  const handlePlay = useCallback(() => setIsPlaying(true), [])
  const handlePause = useCallback(() => setIsPlaying(false), [])

  const handleSeekToSegment = useCallback(
    (startMs: number) => {
      const audio = audioRef.current
      if (audio) {
        audio.currentTime = startMs / 1000
        setActiveSegmentIndex(null)
        lastAnnouncedIndexRef.current = null
      }
    },
    []
  )

  const handleTogglePlay = useCallback(() => {
    const audio = audioRef.current
    if (!audio) return
    if (audio.paused) {
      void audio.play()
    } else {
      audio.pause()
    }
  }, [])

  const handleVolumeChange = useCallback(
    (event: React.ChangeEvent<HTMLInputElement>) => {
      const audio = audioRef.current
      if (!audio) return
      const v = parseFloat(event.target.value)
      setVolume(v)
      setIsMuted(v === 0)
      audio.volume = v
      audio.muted = v === 0
    },
    []
  )

  const handleMuteToggle = useCallback(() => {
    const audio = audioRef.current
    if (!audio) return
    const next = !isMuted
    setIsMuted(next)
    audio.muted = next
    if (!next) {
      audio.volume = volume
    }
  }, [isMuted, volume])

  // Resolve audio URL (may be relative, needs auth headers via apiClient)
  // We accept a pre-resolved URL from the parent to avoid double resolution.

  useEffect(() => {
    const audio = audioRef.current
    if (!audio) return

    audio.addEventListener('timeupdate', handleTimeUpdate)
    audio.addEventListener('loadedmetadata', handleLoadedMetadata)
    audio.addEventListener('play', handlePlay)
    audio.addEventListener('pause', handlePause)

    return () => {
      audio.removeEventListener('timeupdate', handleTimeUpdate)
      audio.removeEventListener('loadedmetadata', handleLoadedMetadata)
      audio.removeEventListener('play', handlePlay)
      audio.removeEventListener('pause', handlePause)
    }
  }, [handleTimeUpdate, handleLoadedMetadata, handlePlay, handlePause])

  const segmentsList = sortedSegments()

  return (
    <div className={cn('space-y-4', className)}>
      <div className="rounded-md border bg-card p-3">
        <audio
          ref={audioRef}
          src={audioUrl ?? undefined}
          preload="metadata"
          className="w-full"
        />
        <div className="flex items-center gap-3 mt-2">
          <button
            onClick={handleTogglePlay}
            className="flex items-center justify-center w-8 h-8 rounded-full bg-muted text-muted-foreground hover:bg-muted/80"
            aria-label={isPlaying ? t('common.pause') : t('common.play')}
          >
            {isPlaying ? (
              <Speaker className="h-4 w-4" />
            ) : (
              <Speaker className="h-4 w-4" />
            )}
          </button>
          <div className="flex-1">
            <div className="flex justify-between text-xs text-muted-foreground mb-1">
              <span>{formatTimestamp(currentTime * 1000)}</span>
              <span>{duration > 0 ? formatTimestamp(duration * 1000) : '--:--'}</span>
            </div>
            <input
              type="range"
              min="0"
              max={duration > 0 ? duration : 1}
              value={currentTime}
              onChange={(event) => {
                const audio = audioRef.current
                if (audio) {
                  audio.currentTime = parseFloat(event.target.value)
                }
              }}
              className="w-full h-1 bg-muted rounded-lg appearance-none cursor-pointer accent-foreground"
            />
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={handleMuteToggle}
              className="flex items-center justify-center w-8 h-8 rounded-full bg-muted text-muted-foreground hover:bg-muted/80"
              aria-label={isMuted ? t('common.unmute') : t('common.mute')}
            >
              {isMuted ? (
                <Speaker className="h-4 w-4" />
              ) : (
                <Speaker className="h-4 w-4" />
              )}
            </button>
            <input
              type="range"
              min="0"
              max="1"
              step="0.1"
              value={volume}
              onChange={handleVolumeChange}
              className="w-24 h-1 bg-muted rounded-lg appearance-none cursor-pointer accent-foreground"
            />
          </div>
        </div>
      </div>

      <div className={cn('rounded-md border', className)}>
        <ScrollArea className="h-[300px] w-full">
          <div className="space-y-1 p-2" ref={containerRef}>
            {segmentsList.map((segment, index) => {
              const isActive = activeSegmentIndex === index
              const speaker = segment.speaker_id || t('podcasts.speaker')
              return (
                <div
                  key={index}
                  data-segment-index={index}
                  onClick={() => handleSeekToSegment(segment.start_ms)}
                  className={cn(
                    'rounded border p-2 text-xs cursor-pointer hover:bg-accent hover:text-accent-foreground transition-colors',
                    isActive
                      ? 'bg-accent text-accent-foreground border-accent/50'
                      : 'bg-muted/20 text-muted-foreground border-transparent'
                  )}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault()
                      handleSeekToSegment(segment.start_ms)
                    }
                  }}
                >
                  <div className="flex items-center justify-between gap-2 mb-1">
                    <Badge
                      variant="outline"
                      className={cn(
                        'text-[10px] uppercase tracking-wide',
                        isActive
                          ? 'bg-accent text-accent-foreground border-transparent'
                          : 'bg-muted text-muted-foreground border-transparent'
                      )}
                    >
                      {speaker}
                    </Badge>
                    <span className="font-mono">
                      {formatTimestamp(segment.start_ms)} –{' '}
                      {formatTimestamp(segment.end_ms)}
                    </span>
                  </div>
                  <p className="text-[11px] leading-tight whitespace-pre-wrap">
                    {segment.text}
                  </p>
                </div>
              )
            })}
          </div>
        </ScrollArea>
      </div>
    </div>
  )
}
