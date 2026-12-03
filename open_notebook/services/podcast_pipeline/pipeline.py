"""Podcast pipeline implementation (Commit 10).

Eight stages: validate_profiles -> resolve_models -> generate_outline ->
generate_transcript -> segment_transcript -> synthesize_segments ->
assemble_audio -> persist_episode.

Uses send_via_regulated_pipeline (dense_facts tier) for outline/transcript
generation and tts_service (piper -> edge-tts) for per-segment audio
synthesis, with ffmpeg concatenation for final assembly.
"""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from dataclasses import field as _field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger
from pydantic import BaseModel, Field, ValidationError

from open_notebook.ai.regulated_pipeline import send_via_regulated_pipeline
from open_notebook.config import PODCASTS_FOLDER
from open_notebook.podcasts.audio_paths import to_relative_audio_path
from open_notebook.podcasts.models import (
    EpisodeProfile,
    PodcastEpisode,
    PodcastSegment,
    SpeakerProfile,
)
from open_notebook.services.tts_service import tts_service

# ══════════════════════════════════════════════════════════════════════════════
# Stage result types
# ══════════════════════════════════════════════════════════════════════════════


@dataclass
class StageResult:
    """Outcome of a single pipeline stage."""

    status: str  # "ok" | "failed"
    errors: List[str] = _field(default_factory=list)
    data: Dict[str, Any] = _field(default_factory=dict)


# ══════════════════════════════════════════════════════════════════════════════
# Pydantic output schemas for regulated LLM calls
# ══════════════════════════════════════════════════════════════════════════════


class OutlineOutput(BaseModel):
    """Structured output for outline generation."""

    segments: List[Dict[str, Any]] = Field(
        default_factory=list, description="Outline segments"
    )


class TranscriptOutput(BaseModel):
    """Structured output for transcript generation."""

    transcript: List[Dict[str, str]] = Field(
        default_factory=list, description="Transcript entries with speaker/dialogue"
    )


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════


def _strip_markdown_fences(text: str) -> str:
    """Strip ```json / ``` markdown fences from a model response."""
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        # Skip the opening fence line.
        start = 1
        # Find the closing fence.
        end = start
        while end < len(lines) and not lines[end].strip().startswith("```"):
            end += 1
        if end < len(lines):
            return "\n".join(lines[start:end]).strip()
    # Fallback: extract between first '{' or '[' and matching '}' or ']'.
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


async def _regulated_json_call(
    prompt: str,
    schema: type[BaseModel],
    *,
    artifact_tier: str = "dense_facts",
) -> Tuple[Any, Dict[str, Any]]:
    """Make a regulated single-shot LLM call returning (parsed, telemetry).

    Performs one targeted repair retry on Pydantic validation failure.
    """
    import time as _time

    start_ms = _time.monotonic()
    result = await send_via_regulated_pipeline(
        message=prompt,
        system_prompt="You are a precise podcast production assistant.",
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
    parsed: Any = None
    for attempt in range(2):
        try:
            parsed = schema.model_validate_json(cleaned)
            break
        except ValidationError as exc:
            last_error = str(exc)
            if attempt == 0:
                repair_prompt = (
                    f"{prompt}\n\n"
                    f"PREVIOUS OUTPUT FAILED VALIDATION:\n{cleaned}\n\n"
                    f"VALIDATION ERRORS:\n{last_error}\n\n"
                    f"Re-issue a corrected response matching the required JSON schema only."
                )
                try:
                    repair_result = await send_via_regulated_pipeline(
                        message=repair_prompt,
                        system_prompt="You are a precise podcast production assistant.",
                        artifact_tier=artifact_tier,
                        chain_ids=None,
                    )
                except Exception:  # noqa: BLE001
                    break
                if repair_result.ok and repair_result.response:
                    cleaned = _strip_markdown_fences(repair_result.response)
                    continue
                break
        except Exception:  # noqa: BLE001
            break

    if parsed is None:
        raise ValueError(
            f"Failed to validate output against {schema.__name__}: {last_error}"
        )

    telemetry = {
        "provider_used": result.used_provider,
        "artifact_tier_used": artifact_tier,
        "latency_ms": latency_ms,
        "input_chars": len(prompt),
        "output_chars": output_chars,
    }
    return parsed, telemetry


def _ffmpeg_concat(segment_paths: List[Path], output_path: Path) -> bool:
    """Concatenate MP3 segment files into a single output MP3 via ffmpeg."""
    if not segment_paths:
        return False
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, dir=str(output_path.parent)
    ) as list_file:
        for p in segment_paths:
            list_file.write(f"file '{p}'\n")
        list_path = Path(list_file.name)
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_path),
                "-c",
                "copy",
                str(output_path),
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
        return proc.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"ffmpeg concat failed: {exc}")
        return False
    finally:
        try:
            list_path.unlink(missing_ok=True)  # type: ignore[arg-type]
        except OSError:
            pass


