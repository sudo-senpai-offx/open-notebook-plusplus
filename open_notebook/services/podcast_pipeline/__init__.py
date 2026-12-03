"""Podcast pipeline module (Commit 10).

Implements the per-segment TTS + audio assembly pipeline referenced by
commands/podcast_commands.run_podcast_pipeline_command. Stages:

1. validate_profiles   — load episode_profile + speaker_profile from SurrealDB
2. resolve_models      — resolve outline/transcript/TTS model configs
3. generate_outline    — regulated pipeline (dense_facts) for outline
4. generate_transcript — regulated pipeline (dense_facts) for transcript
5. segment_transcript  — split transcript into per-speaker PodcastSegment rows
6. synthesize_segments — per-segment TTS via tts_service (piper -> edge-tts)
7. assemble_audio      — ffmpeg concatenation of segment audio into final MP3
8. persist_episode     — save episode with audio_file, transcript, outline
"""

from open_notebook.services.podcast_pipeline.pipeline import run_pipeline

__all__ = ["run_pipeline"]
