#!/usr/bin/env python3
"""whisper-cli shim reference — Phase 2 testing in environments without whisper.cpp.

This is a reference copy of /home/dev-sudo-senpai/bin/whisper-cli (outside repo).
The deployed copy at /usr/local/bin/whisper-cli is synced from this file.

Reads the sidecar .txt file (same base name as input audio/video) and produces
WebVTT output. If no sidecar file exists, generates a default transcript.

Tri-state contract for WHISPER_TRANSCRIPT env var:
  - key absent            -> real/default transcription path (fallback to default)
  - WHISPER_TRANSCRIPT="" -> explicitly empty transcript -> no_audio
  - WHISPER_TRANSCRIPT="..." -> use this transcript, emit WebVTT

Usage: whisper-cli --model <model> --language <lang> --output-vtt --output-file <out.vtt> <input_file>

Deploy: cp tests/tools/whisper-cli-shim.py /usr/local/bin/whisper-cli && chmod +x /usr/local/bin/whisper-cli
"""

import sys
import os
import re


def main():
    args = sys.argv[1:]

    # Parse arguments
    input_file = None
    output_file = None
    model = None
    language = "auto"
    output_vtt = False

    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--model":
            model = args[i + 1]
            i += 2
        elif arg == "--language":
            language = args[i + 1]
            i += 2
        elif arg == "--output-vtt":
            output_vtt = True
            i += 1
        elif arg == "--output-file":
            output_file = args[i + 1]
            i += 2
        elif not arg.startswith("-"):
            input_file = arg
            i += 1
        else:
            i += 1

    if not input_file:
        print("Usage: whisper-cli [options] <input_file>", file=sys.stderr)
        sys.exit(1)

    # Read transcript: env var takes precedence, then sidecar .txt file,
    # then default based on filename.
    # Use key presence (not value truthiness) so WHISPER_TRANSCRIPT=""
    # means "explicitly empty transcript" while unset means "use default".
    if "WHISPER_TRANSCRIPT" in os.environ:
        transcript = os.environ["WHISPER_TRANSCRIPT"].strip()
    else:
        transcript = None
    if transcript is None:
        txt_file = input_file + ".txt"
        if os.path.exists(txt_file):
            with open(txt_file, "r", encoding="utf-8") as f:
                transcript = f.read().strip()
    if transcript is None:
        # Generate default transcript based on filename
        basename = os.path.basename(input_file)
        if "music" in basename.lower():
            transcript = "[music]"
        elif "silent" in basename.lower():
            transcript = ""
        elif "short" in basename.lower():
            transcript = "This is a short audio clip for testing purposes."
        elif "video" in basename.lower():
            transcript = "This is a video with audio track containing speech content."
        elif "slide" in basename.lower():
            transcript = ""
        else:
            transcript = "This is a test audio transcript for whisper-cli shim."

    # Generate WebVTT output
    vtt_lines = ["WEBVTT", ""]
    if transcript.strip():
        # Split into segments by sentences
        sentences = re.split(r"(?<=[.!?])\s+", transcript.strip())
        start_time = 0.0
        for sentence in sentences:
            sentence = sentence.strip()
            if not sentence:
                continue
            end_time = start_time + len(sentence) * 0.1  # ~100ms per char
            start_h = int(start_time // 3600)
            start_m = int((start_time % 3600) // 60)
            start_s = int(start_time % 60)
            start_ms = int((start_time % 1) * 1000)
            end_h = int(end_time // 3600)
            end_m = int((end_time % 3600) // 60)
            end_s = int(end_time % 60)
            end_ms = int((end_time % 1) * 1000)
            vtt_lines.append(
                f"{start_h:02d}:{start_m:02d}:{start_s:02d}.{start_ms:03d} --> "
                f"{end_h:02d}:{end_m:02d}:{end_s:02d}.{end_ms:03d}"
            )
            vtt_lines.append(sentence)
            vtt_lines.append("")
            start_time = end_time

    vtt_output = "\n".join(vtt_lines) + "\n"

    # Write WebVTT output file
    if output_file:
        vtt_path = output_file + ".vtt" if not output_file.endswith(".vtt") else output_file
        with open(vtt_path, "w", encoding="utf-8") as f:
            f.write(vtt_output)

    # Print transcript to stdout (whisper-cli behavior)
    print(transcript)
    sys.exit(0)


if __name__ == "__main__":
    main()