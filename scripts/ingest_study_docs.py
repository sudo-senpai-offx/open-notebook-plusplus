"""
Ingest Study Docs directory into ON++ notebooks and sources.

Scans /home/dev-sudo-senpai/Documents/Study Docs/:
- Each course folder -> ON++ Notebook
- Each lecture file -> Source (excluding .xopp Xournal notes)
- Extracts text directly from PDFs/PPTs (pdfminer.six / python-pptx)
- Links sources to notebooks

Usage:
    python scripts/ingest_study_docs.py
    python scripts/ingest_study_docs.py --dry-run
"""

from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

from open_notebook.domain.notebook import Asset, Notebook, Source
from open_notebook.database.repository import repo_query
from open_notebook.storage.blobs import store_bytes

STUDY_DOCS_DIR = Path("/home/dev-sudo-senpai/Documents/Study Docs")

# Course field mapping — matches domain's allowed values
COURSE_FIELDS = {
    "GTB204": "biology",
    "GTB221": "biology",
    "GTB224": "biology",
    "GTU301": "cultural",
    "LHP412": "cultural",
}

COURSE_DURATION_DAYS = 14  # Days until exam

EXCLUDED_EXTENSIONS = {".xopp", ".pdf#"}  # .xopp = Xournal notes, .pdf# = lock file


def _sha256_of_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


import hashlib  # noqa: E402


def _extract_text_from_pdf(file_path: Path) -> str:
    """Extract text from a PDF using pdfminer.six."""
    from pdfminer.high_level import extract_text
    try:
        return extract_text(str(file_path)) or ""
    except Exception as e:
        logger.warning(f"pdfminer failed for {file_path}: {e}")
        return ""


def _extract_text_from_pptx(file_path: Path) -> str:
    """Extract text from a PPTX using python-pptx."""
    from pptx import Presentation
    try:
        prs = Presentation(str(file_path))
        parts = []
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    parts.append(shape.text_frame.text)
        return "\n".join(parts)
    except Exception as e:
        logger.warning(f"python-pptx failed for {file_path}: {e}")
        return ""


async def ingest_study_docs(dry_run: bool = False):
    study_docs = Path(STUDY_DOCS_DIR)

    if not study_docs.exists():
        print(f"❌ Study Docs directory not found: {study_docs}")
        return 1

    course_folders = sorted([d for d in study_docs.iterdir() if d.is_dir()])
    print(f"📚 Found {len(course_folders)} course folders")

    total_notebooks = 0
    total_sources = 0
    total_skipped = 0
    total_text_extracted = 0

    for course_folder in course_folders:
        course_code = course_folder.name
        print(f"\n{'='*60}")
        print(f"Processing course: {course_code}")
        print(f"{'='*60}")

        # Check if notebook already exists
        rows = await repo_query(
            "SELECT id FROM notebook WHERE name = $name",
            {"name": course_code},
        )
        existing_id = None
        if rows and len(rows) > 0:
            inner = rows[0] if isinstance(rows[0], list) else rows
            if inner and len(inner) > 0:
                row = inner[0]
                if isinstance(row, dict):
                    existing_id = str(row.get("id", ""))

        if dry_run:
            print(f"   [DRY RUN] Would create/get notebook: {course_code}")
            notebook_id = f"dry-run-{course_code}"
            total_notebooks += 1
        elif existing_id:
            notebook_id = existing_id
            print(f"✅ Notebook: {course_code} ({notebook_id}) [existing]")
            total_notebooks += 1
        else:
            notebook = Notebook(
                name=course_code,
                description=f"{course_code} — Imported from Study Docs",
                field=COURSE_FIELDS.get(course_code, "custom"),
                expected_completion_duration=COURSE_DURATION_DAYS,
                curated=True,
            )
            await notebook.save()
            notebook_id = str(notebook.id)
            total_notebooks += 1
            print(f"✅ Created notebook: {course_code} ({notebook_id})")

        # Process each file in the course folder
        files = sorted([f for f in course_folder.iterdir() if f.is_file()])
        print(f"📁 Found {len(files)} files")

        for file_path in files:
            if file_path.suffix.lower() in EXCLUDED_EXTENSIONS:
                print(f"   ⏭️  Skipping: {file_path.name}")
                total_skipped += 1
                continue

            print(f"   📄 Processing: {file_path.name}")

            if dry_run:
                print(f"      [DRY RUN] Would create source: {file_path.stem}")
                total_sources += 1
                continue

            try:
                # Read file bytes
                file_bytes = file_path.read_bytes()
                sha256 = hashlib.sha256(file_bytes).hexdigest()

                # Determine MIME type
                mime_type, _ = mimetypes.guess_type(str(file_path))
                if mime_type is None:
                    if file_path.suffix.lower() == ".pdf":
                        mime_type = "application/pdf"
                    elif file_path.suffix.lower() in (".pptx", ".ppt"):
                        mime_type = "application/vnd.ms-powerpoint"
                    else:
                        mime_type = "application/octet-stream"

                # Store file as blob (sync call, not async)
                store_bytes(file_bytes, sha256, file_path.name)

                # Create asset
                asset = Asset(
                    file_path=str(file_path),
                    filename=file_path.name,
                    size=len(file_bytes),
                )

                # Extract text from the file
                extracted_text = ""
                suffix = file_path.suffix.lower()
                if suffix == ".pdf":
                    extracted_text = _extract_text_from_pdf(file_path)
                elif suffix in (".pptx", ".ppt"):
                    extracted_text = _extract_text_from_pptx(file_path)

                # Create source
                source = Source(
                    notebook_id=notebook_id,
                    title=file_path.stem,
                    mime_type=mime_type,
                    asset=asset,
                    language="en",
                    topics=[],
                    status="ingested",
                    full_text=extracted_text,
                )
                await source.save()
                # Link source to notebook via reference edge so
                # Notebook.get_sources() and GET /sources?notebook_id= find it.
                await source.add_to_notebook(notebook_id, validate=False)
                total_sources += 1
                print(f"      ✅ Source: {file_path.stem} ({source.id}) [{len(extracted_text)} chars]")
                total_text_extracted += 1

            except Exception as e:
                print(f"      ❌ Failed: {file_path.name}: {e}")
                logger.exception(f"Failed to process {file_path}")

        print(f"✅ Course {course_code} complete")

    print(f"\n{'='*60}")
    print("🎉 Ingestion complete!")
    print(f"{'='*60}")
    print(f"   Notebooks: {total_notebooks}")
    print(f"   Sources: {total_sources}")
    print(f"   Text extracted: {total_text_extracted}")
    print(f"   Skipped: {total_skipped}")
    print(f"{'='*60}")

    return 0


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Ingest Study Docs into ON++")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without making changes",
    )
    args = parser.parse_args()

    exit_code = asyncio.run(ingest_study_docs(dry_run=args.dry_run))
    sys.exit(exit_code)
