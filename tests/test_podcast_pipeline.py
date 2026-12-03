"""
Unit tests for Commit 10: Podcast Pipeline — Regulated Script + Zero-Cost TTS.

Covers:
  - _strip_markdown_fences cleanup
  - _regulated_json_call routes through send_via_regulated_pipeline with
    requires_single_shot=True, dense_facts tier, Pydantic validation + repair retry
  - run_pipeline end-to-end with mocked regulated pipeline, tts_service, ffmpeg
    and DB models — per-segment TTS, audio assembly, episode persistence
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_notebook.services.podcast_pipeline.pipeline import (
    OutlineOutput,
    TranscriptOutput,
    _ffmpeg_concat,
    _regulated_json_call,
    _strip_markdown_fences,
    run_pipeline,
)

# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ═════════════════════════════════════════════════════════════════════════════


def _make_send_result(
    response: str = "",
    ok: bool = True,
    provider: str = "google-ai-mode",
) -> MagicMock:
    result = MagicMock()
    result.ok = ok
    result.response = response
    result.used_provider = provider
    result.error = None if ok else "All providers failed"
    result.rate_limited = False
    return result


# ══════════════════════════════════════════════════════════════════════════════
# _strip_markdown_fences
# ══════════════════════════════════════════════════════════════════════════════


class TestStripMarkdownFences:
    def test_strips_json_fences(self):
        raw = '```json\n{"script": "Hello world"}\n```'
        assert _strip_markdown_fences(raw) == '{"script": "Hello world"}'

    def test_strips_plain_fences(self):
        raw = '```\n{"script": "Hello world"}\n```'
        assert _strip_markdown_fences(raw) == '{"script": "Hello world"}'

    def test_passthrough_when_no_fences(self):
        raw = '{"script": "Hello world"}'
        assert _strip_markdown_fences(raw) == raw


# ══════════════════════════════════════════════════════════════════════════════
# Pydantic output schemas
# ══════════════════════════════════════════════════════════════════════════════


class TestOutlineOutput:
    def test_valid_outline(self):
        obj = OutlineOutput.model_validate_json(
            '{"segments": [{"name": "Intro", "description": "Welcome", "size": "short"}]}'
        )
        assert len(obj.segments) == 1
        assert obj.segments[0]["name"] == "Intro"

    def test_empty_list_default(self):
        obj = OutlineOutput.model_validate_json('{"segments": []}')
        assert obj.segments == []


class TestTranscriptOutput:
    def test_valid_transcript(self):
        obj = TranscriptOutput.model_validate_json(
            '{"transcript": [{"speaker": "HOST", "dialogue": "Hello!"}]}'
        )
        assert len(obj.transcript) == 1
        assert obj.transcript[0]["speaker"] == "HOST"


# ══════════════════════════════════════════════════════════════════════════════
# _regulated_json_call — regulated pipeline integration
# ══════════════════════════════════════════════════════════════════════════════


class TestRegulatedJsonCall:
    @patch(
        "open_notebook.services.podcast_pipeline.pipeline.send_via_regulated_pipeline",
        new_callable=AsyncMock,
    )
    def test_call_uses_regulated_pipeline(self, mock_send: AsyncMock):
        mock_send.return_value = _make_send_result(
            response='{"segments": [{"name": "Intro", "description": "Welcome", "size": "short"}]}'
        )

        import asyncio

        parsed, telemetry = asyncio.run(
            _regulated_json_call(
                "Generate an outline", OutlineOutput, artifact_tier="dense_facts"
            )
        )
        assert isinstance(parsed, OutlineOutput)
        assert len(parsed.segments) == 1
        assert parsed.segments[0]["name"] == "Intro"
        assert telemetry["provider_used"] == "google-ai-mode"
        assert telemetry["artifact_tier_used"] == "dense_facts"
        assert telemetry["latency_ms"] >= 0
        assert telemetry["input_chars"] > 0
        assert telemetry["output_chars"] > 0

    @patch(
        "open_notebook.services.podcast_pipeline.pipeline.send_via_regulated_pipeline",
        new_callable=AsyncMock,
    )
    def test_repair_retry_on_validation_error(self, mock_send: AsyncMock):
        # First call returns invalid JSON; repair call returns valid JSON.
        mock_send.side_effect = [
            _make_send_result(response="not valid json {{{"),
            _make_send_result(
                response='{"segments": [{"name": "Intro", "description": "Welcome", "size": "short"}]}'
            ),
        ]

        import asyncio

        parsed, telemetry = asyncio.run(
            _regulated_json_call(
                "Generate an outline", OutlineOutput, artifact_tier="dense_facts"
            )
        )
        assert isinstance(parsed, OutlineOutput)
        assert len(parsed.segments) == 1
        assert parsed.segments[0]["name"] == "Intro"
        assert mock_send.call_count == 2  # original + one repair

    @patch(
        "open_notebook.services.podcast_pipeline.pipeline.send_via_regulated_pipeline",
        new_callable=AsyncMock,
    )
    def test_provider_failure_raises(self, mock_send: AsyncMock):
        mock_send.return_value = _make_send_result(
            response="", ok=False
        )

        import asyncio

        with pytest.raises(RuntimeError, match="All providers failed"):
            asyncio.run(
                _regulated_json_call(
                    "Generate an outline", OutlineOutput, artifact_tier="dense_facts"
                )
            )


# ══════════════════════════════════════════════════════════════════════════════
# run_pipeline — end-to-end with mocked dependencies
# ══════════════════════════════════════════════════════════════════════════════


class TestRunPipeline:
    @patch(
        "open_notebook.services.podcast_pipeline.pipeline.send_via_regulated_pipeline",
        new_callable=AsyncMock,
    )
    @patch(
        "open_notebook.services.podcast_pipeline.pipeline.tts_service.synthesize",
        new_callable=AsyncMock,
    )
    @patch(
        "open_notebook.services.podcast_pipeline.pipeline.to_relative_audio_path",
        new_callable=MagicMock,
    )
    @patch("subprocess.run", new_callable=MagicMock)
    def test_run_pipeline_full_success(
        self,
        mock_subprocess: MagicMock,
        mock_to_relative: MagicMock,
        mock_tts: AsyncMock,
        mock_send: AsyncMock,
    ):
        # ffprobe returns duration; ffmpeg concat succeeds (creates output file)
        def fake_subprocess(*args, **kwargs):
            cmd = args[0]
            result = MagicMock()
            result.returncode = 0
            if cmd[0] == "ffprobe":
                result.stdout = "5.0"
            elif cmd[0] == "ffmpeg":
                # Create the output file to simulate successful concat
                Path(cmd[-1]).write_bytes(b"fake mp3 output")
            return result

        mock_subprocess.side_effect = fake_subprocess

        # to_relative_audio_path returns relative paths
        mock_to_relative.side_effect = lambda p: f"episodes/{Path(p).name}"

        # tts_service.synthesize returns success
        mock_tts.return_value = MagicMock(
            ok=True, audio_path="/tmp/seg.mp3", error=None
        )

        # send_via_regulated_pipeline: outline then transcript
        mock_send.side_effect = [
            _make_send_result(
                response='{"segments": [{"name": "Intro", "description": "Welcome", "size": "short"}]}'
            ),
            _make_send_result(
                response='{"transcript": [{"speaker": "HOST", "dialogue": "Hello world!"}]}'
            ),
        ]

        # Mock DB models
        mock_episode = MagicMock()
        mock_episode.episode_profile = {"name": "tech_discussion"}
        mock_episode.speaker_profile = {"name": "tech_experts"}
        mock_episode.model_dump.return_value = {}
        mock_episode.save = AsyncMock(return_value=None)

        mock_ep_profile = MagicMock()
        mock_ep_profile.name = "tech_discussion"
        mock_ep_profile.speaker_config = "tech_experts"
        mock_ep_profile.resolve_outline_config = AsyncMock(
            return_value=("openai", "gpt-5-mini", {})
        )
        mock_ep_profile.resolve_transcript_config = AsyncMock(
            return_value=("openai", "gpt-5-mini", {})
        )
        mock_ep_profile.model_dump.return_value = {}

        mock_sp_profile = MagicMock()
        mock_sp_profile.name = "tech_experts"
        mock_sp_profile.speakers = [
            {"name": "HOST", "voice_id": "nova", "backstory": "x", "personality": "y"}
        ]
        mock_sp_profile.resolve_tts_config = AsyncMock(
            return_value=("edge-tts", "en-US-AriaNeural", {})
        )
        mock_sp_profile.model_dump.return_value = {}

        with patch(
            "open_notebook.services.podcast_pipeline.pipeline.PodcastEpisode.get",
            new=AsyncMock(return_value=mock_episode),
        ), patch(
            "open_notebook.services.podcast_pipeline.pipeline.EpisodeProfile.get_by_name",
            new=AsyncMock(return_value=mock_ep_profile),
        ), patch(
            "open_notebook.services.podcast_pipeline.pipeline.SpeakerProfile.resolve",
            new=AsyncMock(return_value=mock_sp_profile),
        ), patch(
            "open_notebook.services.podcast_pipeline.pipeline.PodcastSegment",
            new=lambda **kw: MagicMock(save=AsyncMock(return_value=None)),
        ), patch(
            "open_notebook.services.podcast_pipeline.pipeline.PodcastEpisode.save",
            new=AsyncMock(),
        ):
            ctx, results = asyncio_run_pipeline()

        # All stages should pass
        for stage_name in [
            "validate_profiles",
            "resolve_models",
            "generate_outline",
            "generate_transcript",
            "segment_transcript",
            "synthesize_segments",
            "assemble_audio",
            "persist_episode",
        ]:
            assert results[stage_name].status == "ok", (
                f"Stage {stage_name} failed: {results[stage_name].errors}"
            )

        # Verify regulated pipeline was called twice (outline + transcript)
        assert mock_send.call_count == 2

        # Verify tts_service was called for the segment
        assert mock_tts.call_count == 1

        # Verify ffmpeg concat was called
        assert mock_subprocess.call_count >= 2  # ffprobe + ffmpeg

        # Verify episode was saved
        assert ctx["episode"] is mock_episode
        assert ctx["audio_file_rel"] == "episodes/final.mp3"

    @patch(
        "open_notebook.services.podcast_pipeline.pipeline.PodcastEpisode.get",
        new=AsyncMock(return_value=None),
    )
    def test_run_pipeline_episode_not_found(self):
        import asyncio

        ctx, results = asyncio.run(
            run_pipeline(
                episode_id="nonexistent",
                episode_name="Test",
                content="Some content",
            )
        )
        assert results["validate_profiles"].status == "failed"
        assert "not found" in results["validate_profiles"].errors[0]


def asyncio_run_pipeline():
    import asyncio

    return asyncio.run(
        run_pipeline(
            episode_id="ep-123",
            episode_name="Test Episode",
            content="Some podcast content here about AI and technology.",
            briefing="Create an engaging discussion.",
        )
    )


# ══════════════════════════════════════════════════════════════════════════════
# _ffmpeg_concat
# ══════════════════════════════════════════════════════════════════════════════


# ══════════════════════════════════════════════════════════════════════════════
# _ffmpeg_concat
# ══════════════════════════════════════════════════════════════════════════════


class TestFfmpegConcat:
    @patch("subprocess.run", new_callable=MagicMock)
    def test_concat_creates_output(self, mock_run: MagicMock, tmp_path: Path):
        # Simulate ffmpeg success by creating the output file in the side effect.
        def fake_ffmpeg(*args, **kwargs):
            # args[0] is the command list; output path is its last element
            output = Path(args[0][-1])
            output.write_bytes(b"fake mp3 output")
            result = MagicMock()
            result.returncode = 0
            return result

        mock_run.side_effect = fake_ffmpeg

        seg1 = tmp_path / "seg1.mp3"
        seg2 = tmp_path / "seg2.mp3"
        seg1.write_bytes(b"dummy audio 1")
        seg2.write_bytes(b"dummy audio 2")

        output = tmp_path / "final.mp3"
        ok = _ffmpeg_concat([seg1, seg2], output)
        assert ok
        assert output.exists()
        assert output.stat().st_size > 0
        # Verify ffmpeg was called with concat demuxer
        assert mock_run.call_count == 1
        call_args = mock_run.call_args[0][0]
        assert "-f" in call_args and "concat" in call_args

    @patch("subprocess.run", new_callable=MagicMock)
    def test_concat_empty_returns_false(self, mock_run: MagicMock, tmp_path: Path):
        output = tmp_path / "final.mp3"
        ok = _ffmpeg_concat([], output)
        assert not ok
        assert mock_run.call_count == 0
