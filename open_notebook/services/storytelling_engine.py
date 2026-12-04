"""
Regulated storytelling engine (Commit 14).

Implements a controlled "spine + divert/jump + reconvergence" narrative
engine that runs through ``send_via_regulated_pipeline`` (zero-cost
providers: Google AI Mode / DeepSeek Web) so every beat is generated within
free-tier single-turn limits.

Spine planning uses each notebook source's ``hierarchical_summary`` (~10%
size). Beat prose uses ``dense_facts`` (~30% size, preserving ``[c_xxxx]``
chunk anchors) plus a rolling window of the last 3 beat summaries, so every
beat stays grounded and compact.

Every LLM call returns Pydantic-structured output (``SpinePlanOutput`` /
``BeatOutput``) with markdown-fence stripping and one targeted repair retry
on validation failure, mirroring the Commit 10 podcast script service and
Commit 8 course pipeline patterns.

Deterministic divert / jump & reconvergence:
* ``divert`` spawns a side-branch beat, decrements ``remaining_diversion
  _budget`` and records the reconvergence target anchor.
* When the budget reaches 0 the engine rejects further diverts and forces
  the next advance to be a ``reconverge`` beat back onto the target anchor,
  then resets the budget to ``diversion_budget_max`` (default 3).
* ``jump`` warps to a specific canon anchor, resets the budget and emits a
  ``jump`` bridge beat so continuity never breaks.
"""

from __future__ import annotations

import time as _time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from open_notebook.ai.regulated_pipeline import send_via_regulated_pipeline
from open_notebook.database.repository import (
    repo_create,
    repo_delete,
    repo_query,
    repo_update,
)
from open_notebook.domain.notebook import Source
from open_notebook.domain.storytelling import (
    DEFAULT_DIVERSION_BUDGET,
    BeatOutput,
    SpinePlanOutput,
    StoryBeat,
    StorySession,
)
from open_notebook.exceptions import InvalidInputError, NotFoundError


def _diversion_budget_max() -> int:
    """Commit 18: live storytelling_diversion_budget_max override from runtime
    settings (falls back to DEFAULT_DIVERSION_BUDGET = 3)."""
    try:
        from open_notebook.services.runtime_settings import (
            get_runtime_settings_sync,
        )

        return int(get_runtime_settings_sync().storytelling_diversion_budget_max)
    except Exception:  # noqa: BLE001
        return DEFAULT_DIVERSION_BUDGET


def _strip_markdown_fences(text: str) -> str:
    """Strip ```json / ``` markdown fences from a model response."""
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        start = 1
        end = start
        while end < len(lines) and not lines[end].strip().startswith("```"):
            end += 1
        if end < len(lines):
            return "\n".join(lines[start:end]).strip()
    first_brace = text.find("{")
    first_bracket = text.find("[")
    first = -1
    if first_brace != -1 and first_bracket != -1:
        first = min(first_brace, first_bracket)
    elif first_brace != -1:
        first = first_brace
    elif first_bracket != -1:
        first = first_bracket
    if first != -1:
        last = max(text.rfind("}"), text.rfind("]"))
        if last > first:
            return text[first : last + 1]
    return text


class _LLMResult:
    """Outcome of a validated regulated LLM call plus telemetry."""

    def __init__(
        self,
        parsed: Any,
        *,
        provider_used: Optional[str],
        artifact_tier_used: Optional[str],
        latency_ms: Optional[int],
        input_chars: Optional[int],
        output_chars: Optional[int],
        reasoning_content: Optional[str],
    ) -> None:
        self.parsed = parsed
        self.provider_used = provider_used
        self.artifact_tier_used = artifact_tier_used
        self.latency_ms = latency_ms
        self.input_chars = input_chars
        self.output_chars = output_chars
        self.reasoning_content = reasoning_content