# ══════════════════════════════════════════════════════════════════════════════
# Pipeline entry point
# ══════════════════════════════════════════════════════════════════════════════


async def run_pipeline(
    *,
    episode_id: str,
    episode_name: str,
    content: str,
    briefing: str = "",
    output_dir: str = "",
) -> Tuple[Dict[str, Any], Dict[str, StageResult]]:
    """Run the 8-stage podcast pipeline.

    Returns (ctx, results) where results maps stage name -> StageResult.
    """
    ctx: Dict[str, Any] = {
        "episode_id": episode_id,
        "episode_name": episode_name,
        "output_dir": output_dir,
    }
    results: Dict[str, StageResult] = {}

    STAGE_ORDER = [
        "validate_profiles",
        "resolve_models",
        "generate_outline",
        "generate_transcript",
        "segment_transcript",
        "synthesize_segments",
        "assemble_audio",
        "persist_episode",
    ]
    TOTAL_STAGES = len(STAGE_ORDER)

    def _stage_result(status: str, stage_name: str, stage_index: int,
                      errors: Optional[List[str]] = None,
                      extra: Optional[Dict[str, Any]] = None) -> StageResult:
        data: Dict[str, Any] = {
            "current_stage": stage_name,
            "stage_index": stage_index,
            "total_stages": TOTAL_STAGES,
        }
        if extra:
            data.update(extra)
        return StageResult(
            status=status,
            errors=errors or [],
            data=data,
        )

    # ── Stage 1: validate_profiles ──────────────────────────────────────
    try:
        episode = await PodcastEpisode.get(episode_id)
        if not episode:
            results["validate_profiles"] = _stage_result(
                "failed", "validate_profiles", 0,
                errors=[f"Episode {episode_id} not found"],
            )
            return ctx, results

        ep_profile = episode.episode_profile or {}
        sp_profile = episode.speaker_profile or {}
        ep_profile_name = ep_profile.get("name")
        sp_profile_name = sp_profile.get("name")

        if not ep_profile_name:
            results["validate_profiles"] = _stage_result(
                "failed", "validate_profiles", 0,
                errors=["Episode has no episode_profile name"],
            )
            return ctx, results

        episode_profile = await EpisodeProfile.get_by_name(ep_profile_name)
        if not episode_profile:
            results["validate_profiles"] = _stage_result(
                "failed", "validate_profiles", 0,
                errors=[f"Episode profile '{ep_profile_name}' not found"],
            )
            return ctx, results

        # Resolve speaker profile from name (stored as record ID or name)
        speaker_profile = await SpeakerProfile.resolve(sp_profile_name or "")
        if not speaker_profile:
            results["validate_profiles"] = _stage_result(
                "failed", "validate_profiles", 0,
                errors=[f"Speaker profile '{sp_profile_name}' not found"],
            )
            return ctx, results

        ctx["episode"] = episode
        ctx["episode_profile"] = episode_profile
        ctx["speaker_profile"] = speaker_profile
        results["validate_profiles"] = _stage_result("ok", "validate_profiles", 0)
    except Exception as exc:  # noqa: BLE001
        results["validate_profiles"] = _stage_result(
            "failed", "validate_profiles", 0, errors=[str(exc)]
        )
        return ctx, results

    # ── Stage 2: resolve_models ─────────────────────────────────────────
    try:
        (
            outline_provider,
            outline_model_name,
            outline_config,
        ) = await episode_profile.resolve_outline_config()
        (
            transcript_provider,
            transcript_model_name,
            transcript_config,
        ) = await episode_profile.resolve_transcript_config()
        (
            tts_provider,
            tts_model_name,
            tts_config,
        ) = await speaker_profile.resolve_tts_config()

        ctx["outline_provider"] = outline_provider
        ctx["outline_model_name"] = outline_model_name
        ctx["outline_config"] = outline_config
        ctx["transcript_provider"] = transcript_provider
        ctx["transcript_model_name"] = transcript_model_name
        ctx["transcript_config"] = transcript_config
        ctx["tts_provider"] = tts_provider
        ctx["tts_model_name"] = tts_model_name
        ctx["tts_config"] = tts_config
        results["resolve_models"] = _stage_result("ok", "resolve_models", 1)
    except Exception as exc:  # noqa: BLE001
        results["resolve_models"] = _stage_result(
            "failed", "resolve_models", 1, errors=[str(exc)]
        )
        return ctx, results

    # ── Stage 3: generate_outline ───────────────────────────────────────
    try:
        prompt = (
            f"Generate a podcast outline for: {episode_name}\n\n"
            f"Briefing: {briefing}\n\n"
            f"Content: {content[:8000]}\n\n"
            f"Return JSON with: segments (array of {{name, description, size}})."
        )
        outline_parsed, outline_telemetry = await _regulated_json_call(
            prompt, OutlineOutput, artifact_tier="dense_facts"
        )
        ctx["outline"] = (
            outline_parsed.segments if hasattr(outline_parsed, "segments") else []
        )
        ctx["outline_telemetry"] = outline_telemetry
        results["generate_outline"] = _stage_result("ok", "generate_outline", 2)
    except Exception as exc:  # noqa: BLE001
        results["generate_outline"] = _stage_result(
            "failed", "generate_outline", 2, errors=[str(exc)]
        )
        return ctx, results

    # ── Stage 4: generate_transcript ────────────────────────────────────
    try:
        speakers = ctx["speaker_profile"].speakers or []
        speaker_names = [s.get("name", "Speaker") for s in speakers]
        prompt = (
            f"Generate a conversational podcast transcript for: {episode_name}\n\n"
            f"Briefing: {briefing}\n\n"
            f"Content: {content[:8000]}\n\n"
            f"Speakers: {', '.join(speaker_names)}\n\n"
            f"Return JSON with: transcript (array of {{speaker, dialogue}}). "
            f"Use speaker labels matching the speaker profile."
        )
        transcript_parsed, transcript_telemetry = await _regulated_json_call(
            prompt, TranscriptOutput, artifact_tier="dense_facts"
        )
        transcript_entries = (
            transcript_parsed.transcript if hasattr(transcript_parsed, "transcript") else []
        )
        ctx["transcript"] = transcript_entries
        ctx["transcript_telemetry"] = transcript_telemetry
        results["generate_transcript"] = _stage_result("ok", "generate_transcript", 3)
    except Exception as exc:  # noqa: BLE001
        results["generate_transcript"] = _stage_result(
            "failed", "generate_transcript", 3, errors=[str(exc)]
        )
        return ctx, results

    # ── Stage 5: segment_transcript ─────────────────────────────────────
    try:
        speakers = ctx["speaker_profile"].speakers or []
        speaker_names = [s.get("name", "Speaker") for s in speakers]
        segments: List[Dict[str, Any]] = []
        for i, entry in enumerate(transcript_entries):
            speaker = entry.get(
                "speaker", speaker_names[i % len(speaker_names)] if speaker_names else "Host"
            )
            dialogue = entry.get("dialogue", "")
            segments.append(
                {
                    "speaker": speaker,
                    "text": dialogue,
                    "order_index": i,
                }
            )
        ctx["segments"] = segments
        results["segment_transcript"] = _stage_result("ok", "segment_transcript", 4)
    except Exception as exc:  # noqa: BLE001
        results["segment_transcript"] = _stage_result(
            "failed", "segment_transcript", 4, errors=[str(exc)]
        )
        return ctx, results

    # ── Stage 6: synthesize_segments ────────────────────────────────────
    try:
        output_dir_path = Path(output_dir) if output_dir else Path(PODCASTS_FOLDER) / "episodes" / episode_id
        output_dir_path.mkdir(parents=True, exist_ok=True)

        synthesized: List[Dict[str, Any]] = []
        current_ms = 0
        for seg in segments:
            seg_text = seg["text"]
            if not seg_text.strip():
                continue
            seg_audio_path = output_dir_path / f"segment_{seg['order_index']}.mp3"
            tts_result = await tts_service.synthesize(
                seg_text,
                str(seg_audio_path),
                voice=None,
                language=None,
            )
            if not tts_result.ok:
                logger.warning(
                    f"TTS failed for segment {seg['order_index']}: {tts_result.error}"
                )
                continue

            # Get duration via ffprobe
            duration_ms = 0
            try:
                probe = subprocess.run(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_entries",
                        "format=duration",
                        "-of",
                        "default=noprint_wrappers=1",
                        str(seg_audio_path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if probe.returncode == 0 and probe.stdout.strip():
                    duration_ms = int(float(probe.stdout.strip()) * 1000)
            except Exception:  # noqa: BLE001
                pass

            synthesized.append(
                {
                    "speaker": seg["speaker"],
                    "text": seg["text"],
                    "order_index": seg["order_index"],
                    "audio_path": str(seg_audio_path),
                    "start_ms": current_ms,
                    "end_ms": current_ms + duration_ms,
                    "duration_ms": duration_ms,
                }
            )
            current_ms += duration_ms

        ctx["synthesized_segments"] = synthesized
        results["synthesize_segments"] = _stage_result(
            "ok", "synthesize_segments", 5,
            extra={"segments_done": len(synthesized), "segments_total": len(segments)},
        )
    except Exception as exc:  # noqa: BLE001
        results["synthesize_segments"] = _stage_result(
            "failed", "synthesize_segments", 5,
            errors=[str(exc)],
            extra={"segments_done": len(synthesized), "segments_total": len(segments)},
        )
        return ctx, results

    # ── Stage 7: assemble_audio ─────────────────────────────────────────
    try:
        segment_paths = [Path(s["audio_path"]) for s in synthesized]
        final_audio_path = output_dir_path / "final.mp3"
        ok = _ffmpeg_concat(segment_paths, final_audio_path)
        if not ok:
            results["assemble_audio"] = _stage_result(
                "failed", "assemble_audio", 6,
                errors=["ffmpeg concat failed"],
            )
            return ctx, results

        # Store relative path
        audio_file_rel = to_relative_audio_path(str(final_audio_path))
        ctx["audio_file_rel"] = audio_file_rel
        ctx["final_audio_path"] = str(final_audio_path)
        results["assemble_audio"] = _stage_result("ok", "assemble_audio", 6)
    except Exception as exc:  # noqa: BLE001
        results["assemble_audio"] = _stage_result(
            "failed", "assemble_audio", 6, errors=[str(exc)]
        )
        return ctx, results

    # ── Stage 8: persist_episode ────────────────────────────────────────
    try:
        # Persist PodcastSegment rows
        segment_rows: List[PodcastSegment] = []
        for s in synthesized:
            segment = PodcastSegment(
                episode_id=episode_id,
                speaker_id=s["speaker"],
                text=s["text"],
                audio_path=to_relative_audio_path(s["audio_path"]),
                start_ms=s["start_ms"],
                end_ms=s["end_ms"],
            )
            await segment.save()
            segment_rows.append(segment)

        # Persist/update the PodcastEpisode
        episode = ctx.get("episode")
        if not episode:
            episode = await PodcastEpisode.get(episode_id)
        if not episode:
            episode = PodcastEpisode(
                name=episode_name,
                episode_profile=ctx["episode_profile"].model_dump(),
                speaker_profile=ctx["speaker_profile"].model_dump(),
                briefing=briefing,
                content=content,
                audio_file=ctx["audio_file_rel"],
                transcript={"transcript": ctx["transcript"]},
                outline={"segments": ctx["outline"]},
                command=None,
            )
            await episode.save()
        else:
            episode.audio_file = ctx["audio_file_rel"]
            episode.transcript = {"transcript": ctx["transcript"]}
            episode.outline = {"segments": ctx["outline"]}
            await episode.save()

        ctx["episode"] = episode
        ctx["segments_persisted"] = len(segment_rows)
        results["persist_episode"] = _stage_result(
            "ok", "persist_episode", 7,
            extra={"segments_count": len(segment_rows)},
        )
    except Exception as exc:  # noqa: BLE001
        results["persist_episode"] = _stage_result(
            "failed", "persist_episode", 7, errors=[str(exc)]
        )
        return ctx, results

    return ctx, results
