#!/usr/bin/env python3
"""
Generate the 8 Phase 2 audio/video ingestion fixtures under tests/fixtures/ingest/.

Fixture composition (5 audio + 3 video):

| # | File | Type | Extractor path | Notes |
|---|------|------|----------------|-------|
| 1 | clear-speech.mp3 | audio | whisper.cpp base.en | Clean lecture audio, native English |
| 2 | accented-speech.mp3 | audio | whisper.cpp base.en | Non-native English accent |
| 3 | noisy-speech.mp3 | audio | whisper.cpp base.en | Speech + background noise |
| 4 | music-only.mp3 | audio | whisper.cpp base.en | No speech — tests no-speech detection |
| 5 | empty.mp3 | audio | whisper.cpp base.en | 0 bytes — tests rejection |
| 6 | video-with-audio.mp4 | video | whisper.cpp base.en | Talking-head lecture, audio track present |
| 7 | silent-slides.mp4 | video | whisper.cpp base.en + optional OCR | Text frames, no audio |
| 8 | short-clip.mp4 | video | whisper.cpp base.en | < 30s clip — edge case |

All fixtures are generated deterministically (espeak TTS + numpy noise +
ffmpeg muxing). No network downloads. Committed to the repo; tests must NOT
download or mock them.

Requirements to run: ffmpeg, ffprobe, espeak, lame, numpy, scipy.
Run:  python tests/fixtures/ingest/generate_av_fixtures.py
"""
from pathlib import Path

import numpy as np
from scipy.io import wavfile

OUT = Path(__file__).resolve().parent
OUT.mkdir(parents=True, exist_ok=True)

SAMPLE_RATE = 16000  # whisper.cpp native rate
DURATION_SEC = 30    # base fixture duration

# ── Deterministic text for all TTS fixtures ─────────────────────────────
CLEAR_TEXT = (
    "The mitochondria is the powerhouse of the cell. "
    "It produces ATP through cellular respiration. "
    "This process converts glucose and oxygen into energy. "
    "Every eukaryotic cell contains hundreds of mitochondria. "
    "This is a clear speech fixture for Phase 2 audio ingestion testing."
)

ACCENTED_TEXT = (
    "Ze mitochondria iz ze powerhouse of ze cell. "
    "It produces ATP trough cellular respiration. "
    "Zis process converts glucose and oxygen into energy. "
    "Every eukaryotic cell contains hundreds of mitochondria. "
    "Zis is an accented speech fixture for Phase 2 audio ingestion testing."
)

# ── Helpers ─────────────────────────────────────────────────────────────

def _run(cmd: list[str]) -> None:
    """Run a shell command, failing loudly on error."""
    import subprocess
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(cmd)}\n"
            f"stderr: {result.stderr}"
        )

def _espeak_to_wav(text: str, voice: str, out_path: Path) -> None:
    """Generate WAV via espeak TTS, then resample to 16 kHz mono."""
    tmp_wav = out_path.with_suffix(".tmp.wav")
    _run(["espeak", "-v", voice, "-s", "150", "-w", str(tmp_wav), text])
    # Resample to whisper.cpp's native 16 kHz mono
    _run([
        "ffmpeg", "-y", "-i", str(tmp_wav),
        "-ar", str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le",
        str(out_path),
    ])
    tmp_wav.unlink()

def _wav_to_mp3(wav_path: Path, mp3_path: Path) -> None:
    """Encode WAV to MP3 via lame."""
    _run(["lame", "--quiet", "-m", "m", "-b", "64", str(wav_path), str(mp3_path)])

def _add_noise(samples: np.ndarray, noise_level: float = 0.3) -> np.ndarray:
    """Add deterministic background noise to audio samples."""
    rng = np.random.default_rng(42)
    noise = rng.normal(0, noise_level, size=samples.shape)
    mixed = samples + noise
    return np.clip(mixed, -1.0, 1.0)

