#!/usr/bin/env python3
"""
Measure whisper.cpp RTF, peak RSS, and WER on the Phase 2 clear-speech fixture.

This is the measurement gate for Phase 2 Step 2.3. It runs BEFORE any
extractor code is written. The output determines the default model:

  - If base.en RTF >= 1.0 OR peak RSS > 450 MB → default = tiny.en
  - Otherwise → default = base.en

Usage:
    python tests/fixtures/ingest/measure_av_rtf.py

Requirements: whisper.cpp binary (whisper-cli), quantized models (tiny.en, base.en),
              ffmpeg, psutil.
"""
from pathlib import Path
import json
import subprocess
import sys
import time

try:
    import psutil
except ImportError:
    psutil = None

OUT = Path(__file__).resolve().parent
FIXTURE = OUT / "clear-speech.mp3"
REFERENCE_TRANSCRIPT = (
    "The mitochondria is the powerhouse of the cell. "
    "It produces ATP through cellular respiration. "
    "It produces ATP through cellular respiration. "
    "This process converts glucose and oxygen into energy. "
    "Every eukaryotic cell contains hundreds of mitochondria. "
    "This is a clear speech fixture for Phase 2 audio ingestion testing."
)

# whisper.cpp model paths — adjust these for your target device
MODEL_DIR = Path("/home/dev-sudo-senpai/whisper.cpp/models")
TINY_MODEL = MODEL_DIR / "ggml-tiny.en.bin"
BASE_MODEL = MODEL_DIR / "ggml-base.en.bin"
WHISPER_BIN = Path("/home/dev-sudo-senpai/whisper.cpp/build/bin/whisper-cli")  # adjust for your install


def _wer(reference: str, hypothesis: str) -> float:
    """Simple Word Error Rate (Levenshtein distance / reference word count)."""
    ref_words = reference.lower().split()
    hyp_words = hypothesis.lower().split()

    # Levenshtein distance
    d = [[0] * (len(hyp_words) + 1) for _ in range(len(ref_words) + 1)]
    for i in range(len(ref_words) + 1):
        d[i][0] = i
    for j in range(len(hyp_words) + 1):
        d[0][j] = j
    for i in range(1, len(ref_words) + 1):
        for j in range(1, len(hyp_words) + 1):
            cost = 0 if ref_words[i - 1] == hyp_words[j - 1] else 1
            d[i][j] = min(
                d[i - 1][j] + 1,      # deletion
                d[i][j - 1] + 1,      # insertion
                d[i - 1][j - 1] + cost,  # substitution
            )
    return d[len(ref_words)][len(hyp_words)] / max(1, len(ref_words))


