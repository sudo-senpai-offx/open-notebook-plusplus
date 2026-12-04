"""
Style scorer API router (Commit 16).

Hybrid local stylometric + regulated style scoring:
- POST   /api/style/profiles                 — create a style profile (baseline fingerprint computed from reference exemplars)
- GET    /api/style/profiles                 — list profiles for a user (?user_id=)
- GET    /api/style/profiles/{id}            — get a profile
- POST   /api/style/profiles/{id}/calibrate  — re-calibrate with new exemplars
- POST   /api/style/score                    — score a draft against a profile
- GET    /api/style/runs                     — list score runs for a profile (?profile_id=)
- GET    /api/style/runs/{id}                — get a score run

Scoring is zero-cost by default: deterministic local stylometrics plus a
single-shot regulated LLM rubric pass
(send_via_regulated_pipeline(requires_single_shot=True)).
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel

from open_notebook.domain.style import (
    StyleProfile,
    StyleScoreRun,
)
from open_notebook.exceptions import InvalidInputError, NotFoundError
from open_notebook.services.style_scorer_service import StyleScorerService

router = APIRouter(prefix="/style", tags=["style"])


# ── Request/Response models ────────────────────────────────────────────

class ProfileCreateRequest:
    pass  # validated inline below


class ProfileCreate(BaseModel):
    user_id: str
    name: str
    reference_texts: List[str]
    rubric_dimensions: Optional[List[str]] = None
    description: Optional[str] = None


class ProfileResponse(BaseModel):
    id: Optional[str]
    user_id: str
    name: str
    description: Optional[str]
    reference_texts: List[str]
    baseline_fingerprint: dict
    rubric_dimensions: List[str]
    created: Optional[str]
    updated: Optional[str]


class CalibrateRequest(BaseModel):
    exemplar_texts: List[str]
    rubric_dimensions: Optional[List[str]] = None


class ScoreRequest(BaseModel):
    profile_id: str
    draft_text: str


class ScoreResponse(BaseModel):
    id: Optional[str]
    profile_id: str
    overall_score: float
    dimension_scores: dict
    baseline_comparison: dict
    rubric_evaluation: dict
    rewrite_deltas: List[str]
    telemetry: dict
    created: Optional[str]


class RunResponse(BaseModel):
    id: Optional[str]
    profile_id: str
    overall_score: float
    dimension_scores: dict
    baseline_comparison: dict
    rubric_evaluation: dict
    rewrite_deltas: List[str]
    telemetry: dict
    created: Optional[str]


# ── Helpers ────────────────────────────────────────────────────────────

def _profile_response(profile: StyleProfile) -> ProfileResponse:
    return ProfileResponse(
        id=profile.id,
        user_id=profile.user_id,
        name=profile.name,
        description=profile.description,
        reference_texts=profile.reference_texts,
        baseline_fingerprint=profile.baseline_fingerprint.model_dump(),
        rubric_dimensions=profile.rubric_dimensions,
        created=profile.created.isoformat() if profile.created else None,
        updated=profile.updated.isoformat() if profile.updated else None,
    )


def _run_response(run: StyleScoreRun) -> RunResponse:
    return RunResponse(
        id=run.id,
        profile_id=run.profile_id,
        overall_score=run.overall_score,
        dimension_scores=run.dimension_scores,
        baseline_comparison=run.baseline_comparison,
        rubric_evaluation=run.rubric_evaluation,
        rewrite_deltas=run.rewrite_deltas,
        telemetry=run.telemetry,
        created=run.created.isoformat() if run.created else None,
    )


# ── Profiles ───────────────────────────────────────────────────────────


@router.post("/profiles", response_model=ProfileResponse)
async def create_profile(payload: ProfileCreate):
    """Create a style profile from reference exemplars. The deterministic
    baseline stylometric fingerprint is computed locally (zero LLM cost)."""
    try:
        profile = await StyleScorerService.create_profile(
            user_id=payload.user_id,
            name=payload.name,
            reference_texts=payload.reference_texts,
            rubric_dimensions=payload.rubric_dimensions,
            description=payload.description,
        )
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.error(f"Create style profile failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create style profile")
    return _profile_response(profile)


@router.get("/profiles", response_model=List[ProfileResponse])
async def list_profiles(user_id: str = Query(..., description="User ID")):
    """List a user's style profiles."""
    try:
        profiles = await StyleScorerService.list_profiles(user_id=user_id)
    except Exception as e:  # noqa: BLE001
        logger.error(f"List style profiles failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list style profiles")
    return [_profile_response(p) for p in profiles]


@router.get("/profiles/{profile_id}", response_model=ProfileResponse)
async def get_profile(profile_id: str):
    """Get a single style profile."""
    try:
        profile = await StyleScorerService.get_profile(profile_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Style profile not found")
    except Exception as e:  # noqa: BLE001
        logger.error(f"Get style profile failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to get style profile")
    return _profile_response(profile)


@router.post("/profiles/{profile_id}/calibrate", response_model=ProfileResponse)
async def calibrate_profile(profile_id: str, payload: CalibrateRequest):
    """Re-calibrate a profile: replace reference exemplars and recompute the
    deterministic baseline fingerprint."""
    try:
        profile = await StyleScorerService.calibrate_profile(
            profile_id,
            exemplar_texts=payload.exemplar_texts,
            rubric_dimensions=payload.rubric_dimensions,
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Style profile not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.error(f"Calibrate style profile failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to calibrate style profile")
    return _profile_response(profile)


# ── Scoring ────────────────────────────────────────────────────────────

@router.post("/score", response_model=ScoreResponse)
async def score_draft(payload: ScoreRequest):
    """Score a draft against a style profile.

    Hybrid scoring: deterministic local stylometric deltas (draft vs profile
    baseline) plus a single-shot regulated LLM rubric pass for semantic/tone
    evaluation. Returns actionable rewrite deltas.
    """
    try:
        run = await StyleScorerService.score_draft(
            profile_id=payload.profile_id,
            draft_text=payload.draft_text,
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Style profile not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.error(f"Score draft failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to score draft")
    return ScoreResponse(
        id=run.id,
        profile_id=run.profile_id,
        overall_score=run.overall_score,
        dimension_scores=run.dimension_scores,
        baseline_comparison=run.baseline_comparison,
        rubric_evaluation=run.rubric_evaluation,
        rewrite_deltas=run.rewrite_deltas,
        telemetry=run.telemetry,
        created=run.created.isoformat() if run.created else None,
    )


# ── Runs ───────────────────────────────────────────────────────────────


@router.get("/runs", response_model=List[RunResponse])
async def list_runs(profile_id: str = Query(..., description="Profile ID")):
    """List score runs for a profile."""
    try:
        runs = await StyleScorerService.list_runs(profile_id=profile_id)
    except Exception as e:  # noqa: BLE001
        logger.error(f"List score runs failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list score runs")
    return [_run_response(r) for r in runs]


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(run_id: str):
    """Get a single score run."""
    try:
        run = await StyleScorerService.get_run(run_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Score run not found")
    except Exception as e:  # noqa: BLE001
        logger.error(f"Get score run failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to get score run")
    return _run_response(run)
