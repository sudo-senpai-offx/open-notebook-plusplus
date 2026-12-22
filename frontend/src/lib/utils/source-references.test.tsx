import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { formatPageBadge } from './source-references'
import { CitationCard } from '@/components/sources/CitationCard'

describe('formatPageBadge', () => {
  it('returns null for undefined', () => {
    expect(formatPageBadge(undefined)).toBeNull()
  })

  it('returns null for null', () => {
    expect(formatPageBadge(null)).toBeNull()
  })

  it('returns null for 0', () => {
    expect(formatPageBadge(0)).toBeNull()
  })

  it('returns null for negative integers', () => {
    expect(formatPageBadge(-1)).toBeNull()
    expect(formatPageBadge(-100)).toBeNull()
  })

  it('returns null for NaN', () => {
    expect(formatPageBadge(NaN)).toBeNull()
  })

  it('returns null for non-integers', () => {
    expect(formatPageBadge(2.5)).toBeNull()
    expect(formatPageBadge(3.14)).toBeNull()
  })

  it('returns "p. 1" for page 1', () => {
    expect(formatPageBadge(1)).toBe('p. 1')
  })

  it('returns "p. 4" for page 4', () => {
    expect(formatPageBadge(4)).toBe('p. 4')
  })

  it('returns "p. 42" for page 42', () => {
    expect(formatPageBadge(42)).toBe('p. 42')
  })
})

describe('CitationCard (Seam B)', () => {
  const baseCitation = {
    index: 1,
    source_id: 'source:abc123',
    source_title: 'The Long Now',
    excerpt: 'A sample excerpt from the source document.',
  }

  it('renders "p. N" badge for positive page_number', () => {
    render(<CitationCard citation={{ ...baseCitation, page_number: 3 }} />)
    expect(screen.getByText('p. 3')).toBeInTheDocument()
  })

  it('renders "p. 1" badge for page_number 1', () => {
    render(<CitationCard citation={{ ...baseCitation, page_number: 1 }} />)
    expect(screen.getByText('p. 1')).toBeInTheDocument()
  })

  it('hides badge when page_number is null', () => {
    render(<CitationCard citation={{ ...baseCitation, page_number: null }} />)
    expect(screen.queryByText(/p\.\s*\d/)).not.toBeInTheDocument()
  })

  it('hides badge when page_number is 0', () => {
    render(<CitationCard citation={{ ...baseCitation, page_number: 0 }} />)
    expect(screen.queryByText(/p\.\s*\d/)).not.toBeInTheDocument()
  })

  it('hides badge when page_number is missing', () => {
    render(<CitationCard citation={{ ...baseCitation, page_number: undefined }} />)
    expect(screen.queryByText(/p\.\s*\d/)).not.toBeInTheDocument()
  })

  it('renders source title', () => {
    render(<CitationCard citation={{ ...baseCitation, page_number: 5 }} />)
    expect(screen.getByText('The Long Now')).toBeInTheDocument()
  })

  it('renders excerpt', () => {
    render(<CitationCard citation={{ ...baseCitation, page_number: 2 }} />)
    expect(screen.getByText('A sample excerpt from the source document.')).toBeInTheDocument()
  })

  it('falls back to "Untitled source" when title is missing', () => {
    render(<CitationCard citation={{ ...baseCitation, source_title: null, page_number: 4 }} />)
    expect(screen.getByText('Untitled source')).toBeInTheDocument()
  })
})
