import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest'
import { act, render, screen, fireEvent } from '@testing-library/react'
import { TranscriptSyncedPlayer } from './TranscriptSyncedPlayer'

const SEGMENTS = [
  {
    id: 'seg-1',
    episode_id: 'ep-1',
    speaker_id: 'HOST',
    text: 'Welcome to the show.',
    audio_path: 'episodes/ep-1/segment_0.mp3',
    start_ms: 0,
    end_ms: 5000,
  },
  {
    id: 'seg-2',
    episode_id: 'ep-1',
    speaker_id: 'GUEST',
    text: 'Thanks for having me.',
    audio_path: 'episodes/ep-1/segment_1.mp3',
    start_ms: 5000,
    end_ms: 10000,
  },
  {
    id: 'seg-3',
    episode_id: 'ep-1',
    speaker_id: 'HOST',
    text: 'Let us get started.',
    audio_path: 'episodes/ep-1/segment_2.mp3',
    start_ms: 10000,
    end_ms: 15000,
  },
]

// Track the currentTime of the audio element via a controllable property
let currentTimeValue = 0

// Override HTMLAudioElement.prototype to control currentTime
const originalDescriptor = Object.getOwnPropertyDescriptor(
  HTMLAudioElement.prototype,
  'currentTime',
)

beforeEach(() => {
  currentTimeValue = 0
  Object.defineProperty(HTMLAudioElement.prototype, 'currentTime', {
    get() {
      return currentTimeValue
    },
    set(v: number) {
      currentTimeValue = v
    },
    configurable: true,
  })
  // jsdom does not implement scrollIntoView
  HTMLElement.prototype.scrollIntoView = vi.fn()
})

afterEach(() => {
  if (originalDescriptor) {
    Object.defineProperty(
      HTMLAudioElement.prototype,
      'currentTime',
      originalDescriptor,
    )
  }
  delete (HTMLElement.prototype as any).scrollIntoView
  vi.restoreAllMocks()
})

function simulateTimeupdate(currentTime: number) {
  currentTimeValue = currentTime
  const audio = document.querySelector('audio')
  if (audio) {
    audio.dispatchEvent(new Event('timeupdate'))
  }
}

function getAudioElement(): HTMLAudioElement | null {
  return document.querySelector('audio')
}

describe('TranscriptSyncedPlayer', () => {
  it('renders the audio player and segment list', () => {
    render(
      <TranscriptSyncedPlayer
        audioUrl="http://localhost:8000/api/podcasts/episodes/ep-1/audio"
        segments={SEGMENTS}
      />,
    )

    expect(
      screen.getByRole('button', { name: /pause|play/i }),
    ).toBeInTheDocument()
    expect(screen.getAllByText('HOST').length).toBeGreaterThan(0)
    expect(screen.getAllByText('GUEST').length).toBeGreaterThan(0)
    expect(screen.getByText('Welcome to the show.')).toBeInTheDocument()
    expect(screen.getByText('0:00 – 0:05')).toBeInTheDocument()
    expect(getAudioElement()).not.toBeNull()
  })

  it('highlights the active segment based on currentTime', () => {
    render(
      <TranscriptSyncedPlayer
        audioUrl="http://localhost:8000/api/podcasts/episodes/ep-1/audio"
        segments={SEGMENTS}
      />,
    )

    // Move to within seg 1 (0ms <= 2500ms < 5000ms)
    act(() => {
      simulateTimeupdate(2.5)
    })

    const activeEl = screen.getByText('Welcome to the show.').closest('div')
    expect(activeEl).toHaveClass('bg-accent')

    // Move to seg 2 (5000ms <= 7500ms < 10000ms)
    act(() => {
      simulateTimeupdate(7.5)
    })

    expect(screen.getByText('Thanks for having me.').closest('div')).toHaveClass(
      'bg-accent',
    )
    expect(screen.getByText('Welcome to the show.').closest('div')).not.toHaveClass(
      'bg-accent',
    )
  })

  it('seeks audio when a segment row is clicked', () => {
    render(
      <TranscriptSyncedPlayer
        audioUrl="http://localhost:8000/api/podcasts/episodes/ep-1/audio"
        segments={SEGMENTS}
      />,
    )

    // Click the second segment (start_ms = 5000 -> seek to 5 seconds)
    fireEvent.click(screen.getByText('Thanks for having me.').closest('div')!)

    const audio = getAudioElement()
    expect(audio?.currentTime).toBe(5)
  })

  it('seeks audio when a segment row is activated via keyboard', () => {
    render(
      <TranscriptSyncedPlayer
        audioUrl="http://localhost:8000/api/podcasts/episodes/ep-1/audio"
        segments={SEGMENTS}
      />,
    )

    const seg3 = screen.getByText('Let us get started.').closest('div')!
    fireEvent.keyDown(seg3, { key: 'Enter' })

    const audio = getAudioElement()
    expect(audio?.currentTime).toBe(10)
  })

  it('displays speaker badge and MM:SS timestamps', () => {
    render(
      <TranscriptSyncedPlayer
        audioUrl="http://localhost:8000/api/podcasts/episodes/ep-1/audio"
        segments={SEGMENTS}
      />,
    )

    expect(screen.getByText('0:00 – 0:05')).toBeInTheDocument()
    expect(screen.getByText('0:05 – 0:10')).toBeInTheDocument()
    expect(screen.getByText('0:10 – 0:15')).toBeInTheDocument()
  })
})
