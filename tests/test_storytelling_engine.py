"""Unit tests for the regulated storytelling engine (Commit 14).

All LLM / database calls are mocked; the engine logic (spine init, divert
budget enforcement, mandatory reconvergence, jump, repair retry) is tested
in isolation.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_notebook.domain.storytelling import (
    StoryBeat,
    StorySession,
)
from open_notebook.services.storytelling_engine import StorytellingEngine

VALID_TONES = {"educational", "dramatic", "investigative", "sci-fi"}


def _fake_llm(text: str, provider: str = "deepseek-web") -> SimpleNamespace:
    return SimpleNamespace(
        ok=True,
        response=text,
        used_provider=provider,
        reasoning_content=None,
    )


def _spine_plan(anchors: int = 4) -> str:
    import json

    plan = {
        "anchors": [
            {
                "anchor_id": f"a_{i}",
                "index": i,
                "title": f"Anchor {i + 1}",
                "summary": f"Summary {i + 1}",
                "required_facts": [f"c_{i:04d}"],
            }
            for i in range(anchors)
        ],
        "premise_summary": "A regulated story spine.",
    }
    return json.dumps(plan)


def _beat_output(title: str = "Beat", beat_type: str = "spine") -> str:
    import json

    return json.dumps(
        {
            "title": title,
            "narrative_text": "Narrative prose here. [c_0001]",
            "choices": [
                {"choice_id": "c1", "label": "Continue", "intent": "advance"},
                {"choice_id": "c2", "label": "Branch", "intent": "divert"},
            ],
            "summary": "Beat summary.",
            "required_facts": ["c_0001"],
        }
    )


class _FakeRepo:
    """In-memory stand-in for repo_create / repo_update / repo_query."""

    def __init__(self) -> None:
        self.created: list = []
        self.updated: list = []
        self.session_rows: dict = {}
        self.beat_rows: dict = {}

    async def create(self, table: str, data: dict):
        rid = f"{table.split('_')[0]}:fake-{len(self.created)}"
        self.created.append((table, data))
        return {"id": rid}

    async def update(self, table: str, rid: str, data: dict):
        self.updated.append((table, rid, data))
        return {"id": rid}

    async def query(self, query_str: str, vars: dict | None = None):
        if "story_session WHERE id" in query_str:
            sid = vars.get("id") if vars else None
            return [self.session_rows.get(sid, {})] if sid in self.session_rows else []
        if "story_beat WHERE session_id" in query_str and "ORDER BY" in query_str:
            sid = vars.get("session_id") if vars else None
            return list(self.beat_rows.get(sid, {}).values())
        if "reference WHERE out" in query_str:
            return [{"id": "source:src1"}]
        return []


@pytest.fixture
def repo():
    return _FakeRepo()


def _install_mocks(repo: _FakeRepo, monkeypatch):
    monkeypatch.setattr(
        "open_notebook.services.storytelling_engine.repo_create", repo.create
    )
    monkeypatch.setattr(
        "open_notebook.services.storytelling_engine.repo_update", repo.update
    )
    monkeypatch.setattr(
        "open_notebook.services.storytelling_engine.repo_query", repo.query
    )


async def test_create_session_uses_hierarchical_summary_then_dense_facts(
    repo, monkeypatch
):
    """Spine init calls the LLM with hierarchical_summary; root beat uses
    dense_facts with [c_xxxx] anchors."""
    _install_mocks(repo, monkeypatch)

    calls = []

    async def fake_send(message, **kwargs):
        calls.append(kwargs.get("artifact_tier"))
        if calls[-1] == "hierarchical_summary":
            return _fake_llm(_spine_plan(4))
        return _fake_llm(_beat_output("Root"))

    monkeypatch.setattr(
        "open_notebook.services.storytelling_engine.send_via_regulated_pipeline",
        fake_send,
    )

    # Source.get returns a source carrying hierarchical_summary + dense_facts.
    fake_src = MagicMock()
    fake_src.artifacts = {
        "hierarchical_summary": "Notebook core concepts.",
        "dense_facts": "[c_0001] Dense fact one.",
    }
    monkeypatch.setattr(
        "open_notebook.services.storytelling_engine.Source",
        MagicMock(get=AsyncMock(return_value=fake_src)),
    )

    session, root_beat = await StorytellingEngine.create_session(
        notebook_id="notebook:nb-1",
        title="Regulated Tale",
        premise="A tale of regulated beats.",
        tone="dramatic",
    )

    # Spine init stored 4 canon anchors; budget starts at 3.
    assert len(session.canon_anchors) == 4
    assert session.remaining_diversion_budget == 3
    assert session.diversion_budget_max == 3
    assert session.current_anchor_index == 0
    assert session.status == "active"
    assert session.active_beat_id == root_beat.id

    # artifact_tier used: hierarchical_summary for spine, dense_facts for beat.
    assert calls[0] == "hierarchical_summary"
    assert calls[1] == "dense_facts"

    # Root beat is a spine beat grounded in dense facts.
    assert root_beat.beat_type == "spine"
    assert "c_0001" in root_beat.narrative_text
    assert root_beat.telemetry["provider_used"] == "deepseek-web"


async def test_divert_budget_exhaustion_forces_reconvergence(
    repo, monkeypatch
):
    """3 diverts consume budget 3->2->1->0; the next advance forces a
    reconverge beat and resets the budget to 3."""
    _install_mocks(repo, monkeypatch)

    beat_counter = {"n": 0}

    async def fake_generate_beat(**kwargs):
        beat_counter["n"] += 1
        b = StoryBeat(
            session_id=kwargs["session_id"],
            parent_beat_id=kwargs.get("parent_beat_id"),
            beat_type=kwargs["beat_type"],
            anchor_id=kwargs["anchor"].get("anchor_id", "a_x"),
            branch_depth=kwargs.get("branch_depth", 0),
            title=f"Beat {beat_counter['n']}",
            narrative_text="x",
            choices=[],
            source_chunk_ids=[],
            telemetry={},
        )
        b.id = f"beat:b{beat_counter['n']}"
        return b

    monkeypatch.setattr(
        StorytellingEngine, "_generate_beat", fake_generate_beat
    )

    async def _noop_update(*a, **k):
        return None

    async def _none_row(cls, *a, **k):
        return None

    async def _empty_summaries(cls, *a, **k):
        return []

    monkeypatch.setattr(StorytellingEngine, "_update_session", _noop_update)
    monkeypatch.setattr(StorytellingEngine, "_fetch_row", _none_row)
    monkeypatch.setattr(
        StorytellingEngine, "_recent_beat_summaries", _empty_summaries
    )

    anchors = [
        {"anchor_id": "a_0", "index": 0, "title": "A", "summary": "s", "required_facts": []},
        {"anchor_id": "a_1", "index": 1, "title": "B", "summary": "s", "required_facts": []},
        {"anchor_id": "a_2", "index": 2, "title": "C", "summary": "s", "required_facts": []},
    ]
    session = StorySession(
        notebook_id="notebook:nb-1",
        title="T",
        premise="P",
        tone="dramatic",
        canon_anchors=anchors,
    )
    repo.session_rows["session:s1"] = session.model_dump()

    with patch.object(
        StorytellingEngine, "get_session", AsyncMock(return_value=session)
    ):
        # Divert 3 times: 3 -> 2 -> 1 -> 0.
        s1, _ = await StorytellingEngine.divert_beat("session:s1")
        assert s1.remaining_diversion_budget == 2
        s2, _ = await StorytellingEngine.divert_beat("session:s1")
        assert s2.remaining_diversion_budget == 1
        s3, _ = await StorytellingEngine.divert_beat("session:s1")
        assert s3.remaining_diversion_budget == 0
        assert s3.reconvergence_target_anchor_id == "a_1"

        # Budget exhausted: next advance forces reconverge and resets to 3.
        s4, beat = await StorytellingEngine.advance_beat("session:s1")
        assert beat.beat_type == "reconverge"
        assert s4.remaining_diversion_budget == 3
        assert s4.reconvergence_target_anchor_id is None
        assert s4.current_anchor_index == 2  # advanced past target a_1 to a_2


async def test_jump_resets_budget_and_index(repo, monkeypatch):
    """jump(target_anchor_id) resets diversion budget, moves the anchor index
    and emits a jump bridge beat."""
    _install_mocks(repo, monkeypatch)

    async def fake_generate_beat(**kwargs):
        b = StoryBeat(
            session_id=kwargs["session_id"],
            parent_beat_id=kwargs.get("parent_beat_id"),
            beat_type=kwargs["beat_type"],
            anchor_id=kwargs["anchor"].get("anchor_id", "a_x"),
            branch_depth=kwargs.get("branch_depth", 0),
            title="Jump",
            narrative_text="jumped",
            choices=[],
            source_chunk_ids=[],
            telemetry={},
        )
        b.id = "beat:jump"
        return b

    monkeypatch.setattr(
        StorytellingEngine, "_generate_beat", fake_generate_beat
    )

    async def _noop_update(*a, **k):
        return None

    monkeypatch.setattr(StorytellingEngine, "_update_session", _noop_update)

    anchors = [
        {"anchor_id": "a_0", "index": 0, "title": "A", "summary": "s", "required_facts": []},
        {"anchor_id": "a_2", "index": 2, "title": "C", "summary": "s", "required_facts": []},
    ]
    session = StorySession(
        notebook_id="notebook:nb-1",
        title="T",
        premise="P",
        tone="dramatic",
        canon_anchors=anchors,
        current_anchor_index=0,
        remaining_diversion_budget=0,  # pretends budget was spent
        reconvergence_target_anchor_id="a_2",
    )
    repo.session_rows["session:s1"] = session.model_dump()

    with patch.object(
        StorytellingEngine, "get_session", AsyncMock(return_value=session)
    ):
        s, beat = await StorytellingEngine.jump_beat("session:s1", "a_2")

    assert beat.beat_type == "jump"
    assert s.current_anchor_index == 1  # index of a_2
    assert s.remaining_diversion_budget == 3  # reset
    assert s.reconvergence_target_anchor_id is None


async def test_llm_repair_retry_on_malformed_json(repo, monkeypatch):
    """Malformed LLM JSON triggers one targeted repair retry and then
    validates successfully."""
    _install_mocks(repo, monkeypatch)

    call_count = {"n": 0}

    async def fake_send(message, **kwargs):
        call_count["n"] += 1
        tier = kwargs.get("artifact_tier")
        if call_count["n"] == 1 and tier == "hierarchical_summary":
            # Malformed JSON on the first spine attempt → triggers repair.
            return _fake_llm("{not valid json!!!")
        if tier == "hierarchical_summary":
            return _fake_llm(_spine_plan(4))
        return _fake_llm(_beat_output("Root"))

    monkeypatch.setattr(
        "open_notebook.services.storytelling_engine.send_via_regulated_pipeline",
        fake_send,
    )
    monkeypatch.setattr(
        "open_notebook.services.storytelling_engine.Source",
        MagicMock(
            get=AsyncMock(
                return_value=MagicMock(
                    artifacts={"hierarchical_summary": "h", "dense_facts": "[c_0001] f"}
                )
            ),
        ),
    )
    monkeypatch.setattr(
        "open_notebook.services.storytelling_engine.repo_query",
        AsyncMock(return_value=[{"id": "source:src1"}]),
    )

    session, beat = await StorytellingEngine.create_session(
        notebook_id="notebook:nb-1", title="T", premise="P"
    )
    # Original malformed spine attempt + one repair + root-beat generation.
    assert call_count["n"] == 3
    assert beat.beat_type == "spine"
    assert beat.title == "Root"


def test_invalid_tone_rejected():
    with pytest.raises(Exception):
        StorySession(
            notebook_id="nb:1",
            title="T",
            premise="P",
            tone="not-a-real-tone",
        )
