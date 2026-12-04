"""Unit tests for the hybrid local stylometric + regulated style scorer (Commit 16).

Deterministic stylometrics are tested directly (zero LLM, zero DB).
Profile CRUD and scoring mock repo_create/repo_query/repo_update and
send_via_regulated_pipeline, mirroring test_storytelling_engine.py.
"""

from types import SimpleNamespace

import pytest

from open_notebook.domain.style import (
    StyleProfile,
    StyleScoreRun,
    StylometricFingerprint,
)
from open_notebook.services.style_scorer_service import (
    StyleScorerService,
    compare_fingerprints,
    compute_stylometric_fingerprint,
)


class _FakeRepo:
    """In-memory stand-in for repo_create / repo_update / repo_query."""

    def __init__(self) -> None:
        self.created: list = []
        self.updated: list = []
        self.rows: dict = {}

    async def create(self, table: str, data: dict):
        rid = f"{table.split('_')[0]}:fake-{len(self.created)}"
        self.created.append((table, data))
        return {"id": rid}

    async def update(self, table: str, rid: str, data: dict):
        self.updated.append((table, rid, data))
        return {"id": rid}

    async def query(self, query_str: str, vars: dict | None = None):
        if "style_profile WHERE id" in query_str:
            rid = vars.get("id") if vars else None
            return [self.rows.get(rid, {})] if rid in self.rows else []
        if "style_profile WHERE user_id" in query_str:
            uid = vars.get("user_id") if vars else None
            return [r for r in self.rows.values() if r.get("user_id") == uid]
        if "style_score_run WHERE profile_id" in query_str:
            pid = vars.get("profile_id") if vars else None
            return [r for r in self.rows.values() if r.get("profile_id") == pid]
        if "style_score_run WHERE id" in query_str:
            rid = vars.get("id") if vars else None
            return [self.rows.get(rid, {})] if rid in self.rows else []
        return []


@pytest.fixture
def repo():
    return _FakeRepo()


def _install_mocks(repo: _FakeRepo, monkeypatch):
    monkeypatch.setattr(
        "open_notebook.services.style_scorer_service.repo_create", repo.create
    )
    monkeypatch.setattr(
        "open_notebook.services.style_scorer_service.repo_update", repo.update
    )
    monkeypatch.setattr(
        "open_notebook.services.style_scorer_service.repo_query", repo.query
    )


def _fake_llm(text: str, provider: str = "deepseek-web") -> SimpleNamespace:
    return SimpleNamespace(
        ok=True,
        response=text,
        used_provider=provider,
        reasoning_content=None,
    )


def _score_output() -> str:
    import json

    return json.dumps(
        {
            "dimension_scores": {
                "tone_match": 85.0,
                "vocabulary_alignment": 78.0,
                "sentence_rhythm": 80.0,
                "passive_voice": 90.0,
                "readability": 82.0,
                "punctuation_cadence": 88.0,
            },
            "overall_score": 83.0,
            "rationale": "Draft closely matches the exemplar style.",
            "rewrite_suggestions": ["Tighten sentence length variance."],
        }
    )


# ── Deterministic stylometrics (no mocks) ─────────────────────────────


def test_compute_stylometric_fingerprint_returns_all_fields():
    fp = compute_stylometric_fingerprint(
        ["The quick brown fox jumps over the lazy dog. It was a sunny day."]
    )
    assert isinstance(fp, StylometricFingerprint)
    assert fp.sentence_length_mean > 0
    assert fp.type_token_ratio > 0
    assert fp.flesch_kincaid_grade >= 0
    assert 0.0 <= fp.passive_voice_ratio <= 1.0
    assert isinstance(fp.punctuation_distribution, dict)
    assert isinstance(fp.top_ngrams, list)


def test_compute_stylometric_fingerprint_empty_text():
    fp = compute_stylometric_fingerprint([""])
    assert fp.sentence_length_mean == 0.0
    assert fp.type_token_ratio == 0.0


