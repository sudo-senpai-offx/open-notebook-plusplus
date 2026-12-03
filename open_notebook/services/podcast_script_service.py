"""Podcast script generation service (C11) — Commit 10.

Rewired to the regulated provider pipeline (send_via_regulated_pipeline with
requires_single_shot=True) so script generation runs on zero-cost providers
(Google AI Mode / DeepSeek Web) via the dense_facts artifact tier, with Pydantic
structured output, markdown-fence stripping, and one targeted repair retry on
validation failure — mirroring the Commit 8 course pipeline pattern.
"""

from __future__ import annotations

import time as _time
from dataclasses import dataclass
from typing import Optional

from loguru import logger
from pydantic import BaseModel, Field, ValidationError

from open_notebook.ai.regulated_pipeline import send_via_regulated_pipeline


class PodcastScriptOutput(BaseModel):
    """Structured output for podcast script generation."""

    script: str = Field(..., description="The conversational podcast script")


@dataclass
class LLMCallResult:
    """Outcome of a regulated single-shot LLM call with telemetry."""

    parsed: PodcastScriptOutput
    provider_used: Optional[str] = None
    artifact_tier_used: Optional[str] = None
    latency_ms: Optional[int] = None
    input_chars: Optional[int] = None
    output_chars: Optional[int] = None


@dataclass
class PodcastScriptResult:
    """Outcome of podcast script generation."""

    ok: bool
    script: Optional[str] = None
    error: Optional[str] = None
    # Telemetry from the regulated pipeline
    provider_used: Optional[str] = None
    artifact_tier_used: Optional[str] = None
    latency_ms: Optional[int] = None
    input_chars: Optional[int] = None
    output_chars: Optional[int] = None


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


async def _llm_call(
    prompt: str,
    *,
    artifact_tier: str = "dense_facts",
) -> LLMCallResult:
    """Make a single-shot LLM call via the regulated pipeline.

    Validates against PodcastScriptOutput with one targeted repair retry on
    Pydantic validation failure. Returns parsed output plus telemetry.
    """
    start_ms = _time.monotonic()
    result = await send_via_regulated_pipeline(
        message=prompt,
        system_prompt="You are a precise podcast scriptwriter.",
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
    parsed: Optional[PodcastScriptOutput] = None
    for attempt in range(2):
        try:
            parsed = PodcastScriptOutput.model_validate_json(cleaned)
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
                        system_prompt="You are a precise podcast scriptwriter.",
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
        raise ValueError(f"Failed to validate podcast script output: {last_error}")

    return LLMCallResult(
        parsed=parsed,
        provider_used=result.used_provider,
        artifact_tier_used=artifact_tier,
        latency_ms=latency_ms,
        input_chars=len(prompt),
        output_chars=output_chars,
    )


class PodcastScriptGenerator:
    """Generate a multi-speaker podcast script via the regulated pipeline."""

    _PROMPT_TEMPLATE = """You are a podcast scriptwriter. Convert the source text into a natural,
conversational podcast script.

Source text:
{source_text}

Tone: {tone}
Target duration: {duration} minutes
Speakers: {speakers}

Write a script with speaker labels (e.g., "HOST:", "GUEST:") marking each
turn. Include stage directions in brackets where helpful (e.g., [intro music],
[laughter], [pause]). Make it sound spoken, not written: contractions,
fragments, natural transitions.

Output ONLY the script, nothing else. No markdown fences, no introduction,
no conclusion.

Script:"""

    async def generate(
        self,
        source_text: str,
        *,
        notebook_id: str,
        tone: str = "conversational",
        duration: int = 10,
        speakers: str = "Host, Guest",
        classification: str = "podcast",
    ) -> PodcastScriptResult:
        """Generate a podcast script from source text via the regulated pipeline.

        Defaults to the dense_facts artifact tier so generation runs cleanly on
        free providers (Google AI Mode / DeepSeek Web) without blowing past
        single-turn caps.
        """
        if not source_text or not source_text.strip():
            return PodcastScriptResult(ok=False, error="no source text")

        prompt = self._PROMPT_TEMPLATE.format(
            source_text=source_text[:12000],
            tone=tone,
            duration=duration,
            speakers=speakers,
        )

        try:
            result = await _llm_call(prompt, artifact_tier="dense_facts")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"podcast script regulated pipeline error: {exc}")
            return PodcastScriptResult(
                ok=False,
                error=str(exc),
                provider_used=None,
                artifact_tier_used="dense_facts",
                latency_ms=None,
                input_chars=len(prompt),
                output_chars=0,
            )

        return PodcastScriptResult(
            ok=True,
            script=result.parsed.script,
            provider_used=result.provider_used,
            artifact_tier_used=result.artifact_tier_used,
            latency_ms=result.latency_ms,
            input_chars=result.input_chars,
            output_chars=result.output_chars,
        )


# Module-level singleton.
podcast_script_generator = PodcastScriptGenerator()