def _measure(model_path: Path, label: str) -> dict | None:
    """Run whisper-cli on the fixture, measure RTF + peak RSS."""
    if not WHISPER_BIN.exists():
        print(f"SKIP: whisper-cli not found at {WHISPER_BIN}")
        print(f"      Install whisper.cpp and set WHISPER_BIN to run measurement.")
        return None
    if not model_path.exists():
        print(f"SKIP: model not found at {model_path}")
        print(f"      Download ggml-{label.split('.')[0]}.en-q5_1.bin to {MODEL_DIR}")
        return None
    if not FIXTURE.exists():
        print(f"SKIP: fixture not found at {FIXTURE}")
        return None

    start = time.monotonic()
    proc = subprocess.Popen(
        [
            str(WHISPER_BIN),
            "-m", str(model_path),
            "-f", str(FIXTURE),
            "--output-txt",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    # Track peak RSS while whisper runs
    peak_rss_mb = 0.0
    if psutil:
        try:
            p = psutil.Process(proc.pid)
            while proc.poll() is None:
                try:
                    rss = p.memory_info().rss / (1024 * 1024)
                    peak_rss_mb = max(peak_rss_mb, rss)
                except psutil.NoSuchProcess:
                    break
                time.sleep(0.05)
        except psutil.NoSuchProcess:
            pass

    stdout, stderr = proc.communicate()
    elapsed = time.monotonic() - start

    if proc.returncode != 0:
        print(f"ERROR: {label} failed with code {proc.returncode}")
        print(f"       stderr: {stderr.decode()[:500]}")
        return None

    # Parse whisper-cli output for RTF info if available
    output = stdout.decode() + stderr.decode()

    # Get audio duration from ffprobe
    dur_result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(FIXTURE)],
        capture_output=True, text=True,
    )
    try:
        duration_sec = float(dur_result.stdout.strip())
    except ValueError:
        duration_sec = 0.0

    rtf = elapsed / duration_sec if duration_sec > 0 else 0.0

    # Extract transcribed text from whisper-cli output
    # whisper-cli writes to stdout and also creates a .txt file
    txt_path = FIXTURE.with_suffix(".txt")
    hypothesis = ""
    if txt_path.exists():
        hypothesis = txt_path.read_text(encoding="utf-8").strip()
        txt_path.unlink()
    else:
        # Fallback: parse from stdout
        hypothesis = output.strip()

    wer = _wer(REFERENCE_TRANSCRIPT, hypothesis)

    result = {
        "label": label,
        "model": str(model_path),
        "wall_time_sec": round(elapsed, 3),
        "duration_sec": round(duration_sec, 3),
        "rtf": round(rtf, 4),
        "peak_rss_mb": round(peak_rss_mb, 1),
        "wer": round(wer, 4),
        "transcript_chars": len(hypothesis),
    }

    print(f"\n{label} ({model_path.name}):")
    print(f"  wall time:   {result['wall_time_sec']}s")
    print(f"  duration:    {result['duration_sec']}s")
    print(f"  RTF:         {result['rtf']}  ({'<' if rtf < 1.0 else '>'} 1.0 real-time)")
    print(f"  peak RSS:    {result['peak_rss_mb']} MB  ({'<' if peak_rss_mb <= 450 else '>'} 450 MB ceiling)")
    print(f"  WER:         {result['wer']} ({'<' if wer < 0.05 else '>'} 5%)")
    print(f"  transcript:  {hypothesis[:100]}...")

    return result


def main() -> None:
    print("=" * 60)
    print("Phase 2 whisper.cpp measurement gate")
    print("=" * 60)

    results = {}
    for label, model_path in [("tiny.en", TINY_MODEL), ("base.en", BASE_MODEL)]:
        result = _measure(model_path, label)
        if result:
            results[label] = result

    # Determine default model
    base = results.get("base.en")
    tiny = results.get("tiny.en")

    print("\n" + "=" * 60)
    print("DEFAULT MODEL DECISION")
    print("=" * 60)

    if not base and not tiny:
        print("NEITHER model measurable — whisper.cpp not installed on this device.")
        print("   Run this script on the target device after installing whisper.cpp.")
        print("   Default model is UNDETERMINED until measurement completes.")
        sys.exit(0)

    if base:
        rtf_fail = base["rtf"] >= 1.0
        rss_fail = base["peak_rss_mb"] > 450
        if rtf_fail or rss_fail:
            print(f"base.en: RTF={base['rtf']} {'FAIL' if rtf_fail else 'pass'} | "
                  f"RSS={base['peak_rss_mb']}MB {'FAIL' if rss_fail else 'pass'} "
                  f"(>450MB ceiling)")
            print(f"→ DEFAULT MODEL: tiny.en")
            default = "tiny.en"
        else:
            print(f"base.en: RTF={base['rtf']} pass | RSS={base['peak_rss_mb']}MB pass")
            print(f"→ DEFAULT MODEL: base.en")
            default = "base.en"
    elif tiny:
        print("base.en not measurable, tiny.en is — defaulting to tiny.en")
        default = "tiny.en"

    print(f"\nDEFAULT: {default}")
    print("Update docs/AUDIO_VIDEO_PIPELINE.md Section 7 with these measured values.")
    print("=" * 60)


if __name__ == "__main__":
    main()
