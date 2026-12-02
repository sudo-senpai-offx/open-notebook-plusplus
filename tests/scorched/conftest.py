"""
Scorched-earth test fixtures.

Generates ~200 files on demand from a small set of checked-in fixtures:
- Copy checked-in small fixtures (markdown, code, HTML, JSON, CSV)
- Generate PDFs from markdown using reportlab
- Generate DOCX from markdown using python-docx
- Copy checked-in audio fixtures (if present)
- Generate corrupt files (zero-byte, truncated, malformed headers)

Designed for determinism: same inputs → same outputs every run.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

# ── Paths ──────────────────────────────────────────────────────────────

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
SMALL_DIR = FIXTURES_DIR / "small"
AUDIO_DIR = FIXTURES_DIR / "audio"
CORRUPT_DIR = FIXTURES_DIR / "corrupt"

PDF_BINARY = shutil.which("pdftotext")

# ── API server fixtures (copied from tests/system/conftest.py) ─────────
# pytest does not load tests/system/conftest.py for tests/scorched/ tests,
# so we replicate the server fixtures here with a different port.


def _find_free_port() -> int:
    """Find a free TCP port for the API server."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
async def api_base_url(surreal_db: str) -> str:
    """Start the FastAPI server (uvicorn) and yield its base URL.

    The server runs for the whole test session. Tests use httpx to make
    real HTTP requests against it.

    Depends on the root conftest's ``surreal_db`` fixture (session-scoped),
    which starts SurrealDB if a binary is available and creates the
    onpp_test/test namespace/database.
    """
    import os as _os

    env = dict(_os.environ)
    env["SURREAL_NAMESPACE"] = "onpp_test"
    env["SURREAL_DATABASE"] = "test"
    env["SURREAL_USER"] = os.environ.get("SURREAL_USER", "root")
    env["SURREAL_PASSWORD"] = os.environ.get("SURREAL_PASSWORD", "root")
    env["OPEN_NOTEBOOK_PASSWORD"] = ""
    env["OPEN_NOTEBOOK_REQUIRE_AUTH"] = "false"
    # Pin to system-test SurrealDB
    env["SURREAL_URL"] = surreal_db

    port = _find_free_port()
    url = f"http://127.0.0.1:{port}"

    # Redirect stderr to a temp file instead of PIPE. The uvicorn process
    # emits a high volume of DEBUG log lines (one per SQL query) which would
    # fill the PIPE buffer and block the process, hanging the HTTP server.
    err_file = tempfile.NamedTemporaryFile(mode="w+b", delete=False)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "open_notebook.api.main:app",
         "--host", "127.0.0.1", "--port", str(port)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=err_file,
    )
    err_file_path = err_file.name
    err_file.close()

    # Wait for the server to be ready
    base_url = url
    deadline = time.time() + 600.0
    while time.time() < deadline:
        if proc.poll() is not None:
            # Server died
            with open(err_file_path, "rb") as f:
                err = f.read()
            os.unlink(err_file_path)
            pytest.fail(
                f"API server exited early (code {proc.returncode}).\n"
                f"stderr: {err.decode(errors='replace')}"
            )
        try:
            async with httpx.AsyncClient() as client:
                r = await client.get(f"{base_url}/api/config", timeout=2.0)
                if r.status_code == 200:
                    break
        except (httpx.ConnectError, httpx.ReadTimeout):
            pass
        await asyncio.sleep(0.5)
    else:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        with open(err_file_path, "rb") as f:
            err = f.read()
        os.unlink(err_file_path)
        pytest.fail(
            f"API server did not become ready on {base_url}.\n"
            f"stderr: {err.decode(errors='replace')}"
        )

    yield base_url

    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    try:
        os.unlink(err_file_path)
    except FileNotFoundError:
        pass


@pytest.fixture
async def http_client(api_base_url: str) -> httpx.AsyncClient:
    """HTTP client against the running API server."""
    async with httpx.AsyncClient(base_url=api_base_url, timeout=30.0) as client:
        yield client


# ── Test helpers ───────────────────────────────────────────────────────


def _try_import(module_name: str) -> bool:
    try:
        __import__(module_name)
        return True
    except ImportError:
        return False


REPORTLAB_AVAILABLE = _try_import("reportlab")
PYDOCX_AVAILABLE = _try_import("docx")