def test_compare_fingerprints_identical_is_100():
    fp = StylometricFingerprint(
        sentence_length_mean=15.0,
        sentence_length_std=3.0,
        type_token_ratio=0.5,
        flesch_kincaid_grade=8.0,
        passive_voice_ratio=0.1,
        punctuation_distribution={".0": 10.0},
    )
    result = compare_fingerprints(fp, fp)
    assert result["overall_style_similarity"] == 100.0
    assert all(v == 100.0 for k, v in result.items() if k != "overall_style_similarity")


def test_compare_fingerprints_different_is_lower():
    a = StylometricFingerprint(
        sentence_length_mean=10.0,
        sentence_length_std=1.0,
        type_token_ratio=0.9,
        flesch_kincaid_grade=12.0,
        passive_voice_ratio=0.0,
        punctuation_distribution={".0": 20.0},
    )
    b = StylometricFingerprint(
        sentence_length_mean=25.0,
        sentence_length_std=6.0,
        type_token_ratio=0.3,
        flesch_kincaid_grade=4.0,
        passive_voice_ratio=0.4,
        punctuation_distribution={".0": 5.0},
    )
    result = compare_fingerprints(a, b)
    assert result["overall_style_similarity"] < 100.0
    assert 0.0 <= result["sentence_length"] <= 100.0


# ── Profile CRUD ──────────────────────────────────────────────────────


async def test_create_profile_computes_baseline_fingerprint(repo, monkeypatch):
    _install_mocks(repo, monkeypatch)
    refs = [
        "She walked slowly through the garden. The roses were red.",
        "He spoke in short, deliberate sentences.",
    ]

    profile = await StyleScorerService.create_profile(
        user_id="user:alice",
        name="Formal Prose",
        reference_texts=refs,
    )

    assert profile.user_id == "user:alice"
    assert profile.name == "Formal Prose"
    assert profile.reference_texts == refs
    assert profile.baseline_fingerprint.sentence_length_mean > 0
    assert profile.id is not None
    assert ("style_profile",) == (repo.created[0][0],)


async def test_create_profile_rejects_empty_references(repo, monkeypatch):
    _install_mocks(repo, monkeypatch)
    with pytest.raises(Exception):
        await StyleScorerService.create_profile(
            user_id="user:alice", name="Empty", reference_texts=[]
        )


async def test_list_profiles_filters_by_user(repo, monkeypatch):
    _install_mocks(repo, monkeypatch)
    p1 = StyleProfile(
        user_id="user:alice",
        name="Alice Profile",
        reference_texts=["ref one."],
    )
    p2 = StyleProfile(
        user_id="user:bob",
        name="Bob Profile",
        reference_texts=["ref two."],
    )
    repo.rows["style_profile:fake-0"] = p1.model_dump()
    repo.rows["style_profile:fake-1"] = p2.model_dump()

    alice = await StyleScorerService.list_profiles(user_id="user:alice")
    bob = await StyleScorerService.list_profiles(user_id="user:bob")

    assert len(alice) == 1
    assert alice[0].name == "Alice Profile"
    assert len(bob) == 1
    assert bob[0].name == "Bob Profile"


async def test_get_profile_not_found(repo, monkeypatch):
    _install_mocks(repo, monkeypatch)
    with pytest.raises(Exception):
        await StyleScorerService.get_profile("style_profile:missing")


# ── Scoring ───────────────────────────────────────────────────────────