async def _llm_call(
    system_prompt: str,
    user_prompt: str,
    *,
    output_model: type,
    artifact_tier: str = "dense_facts",
) -> _LLMResult:
    """Single-shot regulated LLM call with Pydantic validation + 1-shot
    targeted repair retry on validation failure."""
    start_ms = _time.monotonic()
    result = await send_via_regulated_pipeline(
        message=user_prompt,
        system_prompt=system_prompt,
        artifact_tier=artifact_tier,
        chain_ids=None,
    )
    latency_ms = int((_time.monotonic() - start_ms) * 1000)
    response_text = result.response or ""
    output_chars = len(response_text)

    if not result.ok:
        raise RuntimeError(
            f"Provider {result.used_provider or 'unknown'} error: "
            f"{result.error or 'All providers failed'}"
        )

    cleaned = _strip_markdown_fences(response_text)

    last_error: Optional[str] = None
    parsed: Optional[Any] = None
    for attempt in range(2):
        try:
            parsed = output_model.model_validate_json(cleaned)
            break
        except Exception as exc:  # noqa: BLE001 (Pydantic ValidationError)
            last_error = str(exc)
            if attempt == 0:
                repair_prompt = (
                    f"{user_prompt}\n\n"
                    f"PREVIOUS OUTPUT FAILED VALIDATION:\n{cleaned}\n\n"
                    f"VALIDATION ERRORS:\n{last_error}\n\n"
                    f"Re-issue a corrected response matching the required JSON schema only."
                )
                try:
                    repair_result = await send_via_regulated_pipeline(
                        message=repair_prompt,
                        system_prompt=system_prompt,
                        artifact_tier=artifact_tier,
                        chain_ids=None,
                    )
                except Exception:  # noqa: BLE001
                    break
                if repair_result.ok and repair_result.response:
                    cleaned = _strip_markdown_fences(repair_result.response)
                    continue
                break

    if parsed is None:
        raise ValueError(
            f"Failed to validate {output_model.__name__}: {last_error}"
        )

    return _LLMResult(
        parsed=parsed,
        provider_used=result.used_provider,
        artifact_tier_used=artifact_tier,
        latency_ms=latency_ms,
        input_chars=len(user_prompt),
        output_chars=output_chars,
        reasoning_content=getattr(result, "reasoning_content", None),
    )