# ── Fixture ────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def scorched_fixtures(tmp_path_factory):
    """
    Build a directory of ~200 files for scorched-earth testing.

    Returns a Path to the fixture directory containing subdirectories:
      small/   — checked-in text/code/HTML/JSON/CSV fixtures
      pdf/     — generated PDFs (from markdown via reportlab)
      docx/    — generated DOCX (from markdown via python-docx)
      audio/   — checked-in audio fixtures
      corrupt/ — corrupt files (zero-byte, truncated, malformed)
    """
    root = tmp_path_factory.mktemp("scorched_fixtures")

    # 1. Copy checked-in small fixtures
    small_dst = root / "small"
    if SMALL_DIR.exists():
        shutil.copytree(SMALL_DIR, small_dst)
    else:
        small_dst.mkdir(parents=True)
        pytest.fail(f"Small fixtures directory missing: {SMALL_DIR}")

    # 2. Generate PDFs from markdown (deterministic, using reportlab)
    pdf_dst = root / "pdf"
    pdf_dst.mkdir(parents=True)
    md_files = sorted(small_dst.glob("*.md"))
    for md in md_files[:35]:
        pdf_path = pdf_dst / f"{md.stem}.pdf"
        _generate_pdf(md, pdf_path)

    # 3. Generate DOCX from markdown
    docx_dst = root / "docx"
    docx_dst.mkdir(parents=True)
    for md in md_files[:20]:
        docx_path = docx_dst / f"{md.stem}.docx"
        _generate_docx(md, docx_path)

    # 4. Audio fixtures
    audio_dst = root / "audio"
    audio_dst.mkdir(parents=True)
    if AUDIO_DIR.exists():
        shutil.copytree(AUDIO_DIR, audio_dst, dirs_exist_ok=True)
    else:
        _generate_silent_audio(audio_dst)

    # 5. Corrupt files
    corrupt_dst = root / "corrupt"
    corrupt_dst.mkdir(parents=True)
    _generate_corrupt_files(corrupt_dst)

    return root


# ── PDF generation (reportlab) ────────────────────────────────────────

def _generate_pdf(md_path: Path, pdf_path: Path) -> None:
    """Generate a PDF from a markdown file using reportlab.

    Falls back to writing the raw markdown text as PDF content if
    reportlab is unavailable.
    """
    if not REPORTLAB_AVAILABLE:
        # Write raw text as minimal PDF content (not a valid PDF, but
        # enough to test the "not a real PDF" failure path)
        pdf_path.write_bytes(b"%PDF-1.4\n%%EOF\n")
        return

    from reportlab.lib.pagesizes import letter
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet

    text = md_path.read_text(encoding="utf-8", errors="replace")
    styles = getSampleStyleSheet()
    story = []
    for line in text.split("\n"):
        if line.startswith("# "):
            story.append(Paragraph(line[2:], styles["Heading1"]))
        elif line.startswith("## "):
            story.append(Paragraph(line[3:], styles["Heading2"]))
        elif line.startswith("- "):
            story.append(Paragraph(line, styles["Bullet"]))
        elif line.strip():
            story.append(Paragraph(line, styles["BodyText"]))
        story.append(Spacer(1, 6))

    doc = SimpleDocTemplate(str(pdf_path), pagesize=letter)
    doc.build(story)


# ── DOCX generation (python-docx) ─────────────────────────────────────

def _generate_docx(md_path: Path, docx_path: Path) -> None:
    """Generate a DOCX from a markdown file using python-docx."""
    if not PYDOCX_AVAILABLE:
        docx_path.write_bytes(b"PK\x03\x04")  # ZIP magic, not valid DOCX
        return

    from docx import Document

    text = md_path.read_text(encoding="utf-8", errors="replace")
    doc = Document()
    for line in text.split("\n"):
        if line.startswith("# "):
            doc.add_heading(line[2:], level=1)
        elif line.startswith("## "):
            doc.add_heading(line[3:], level=2)
        elif line.startswith("- "):
            doc.add_paragraph(line, style="List Bullet")
        elif line.strip():
            doc.add_paragraph(line)

    doc.save(str(docx_path))


# ── Audio generation ──────────────────────────────────────────────────

def _generate_silent_audio(audio_dst: Path) -> None:
    """Generate a short silent MP3 (30 seconds) if ffmpeg is available."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        # Write a minimal MP3-like file (not valid, tests failure path)
        for i in range(3):
            (audio_dst / f"audio-{i}.mp3").write_bytes(b"ID3\x03\x00\x00\x00")
        return

    import subprocess

    for i in range(3):
        out = audio_dst / f"audio-{i}.mp3"
        subprocess.run(
            [
                ffmpeg, "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                "-t", "30", "-q:a", "9", str(out),
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


# ── Corrupt files ─────────────────────────────────────────────────────

def _generate_corrupt_files(corrupt_dst: Path) -> None:
    """Generate corrupt files: zero-byte, truncated, malformed headers."""
    # Zero-byte files
    (corrupt_dst / "zero-byte.md").write_bytes(b"")
    (corrupt_dst / "zero-byte.pdf").write_bytes(b"")

    # Truncated PDF (starts with %PDF- but cut off)
    (corrupt_dst / "truncated.pdf").write_bytes(b"%PDF-1.4\n1 0 obj")

    # Malformed PDF (valid magic but garbage after)
    (corrupt_dst / "malformed.pdf").write_bytes(
        b"%PDF-1.4\n\x00\x01\x02\x03\x04\x05 garbage"
    )

    # Text file with null bytes
    (corrupt_dst / "null-bytes.txt").write_bytes(b"hello\x00\x01\x02world")

    # Binary masquerading as text
    (corrupt_dst / "binary-as-md.md").write_bytes(
        bytes(range(256)) * 10
    )