async def test_score_draft_hybrid_llm_plus_deterministic(repo, monkeypatch):
    _install_mocks(repo, monkeypatch)

    profile = StyleProfile(
        user_id="user:alice",
        name="Formal",
        reference_texts=["She walked slowly. He spoke softly."],
        baseline_fingerprint=compute_stylometric_fingerprint(
            ["She walked slowly. He spoke softly."]
        ),
    )
    repo.rows["style_profile:fake-0"] = profile.model_dump()

    calls = {"n": 0}

    async def fake_send(message, **kwargs):
        calls["n"] += 1
        return _fake_llm(_score_output())

    monkeypatch.setattr(
        "open_notebook.services.style_scorer_service.send_via_regulated_pipeline",
        fake_send,
    )

    run = await StyleScorerService.score_draft(
        profile_id="style_profile:fake-0",
        draft_text="She strolled gently through the garden. He murmured quietly.",
    )

    assert run.profile_id == "style_profile:fake-0"
    assert 0.0 <= run.overall_score <= 100.0
    assert run.dimension_scores
    assert run.baseline_comparison
    assert run.rubric_evaluation
    assert run.telemetry["provider_used"] == "deepseek-web"
    assert run.id is not None
    # Single-shot LLM call made exactly once (no repair needed).
    assert calls["n"] == 1


async def test_score_draft_repair_retry_on_malformed_json(repo, monkeypatch):
    _install_mocks(repo, monkeypatch)

    profile = StyleProfile(
        user_id="user:alice",
        name="Formal",
        reference_texts=["She walked slowly."],
        baseline_fingerprint=compute_stylometric_fingerprint(
            ["She walked slowly."]
        ),
    )
    repo.rows["style_profile:fake-0"] = profile.model_dump()

    call_count = {"n": 0}

    async def fake_send(message, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return _fake_llm("{not valid json!!!")
        return _fake_llm(_score_output())

    monkeypatch.setattr(
        "open_notebook.services.style_scorer_service.send_via_regulated_pipeline",
        fake_send,
    )

    run = await StyleScorerService.score_draft(
        profile_id="style_profile:fake-0",
        draft_text="Draft text here.",
    )
    # Original malformed + one repair.
    assert call_count["n"] == 2
    assert 0.0 <= run.overall_score <= 100.0


async def test_score_draft_profile_not_found(repo, monkeypatch):
    _install_mocks(repo, monkeypatch)
    with pytest.raises(Exception):
        await StyleScorerService.score_draft(
            profile_id="style_profile:missing",
            draft_text="Draft text.",
        )


async def test_score_draft_empty_text_rejected(repo, monkeypatch):
    _install_mocks(repo, monkeypatch)
    profile = StyleProfile(
        user_id="user:alice",
        name="Formal",
        reference_texts=["ref."],
        baseline_fingerprint=compute_stylometric_fingerprint(["ref."]),
    )
    repo.rows["style_profile:fake-0"] = profile.model_dump()
    with pytest.raises(Exception):
        await StyleScorerService.score_draft(
            profile_id="style_profile:fake-0",
            draft_text="   ",
        )


# ── List runs ─────────────────────────────────────────────────────────


async def test_list_runs_filters_by_profile(repo, monkeypatch):
    _install_mocks(repo, monkeypatch)
    r1 = StyleScoreRun(
        profile_id="prof:1",
        draft_text="draft one",
        overall_score=80.0,
    )
    r2 = StyleScoreRun(
        profile_id="prof:2",
        draft_text="draft two",
        overall_score=90.0,
    )
    repo.rows["style_score_run:fake-0"] = r1.model_dump()
    repo.rows["style_score_run:fake-1"] = r2.model_dump()

    runs = await StyleScorerService.list_runs(profile_id="prof:1")
    assert len(runs) == 1
    assert runs[0].overall_score == 80.0


async def test_get_run_not_found(repo, monkeypatch):
    _install_mocks(repo, monkeypatch)
    with pytest.raises(Exception):
        await StyleScorerService.get_run("style_score_run:missing")


# ── Domain model validation ───────────────────────────────────────────


def test_style_profile_rejects_invalid_rubric_dimension():
    with pytest.raises(Exception):
        StyleProfile(
            user_id="user:alice",
            name="X",
            reference_texts=["ref."],
            rubric_dimensions=["not_a_real_dimension"],
        )


def test_style_score_run_clamps_score():
    with pytest.raises(Exception):
        StyleScoreRun(
            profile_id="prof:1",
            draft_text="draft",
            overall_score=150.0,
        )