def _synthesize_music(duration_sec: int, sample_rate: int) -> np.ndarray:
    """Synthesize deterministic musical chords (no speech)."""
    t = np.linspace(0, duration_sec, sample_rate * duration_sec, endpoint=False)
    # C major chord: C4 (261.63), E4 (329.63), G4 (392.00)
    chord = (
        0.3 * np.sin(2 * np.pi * 261.63 * t)
        + 0.3 * np.sin(2 * np.pi * 329.63 * t)
        + 0.3 * np.sin(2 * np.pi * 392.00 * t)
    )
    return np.clip(chord, -1.0, 1.0)

# ── 1. clear-speech.mp3 ─────────────────────────────────────────────────
clear_wav = OUT / "clear-speech.wav"
_espeak_to_wav(CLEAR_TEXT, "en-us", clear_wav)
_wav_to_mp3(clear_wav, OUT / "clear-speech.mp3")
clear_wav.unlink()

# ── 2. accented-speech.mp3 ──────────────────────────────────────────────
accented_wav = OUT / "accented-speech.wav"
_espeak_to_wav(ACCENTED_TEXT, "en-gb", accented_wav)
_wav_to_mp3(accented_wav, OUT / "accented-speech.mp3")
accented_wav.unlink()

# ── 3. noisy-speech.mp3 ─────────────────────────────────────────────────
noisy_wav = OUT / "noisy-speech.wav"
_espeak_to_wav(CLEAR_TEXT, "en-us", noisy_wav)
sr, samples = wavfile.read(noisy_wav)
samples_f = samples.astype(np.float32) / np.iinfo(samples.dtype).max
noisy_samples = _add_noise(samples_f, noise_level=0.25)
noisy_int = (noisy_samples * np.iinfo(samples.dtype).max).astype(samples.dtype)
wavfile.write(noisy_wav, sr, noisy_int)
_wav_to_mp3(noisy_wav, OUT / "noisy-speech.mp3")
noisy_wav.unlink()

# ── 4. music-only.mp3 ───────────────────────────────────────────────────
music_samples = _synthesize_music(DURATION_SEC, SAMPLE_RATE)
music_wav = OUT / "music-only.wav"
wavfile.write(music_wav, SAMPLE_RATE, (music_samples * 32767).astype(np.int16))
_wav_to_mp3(music_wav, OUT / "music-only.mp3")
music_wav.unlink()

# ── 5. empty.mp3 ────────────────────────────────────────────────────────
(OUT / "empty.mp3").write_bytes(b"")

# ── 6. video-with-audio.mp4 ─────────────────────────────────────────────
# Black video + clear speech audio track
_video_with_audio = OUT / "video-with-audio.mp4"
_run([
    "ffmpeg", "-y",
    "-f", "lavfi", "-i", f"color=c=black:s=640x480:d={DURATION_SEC}",
    "-i", str(OUT / "clear-speech.mp3"),
    "-c:v", "libx264", "-c:a", "copy", "-shortest",
    str(_video_with_audio),
])

# ── 7. silent-slides.mp4 ────────────────────────────────────────────────
# Video with text frames (drawtext), NO audio track
_silent_slides = OUT / "silent-slides.mp4"
_run([
    "ffmpeg", "-y",
    "-f", "lavfi", "-i", f"color=c=black:s=640x480:d={DURATION_SEC}",
    "-vf", "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:"
           "text='Slide Content':x=(w-text_w)/2:y=(h-text_h)/2:"
           "fontsize=40:fontcolor=white",
    "-c:v", "libx264", "-an", "-shortest",
    str(_silent_slides),
])

# ── 8. short-clip.mp4 ───────────────────────────────────────────────────
# Short clip (< 30s) with audio
_short_clip = OUT / "short-clip.mp4"
_run([
    "ffmpeg", "-y",
    "-f", "lavfi", "-i", "color=c=black:s=640x480:d=10",
    "-i", str(OUT / "clear-speech.mp3"),
    "-c:v", "libx264", "-c:a", "copy", "-t", "10", "-shortest",
    str(_short_clip),
])

print(f"Generated 8 AV fixtures in {OUT}")
for f in sorted(OUT.iterdir()):
    if f.suffix in (".mp3", ".mp4"):
        size = f.stat().st_size
        print(f"  {f.name}  ({size} bytes)")
