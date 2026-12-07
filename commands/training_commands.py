import time
from typing import Optional

from loguru import logger
from surreal_commands import CommandInput, CommandOutput, command
from pydantic import Field

from open_notebook.domain.course import CourseDraft
from open_notebook.exceptions import InvalidInputError
from open_notebook.utils.job_control import (
    Heartbeat,
    JobCancelledError,
    get_current_command_id,
    raise_if_cancelled,
    report_progress_record,
)


class StyleScoreInput(CommandInput):
    text: str
    reference_notes: Optional[str] = Field(
        None, description="Reference notes to score against (user's writing style)"
    )
    include_course_drafts: bool = Field(
        False, description="Include course drafts as reference material"
    )


class StyleScoreOutput(CommandOutput):
    success: bool
    overall: float = Field(0.0, description="Overall style similarity score (0-1)")
    vocabulary: float = Field(0.0, description="Vocabulary similarity score (0-1)")
    structure: float = Field(0.0, description="Structure similarity score (0-1)")
    tone: float = Field(0.0, description="Tone similarity score (0-1)")
    confidence: float = Field(0.0, description="Confidence in the score (0-1)")
    processing_time: float = 0.0
    error_message: Optional[str] = None


@command(
    "score_style",
    app="open_notebook",
    retry={
        "max_attempts": 3,
        "wait_strategy": "exponential_jitter",
        "wait_min": 1,
        "wait_max": 60,
        "stop_on": [
            JobCancelledError,
            InvalidInputError,
            ValueError,
        ],
        "retry_log_level": "warning",
    },
)
async def score_style_command(input_data: StyleScoreInput) -> StyleScoreOutput:
    """Score text style similarity against user's reference notes.

    Produces a breakdown (vocabulary/structure/tone/confidence/overall),
    not a single float. Confidence < 0.5 means insufficient reference data.
    Consumers gate on this score:
    - Transformations: overall < 0.6 → suggest regenerate
    - Course generation: overall < 0.5 → block publish
    - Storytelling: overall < 0.4 → warn
    - Podcast scripts: never gate (dialogue is a different register)
    """
    start_time = time.time()
    cmd_id = get_current_command_id() or (
        str(input_data.execution_context.command_id)
        if input_data.execution_context
        else None
    )
    hb = Heartbeat(cmd_id)
    hb.start()
    try:
        await report_progress_record(cmd_id, progress=5, stage="starting")
        await raise_if_cancelled(cmd_id)
        logger.info(f"Starting style scoring run '{input_data.text[:50]}...'")

        # Build reference corpus from user's notes (+ optionally course drafts)
        reference_text = input_data.reference_notes or ""

        if input_data.include_course_drafts:
            from open_notebook.domain.course import CourseDraft

            drafts = await CourseDraft.get_all()
            for draft in drafts:
                payload = draft.payload or {}
                if payload.get("course_title"):
                    reference_text += f"\n{payload.get('course_title', '')}\n"
                if payload.get("objectives"):
                    for obj in payload["objectives"]:
                        reference_text += f"\n{obj.get('title', '')} {obj.get('description', '')}"
                if payload.get("lessons"):
                    for lesson in payload["lessons"]:
                        reference_text += f"\n{lesson.get('content', '')}"

        if not reference_text.strip():
            await report_progress_record(cmd_id, progress=100, stage="completed")
            return StyleScoreOutput(
                success=True,
                overall=0.0,
                vocabulary=0.0,
                structure=0.0,
                tone=0.0,
                confidence=0.0,
                processing_time=time.time() - start_time,
            )

        # Simple heuristic scoring: compare text against reference corpus
        # Uses token overlap, sentence structure, and lexical diversity
        import re

        def _tokenize(t: str) -> set:
            return set(re.findall(r"\w+", t.lower()))

        def _lexical_diversity(t: str) -> float:
            tokens = re.findall(r"\w+", t.lower())
            if not tokens:
                return 0.0
            return len(set(tokens)) / len(tokens)

        input_tokens = _tokenize(input_data.text)
        ref_tokens = _tokenize(reference_text)

        if not ref_tokens:
            await report_progress_record(cmd_id, progress=100, stage="completed")
            return StyleScoreOutput(
                success=True,
                overall=0.0,
                vocabulary=0.0,
                structure=0.0,
                tone=0.0,
                confidence=0.0,
                processing_time=time.time() - start_time,
            )

        # Vocabulary overlap
        vocab_overlap = len(input_tokens & ref_tokens) / max(
            len(input_tokens), 1
        )

        # Structure: sentence length distribution similarity
        input_sentences = re.split(r"[.!?]+", input_data.text)
        ref_sentences = re.split(r"[.!?]+", reference_text)
        input_avg_len = (
            sum(len(s.split()) for s in input_sentences if s.strip()) / max(
                len([s for s in input_sentences if s.strip()]), 1
            )
        )
        ref_avg_len = (
            sum(len(s.split()) for s in ref_sentences if s.strip()) / max(
                len([s for s in ref_sentences if s.strip()]), 1
            )
        )
        structure_score = 1.0 - min(
            abs(input_avg_len - ref_avg_len) / max(ref_avg_len, 1), 1.0
        )

        # Tone: lexical diversity similarity
        input_diversity = _lexical_diversity(input_data.text)
        ref_diversity = _lexical_diversity(reference_text)
        tone_score = 1.0 - abs(input_diversity - ref_diversity)

        # Overall: weighted average
        overall = (vocab_overlap * 0.4 + structure_score * 0.3 + tone_score * 0.3)

        # Confidence: based on reference text length
        confidence = min(len(ref_tokens) / 500, 1.0)

        await report_progress_record(cmd_id, progress=100, stage="completed")
        return StyleScoreOutput(
            success=True,
            overall=round(overall, 3),
            vocabulary=round(vocab_overlap, 3),
            structure=round(structure_score, 3),
            tone=round(tone_score, 3),
            confidence=round(confidence, 3),
            processing_time=time.time() - start_time,
        )
    except InvalidInputError:
        raise
    except Exception as e:
        logger.debug(f"Transient style-scoring failure: {e}")
        raise
    finally:
        try:
            hb.stop()
        except Exception:
            pass
