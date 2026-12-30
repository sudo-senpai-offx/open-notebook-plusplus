# ON++ Donor — Dead Feature Restoration Spec

Generated during v1.4.1 dead-page cleanup. This document lists every
frontend page, component, API, hook, and type that was deleted because it
had no corresponding backend route. It is the restoration blueprint: if you
decide to pivot from the differentiator path (P1 browser core + Anki
export) to the completeness path (feature parity), this is what needs to
be rebuilt — and what backend routes each one requires.

## Deleted pages (14)

| Page path | Backend route needed | i18n keys used | Status |
|-----------|---------------------|----------------|--------|
| `/assessments` | `GET/POST /api/assessment` (none exist) | `assessmentCreateFailed`, `assessmentCreated`, `assessmentDesc`, `assessmentInput`, `assessmentTitle`, `assessmentType` | **No backend** |
| `/dynamic-course` | `POST /api/dynamic-course` (none exist) | `courses.createCourse` | **No backend** |
| `/focus` | none (timer only) | `focus.*` keys | **Frontend-only** |
| `/podcasts` | podcast API endpoints (none exist) | `podcasts.*` keys | **No backend** |
| `/settings/sync` | sync endpoints (none exist) | — | **No backend** |
| `/social` | social API endpoints (none exist) | `social.*` keys | **No backend** |
| `/socials` | social API endpoints (none exist) | `socials.*` keys | **No backend** |
| `/storytelling` | storytelling API (none exist) | `storytelling.*` keys | **No backend** |
| `/study` | study API endpoints (none exist) | `study.*` keys | **No backend** |
| `/study/today` | study API endpoints (none exist) | — | **No backend** |
| `/style-scorer` | style API endpoints (none exist) | `style_scorer.*` keys | **No backend** |
| `/timetable` | timetable API endpoints (none exist) | `timetableTitle`, `timetableDesc` | **No backend** |
| `/training` | training API (none exist) | `training.*` keys | **No backend** |
| `/voice-packs` | voice API endpoints (none exist) | — | **No backend** |

## Deleted components (27)

| Component | Depends on | Notes |
|-----------|-----------|-------|
| `AssessmentInput` | assessment API | No backend |
| `FocusTimer` / `FocusTimer.test` | timer logic only | Frontend-only |
| `ContentSelectionPanel` | podcast API | No backend |
| `EpisodeCard` / `EpisodeCard.test` | podcast API | No backend |
| `EpisodeProfilesPanel` | podcast API | No backend |
| `EpisodesTab` | podcast API | No backend |
| `GeneratePodcastDialog` | podcast API | No backend |
| `PodcastStudio` | podcast API | No backend |
| `SpeakerProfilesPanel` | podcast API | No backend |
| `TemplatesTab` | podcast API | No backend |
| `TranscriptSyncedPlayer` | podcast API | No backend |
| `EpisodeProfileFormDialog` | podcast API | No backend |
| `SpeakerProfileFormDialog` | podcast API | No backend |
| `generate-podcast-selection.ts` | podcast API | No backend |
| `StudyDashboard` / `StudyDashboard.test` | study API | No backend |

## Deleted API clients (7)

| File | Backend routes needed |
|------|---------------------|
| `src/lib/api/podcasts.ts` | podcast CRUD, episode generation |
| `src/lib/api/social.ts` | social account CRUD |
| `src/lib/api/storytelling.ts` | storytelling sessions, beats |
| `src/lib/api/style.ts` | style profiles, scoring |
| `src/lib/api/training.ts` | model training |
| `src/lib/hooks/use-podcasts.ts` | podcast hooks |
| `src/lib/hooks/use-social.ts` | social hooks |
| `src/lib/hooks/use-storytelling.ts` | storytelling hooks |
| `src/lib/hooks/use-style.ts` | style scorer hooks |

## Deleted types (4)

| File | Used by |
|------|---------|
| `src/lib/types/podcasts.ts` | podcasts API |
| `src/lib/types/social.ts` | social API |
| `src/lib/types/storytelling.ts` | storytelling API |
| `src/lib/types/style.ts` | style scorer API |

## Backend audit — what routes exist vs. what was deleted