class StorytellingEngine:
    """Service for regulated spine / divert / jump / reconvergence beats."""

    # ── Session CRUD ──────────────────────────────────────────────

    @classmethod
    async def get_session(cls, session_id: str) -> StorySession:
        row = await cls._fetch_row("story_session", session_id)
        if not row:
            raise NotFoundError(f"Story session {session_id} not found")
        return StorySession(**row)

    @classmethod
    async def list_sessions(
        cls, notebook_id: Optional[str] = None
    ) -> List[StorySession]:
        params: Dict[str, Any] = {}
        query = "SELECT * FROM story_session"
        if notebook_id:
            query += " WHERE notebook_id = $notebook_id"
            params["notebook_id"] = notebook_id
        query += " ORDER BY created DESC"
        rows = await repo_query(query, params)
        return [StorySession(**row) for row in rows]

    # ── Beat tree ─────────────────────────────────────────────────

    @classmethod
    async def get_beat_tree(cls, session_id: str) -> List[StoryBeat]:
        """All beats for a session, oldest first (for graph rendering)."""
        rows = await repo_query(
            "SELECT * FROM story_beat WHERE session_id = $session_id "
            "ORDER BY created ASC",
            {"session_id": session_id},
        )
        return [StoryBeat(**row) for row in rows]

    # ── Helpers ───────────────────────────────────────────────────

    @classmethod
    async def _fetch_row(cls, table: str, record_id: str) -> Optional[dict]:
        rows = await repo_query(
            f"SELECT * FROM {table} WHERE id = $id", {"id": record_id}
        )
        return rows[0] if rows else None

    @classmethod
    async def _update_session(cls, session: StorySession) -> None:
        session.updated = datetime.now(timezone.utc)
        await repo_update(
            "story_session",
            session.id,
            session.model_dump(exclude={"id", "created"}),
        )

    @classmethod
    async def _create_beat(cls, beat: StoryBeat) -> StoryBeat:
        data = beat.model_dump(exclude={"id", "created"})
        result = await repo_create("story_beat", data)
        beat.id = str(result.get("id")) if result.get("id") else None
        beat.created = datetime.now(timezone.utc)
        return beat

    @classmethod
    async def _recent_beat_summaries(
        cls, session_id: str, limit: int = 3
    ) -> List[str]:
        rows = await repo_query(
            "SELECT summary FROM story_beat WHERE session_id = $session_id "
            "ORDER BY created DESC LIMIT $limit",
            {"session_id": session_id, "limit": limit},
        )
        return [r.get("summary", "") for r in rows if r.get("summary")]

    @classmethod
    async def _load_notebook_context(
        cls, notebook_id: str
    ) -> Tuple[str, str]:
        """Return (hierarchical_summary, dense_facts) for a notebook's sources.

        hierarchical_summary drives spine planning; dense_facts (with
        [c_xxxx] chunk anchors) drives grounded beat prose.
        """
        rows = await repo_query(
            "SELECT value in FROM reference WHERE out = $notebook_id",
            {"notebook_id": notebook_id},
        )
        source_ids = [
            str(r.get("id")).split(":", 1)[-1]
            for r in rows
            if isinstance(r, dict) and r.get("id")
        ]
        hierarchical_parts: List[str] = []
        dense_parts: List[str] = []
        for source_id in source_ids:
            try:
                src = await Source.get(source_id)
            except NotFoundError:
                continue
            artifacts = src.artifacts or {}
            if artifacts.get("hierarchical_summary"):
                hierarchical_parts.append(str(artifacts["hierarchical_summary"]))
            if artifacts.get("dense_facts"):
                dense_parts.append(str(artifacts["dense_facts"]))
        return (
            "\n\n".join(hierarchical_parts),
            "\n\n".join(dense_parts),
        )

    # ── Spine initialization ──────────────────────────────────────

    @classmethod
    async def create_session(
        cls,
        *,
        notebook_id: str,
        title: str,
        premise: str,
        tone: str = "dramatic",
    ) -> Tuple[StorySession, StoryBeat]:
        """Initialize a session: generate canon anchors (spine) from the
        notebook's hierarchical_summary, persist the session, and generate
        the root spine beat."""
        hierarchical_summary, _ = await cls._load_notebook_context(notebook_id)

        system_prompt = (
            "You are a narrative architect. Given a notebook's hierarchical "
            "summary, design a controlled story spine of 4-6 ordered canon "
            "anchors (milestones). Each anchor needs anchor_id, index, title, "
            "summary, and required_facts. Return only the JSON schema."
        )
        user_prompt = (
            f"Notebook title: {title}\n"
            f"Premise: {premise}\n"
            f"Tone: {tone}\n\n"
            f"Hierarchical summary (notebook core concepts):\n{hierarchical_summary}\n"
        )

        llm = await _llm_call(
            system_prompt,
            user_prompt,
            output_model=SpinePlanOutput,
            artifact_tier="hierarchical_summary",
        )
        plan: SpinePlanOutput = llm.parsed

        anchors = plan.anchors or []
        # Normalize anchor_ids / indexes.
        for i, anchor in enumerate(anchors):
            anchor.setdefault("anchor_id", f"a_{i}")
            anchor.setdefault("index", i)
            anchor.setdefault("title", f"Anchor {i + 1}")
            anchor.setdefault("summary", "")
            anchor.setdefault("required_facts", [])

        session = StorySession(
            notebook_id=notebook_id,
            title=title,
            premise=premise,
            tone=tone,
            canon_anchors=anchors,
            current_anchor_index=0,
            remaining_diversion_budget=_diversion_budget_max(),
            diversion_budget_max=_diversion_budget_max(),
            status="active",
        )
        result = await repo_create(
            "story_session",
            session.model_dump(exclude={"id", "created", "updated"}),
        )
        session.id = str(result.get("id")) if result.get("id") else None

        # Root spine beat for anchor a_0.
        root_anchor = anchors[0] if anchors else {}
        root_beat = await cls._generate_beat(
            session_id=session.id,
            session=session,
            anchor=root_anchor,
            beat_type="spine",
            branch_depth=0,
            custom_prompt=None,
        )
        session.active_beat_id = root_beat.id
        session.updated = datetime.now(timezone.utc)
        await repo_update(
            "story_session",
            session.id,
            session.model_dump(exclude={"id", "created"}),
        )

        return session, root_beat

    # ── Beat generation ───────────────────────────────────────────

    @classmethod
    async def _generate_beat(
        cls,
        *,
        session_id: str,
        session: StorySession,
        anchor: Dict[str, Any],
        beat_type: str,
        branch_depth: int,
        custom_prompt: Optional[str] = None,
        parent_beat_id: Optional[str] = None,
    ) -> StoryBeat:
        """Generate a single beat's prose + choices via the regulated
        pipeline, grounded in dense_facts + rolling beat summaries."""
        _, dense_facts = await cls._load_notebook_context(session.notebook_id)
        recent = await cls._recent_beat_summaries(session_id)
        rolling = "\n".join(f"- {s}" for s in recent) or "(none yet)"

        if custom_prompt:
            user_prompt = custom_prompt
        else:
            user_prompt = (
                f"Notebook premise: {session.premise}\n"
                f"Tone: {session.tone}\n"
                f"Current anchor ({anchor.get('anchor_id', '?')}): "
                f"{anchor.get('title', '')} — {anchor.get('summary', '')}\n"
                f"Required facts: {anchor.get('required_facts', [])}\n\n"
                f"Dense facts (grounding, with [c_xxxx] chunk anchors):\n"
                f"{dense_facts}\n\n"
                f"Recent beat summaries (rolling context):\n{rolling}\n"
            )

        system_prompt = (
            "You are a narrative beat writer. Produce ONE beat of story prose "
            "grounded in the provided dense facts (cite [c_xxxx] chunk anchors "
            "where relevant) and the recent beat summaries. Offer 1-3 choices, "
            "each with choice_id, label, and intent ('advance' to continue the "
            "spine or 'divert' to branch). Return only the JSON schema."
        )

        llm = await _llm_call(
            system_prompt,
            user_prompt,
            output_model=BeatOutput,
            artifact_tier="dense_facts",
        )
        out: BeatOutput = llm.parsed

        telemetry: Dict[str, Any] = {
            "provider_used": llm.provider_used,
            "artifact_tier_used": llm.artifact_tier_used,
            "latency_ms": llm.latency_ms,
            "input_chars": llm.input_chars,
            "output_chars": llm.output_chars,
        }
        if llm.reasoning_content:
            telemetry["reasoning_content"] = llm.reasoning_content

        beat = StoryBeat(
            session_id=session_id,
            parent_beat_id=parent_beat_id,
            beat_type=beat_type,
            anchor_id=anchor.get("anchor_id", ""),
            branch_depth=branch_depth,
            title=out.title or anchor.get("title", "Beat"),
            narrative_text=out.narrative_text,
            choices=out.choices or [],
            source_chunk_ids=out.required_facts or [],
            telemetry=telemetry,
        )
        return await cls._create_beat(beat)

    # ── Advance / Divert / Jump ───────────────────────────────────

    @classmethod
    async def advance_beat(cls, session_id: str) -> Tuple[StorySession, StoryBeat]:
        """Progress along the spine. When the diversion budget is exhausted,
        force a reconverge beat back onto the target anchor and reset the
        budget."""
        session = await cls.get_session(session_id)

        if session.status != "active":
            raise InvalidInputError(
                f"Session {session_id} is {session.status}; cannot advance."
            )

        anchors = session.canon_anchors
        current_index = session.current_anchor_index

        # Mandatory reconvergence when the budget is exhausted.
        if session.is_exhausted and session.reconvergence_target_anchor_id:
            target_anchor = next(
                (a for a in anchors if a.get("anchor_id") == session.reconvergence_target_anchor_id),
                None,
            )
            if not target_anchor:
                raise InvalidInputError(
                    "Reconvergence target anchor not found in canon anchors."
                )
            beat = await cls._generate_beat(
                session_id=session_id,
                session=session,
                anchor=target_anchor,
                beat_type="reconverge",
                branch_depth=0,
                parent_beat_id=session.active_beat_id,
            )
            # Advance past the target anchor, reset budget, clear target.
            target_index = next(
                (i for i, a in enumerate(anchors) if a.get("anchor_id") == session.reconvergence_target_anchor_id),
                current_index,
            )
            session.current_anchor_index = min(target_index + 1, len(anchors) - 1)
            session.remaining_diversion_budget = session.diversion_budget_max
            session.reconvergence_target_anchor_id = None
            session.active_beat_id = beat.id
            await cls._update_session(session)
            return session, beat

        # Normal spine advance to the next anchor.
        next_index = current_index + 1
        if next_index >= len(anchors):
            session.status = "completed"
            session.active_beat_id = None
            await cls._update_session(session)
            raise InvalidInputError("Story spine is complete; no further anchors.")

        anchor = anchors[next_index]
        beat = await cls._generate_beat(
            session_id=session_id,
            session=session,
            anchor=anchor,
            beat_type="spine",
            branch_depth=0,
            parent_beat_id=session.active_beat_id,
        )
        session.current_anchor_index = next_index
        session.active_beat_id = beat.id
        await cls._update_session(session)
        return session, beat

    @classmethod
    async def divert_beat(
        cls,
        session_id: str,
        *,
        custom_prompt: Optional[str] = None,
        choice_id: Optional[str] = None,
    ) -> Tuple[StorySession, StoryBeat]:
        """Branch off-spine into a divert beat, consuming one unit of the
        diversion budget."""
        session = await cls.get_session(session_id)

        if session.status != "active":
            raise InvalidInputError(
                f"Session {session_id} is {session.status}; cannot divert."
            )

        if session.remaining_diversion_budget <= 0:
            raise InvalidInputError(
                "Diversion budget exhausted. Advance to force reconvergence "
                "before diverting again."
            )

        anchors = session.canon_anchors
        current_index = session.current_anchor_index
        # Reconvergence target = next spine anchor after the current one.
        target_index = min(current_index + 1, len(anchors) - 1)
        target_anchor = anchors[target_index] if anchors else {}

        session.remaining_diversion_budget -= 1
        session.reconvergence_target_anchor_id = target_anchor.get("anchor_id")

        # Branch depth = parent depth + 1, capped at 3.
        parent_depth = 0
        if session.active_beat_id:
            parent = await cls._fetch_row("story_beat", session.active_beat_id)
            if parent:
                parent_depth = int(parent.get("branch_depth", 0))
        branch_depth = min(parent_depth + 1, 3)

        # Build divert anchor: reuse target anchor meta but mark as a detour.
        divert_anchor = dict(target_anchor)
        divert_anchor["anchor_id"] = f"{target_anchor.get('anchor_id', 'a')}_divert"
        divert_anchor["title"] = divert_anchor.get("title", "Detour")
        if custom_prompt and choice_id:
            divert_anchor["summary"] = f"Divert via choice {choice_id}."

        beat = await cls._generate_beat(
            session_id=session_id,
            session=session,
            anchor=divert_anchor,
            beat_type="divert",
            branch_depth=branch_depth,
            custom_prompt=custom_prompt,
            parent_beat_id=session.active_beat_id,
        )
        session.active_beat_id = beat.id
        await cls._update_session(session)
        return session, beat

    @classmethod
    async def jump_beat(
        cls, session_id: str, target_anchor_id: str
    ) -> Tuple[StorySession, StoryBeat]:
        """Warp to a specific canon anchor, reset the diversion budget, and
        emit a jump bridge beat."""
        session = await cls.get_session(session_id)

        if session.status != "active":
            raise InvalidInputError(
                f"Session {session_id} is {session.status}; cannot jump."
            )

        anchors = session.canon_anchors
        target = next(
            (a for a in anchors if a.get("anchor_id") == target_anchor_id), None
        )
        if not target:
            raise InvalidInputError(
                f"Anchor {target_anchor_id} not found in canon anchors."
            )

        target_index = next(
            i for i, a in enumerate(anchors) if a.get("anchor_id") == target_anchor_id
        )

        session.current_anchor_index = target_index
        session.remaining_diversion_budget = session.diversion_budget_max
        session.reconvergence_target_anchor_id = None

        beat = await cls._generate_beat(
            session_id=session_id,
            session=session,
            anchor=target,
            beat_type="jump",
            branch_depth=0,
            parent_beat_id=session.active_beat_id,
        )
        session.active_beat_id = beat.id
        await cls._update_session(session)
        return session, beat

    # ── Lifecycle ─────────────────────────────────────────────────

    @classmethod
    async def delete_session(cls, session_id: str) -> bool:
        await repo_delete(session_id)
        await repo_query(
            "DELETE FROM story_beat WHERE session_id = $session_id",
            {"session_id": session_id},
        )
        return True