Backend routes that exist (from `src/cmd/mod.rs`):
- `/api/assessment*` — **NONE exist**
- `/api/podcast*` — **NONE exist**
- `/api/social*` — **NONE exist**
- `/api/storytelling*` — **NONE exist**
- `/api/style*` — **NONE exist**
- `/api/training*` — **NONE exist**
- `/api/timetable*` — **NONE exist**
- `/api/voice*` — **NONE exist**
- `/api/flashcards*` — **EXIST** (generate, list, review, due)
- `/api/sources*` — **EXIST** (CRUD, miniflux)
- `/api/notebooks*` — **EXIST** (CRUD)
- `/api/chat*` — **EXIST** (sessions, execute, context)
- `/api/review*` — **NONE** (review is on `/api/flashcards/*`)
- `/api/providers*` — **EXIST** (list, status, circuit-breakers)
- `/api/settings*` — **EXIST** (settings, processing-flags)
- `/api/pseudomedusa/*` — **EXIST** (health, manifests, pipeline, run)

## i18n keys deleted from en-US (for restoration reference)

Keys that were removed from `src/lib/locales/en-US/index.ts` during
locale cleanup and may need to be restored:

- `assessmentCreateFailed`, `assessmentCreated`, `assessmentDesc`,
  `assessmentInput`, `assessmentTitle`, `assessmentType`
- `courses.createCourse`
- `focus.currentDurations`, `focus.focusModeActive`, `focus.focusModeDesc`,
  `focus.phase_focus`
- `navigation.podcasts`, `navigation.storytelling`, `navigation.styleScorer`,
  `navigation.training`, `navigation.socials`, `navigation.timetable`
- `podcasts.*` (all podcast keys)
- `social.*`, `socials.*` keys
- `storytelling.*` keys
- `style_scorer.*` keys
- `timetableTitle`, `timetableDesc`
- `training.*` keys
- `voicePacks.*` keys

## Restoration checklist per page

For each page to be restored:

1. **Backend first**: Add route(s) in `onpp-donor/src/cmd/mod.rs`
2. **Backend handler**: Implement handler in `onpp-donor/src/cmd/<domain>.rs`
3. **Database schema**: Add table(s) in `onpp-donor/src/db.rs` if needed
4. **API client**: Create `frontend/src/lib/api/<domain>.ts`
5. **Types**: Create `frontend/src/lib/types/<domain>.ts`
6. **Hooks**: Create `frontend/src/lib/hooks/use-<domain>.ts`
7. **Components**: Create `frontend/src/components/<domain>/`
8. **Page**: Create `frontend/src/app/(dashboard)/<domain>/page.tsx`
9. **Sidebar**: Add nav item to `AppSidebar.tsx`
10. **i18n**: Add keys to `en-US/index.ts` and all 13 non-en-US locales
11. **Tests**: Add Vitest tests for page + API client

## ExperimentalFeature type

If a page is gated behind a feature flag, add it to
`ExperimentalFeature` in `frontend/src/lib/features.ts`.

## Current gate blockers (do not restore until these pass)

| Blocker | Requirement |
|---------|-------------|
| Clean-clone check | `git clone` → `cargo build --release` → `cargo test --release` → `docker compose up` → `curl /api/health` on a stranger's machine |
| `cargo audit` | CVE advisory DB check — needs network |
| `cargo clippy --release -- -D warnings` | Pre-existing warnings only |

## Restoration order recommendation

If you pivot to the completeness path, restore in this order:

1. **`/study` + `/study/today`** — closest to the flashcard review flow
2. **`/podcasts`** — uses existing `EpisodeProfilesPanel`, `TemplatesTab`
3. **`/storytelling`** — uses existing `AuthorCard`
4. **`/style-scorer`** — uses existing `StyleScorerPage`
5. **`/assessments`** — standalone quiz feature
6. **`/timetable`** — scheduling feature
7. **`/training`** — model training
8. **`/social` + `/socials`** — social media import
9. **`/settings/sync`** — sync settings
10. **`/voice-packs`** — voice configuration
11. **`/dynamic-course`** — course generation
12. **`/focus`** — focus timer (frontend-only, easiest)

## Warning

Restoring all 14 pages is a **major scope expansion**. It reopens the
freeze and directly competes with Anki/StudyCheetah/Knowlio on their
own turf. The audit's position was that ON++'s differentiator is the
lecture → source-linked cards path on a cheap phone (P1 browser core +
Anki export), not feature breadth.

Restore only if you've explicitly decided to pivot to the completeness
path — and restore one page at a time, verifying each against its
backend route before moving to the next.
