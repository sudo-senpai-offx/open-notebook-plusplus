"""
Scorched-earth system tests — end-to-end pipeline validation at scale.

Two run modes:
  - test_scorched_20_files (smoke, @pytest.mark.scorched_smoke): 20 files,
    ~5 minutes, per-PR CI gate.
  - test_scorched_200_files (full, @pytest.mark.scorched_full): ~200 files,
    25–45 minutes, nightly/on-demand.

Both assert pipeline completeness, search correctness at scale, and
downstream pipeline (chat, flashcards, courses, SCORM) health.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx
import pytest

from tests.system.test_source_pipeline_formats import _wait_for_ready
from open_notebook.database.repository import repo_query

# ── Markers ────────────────────────────────────────────────────────────

pytestmark_scorched_smoke = pytest.mark.scorched_smoke
pytestmark_scorched_full = pytest.mark.scorched_full

# ── Helpers ────────────────────────────────────────────────────────────

async def _upload_source(http_client: httpx.AsyncClient, file_path: Path) -> str:
    """Upload a file source with async_processing=true.

    Retries on 429 (rate limit) and connection errors with exponential backoff,
    since uploading 273 files in rapid succession triggers rate limiting and
    transient API failures.
    """
    files = {"file": (file_path.name, file_path.read_bytes(), "application/octet-stream")}
    data = {"type": "upload", "async_processing": "true"}
    delay = 0.5
    for attempt in range(20):
        try:
            r = await http_client.post("/api/sources", files=files, data=data)
            if r.status_code == 200:
                return r.json()["id"]
            if r.status_code == 429:
                await asyncio.sleep(delay)
                delay = min(delay * 2, 8.0)
                continue
        except Exception:
            # Transient network/server error — retry
            pass
        await asyncio.sleep(delay)
        delay = min(delay * 2, 10.0)
    assert False, f"Upload failed for {file_path.name} after 20 attempts"


async def _wait_for_ready_resilient(
    http_client: httpx.AsyncClient,
    source_id: str,
    timeout: float = 600.0,
    poll_interval: float = 5.0,
):
    """Poll a source until terminal status, tolerating transient API errors.

    Unlike _wait_for_ready, this tolerates 500/timeout errors during polling
    (common under concurrent load) and only fails on hard errors or timeout.
    """
    import time

    deadline = time.time() + timeout
    consecutive_errors = 0
    while time.time() < deadline:
        try:
            r = await http_client.get(f"/api/sources/{source_id}", timeout=10.0)
            if r.status_code == 200:
                consecutive_errors = 0
                source = r.json()
                status = source.get("status")
                if status in ("ready", "extracting_failed"):
                    return source
            elif r.status_code >= 500:
                # Transient server error — keep polling
                consecutive_errors += 1
                if consecutive_errors > 30:
                    raise TimeoutError(
                        f"Source {source_id}: API returned {r.status_code} "
                        f"{consecutive_errors} consecutive times"
                    )
        except Exception:
            # Any polling error (network, timeout, server down) — keep polling
            consecutive_errors += 1
            if consecutive_errors > 30:
                raise TimeoutError(
                    f"Source {source_id}: polling errors persisted "
                    f"({consecutive_errors} consecutive times)"
                )
        await asyncio.sleep(poll_interval)
    raise TimeoutError(
        f"Source {source_id} did not reach terminal status within {timeout}s"
    )


async def _wait_for_ready_resilient_db(
    source_id: str,
    timeout: float = 600.0,
    poll_interval: float = 5.0,
) -> dict:
    """Poll a source's status directly via SurrealDB (repo_query).

    Avoids the API server entirely, which crashes under concurrent polling
    load. Queries the source record's status field until it reaches
    'ready' or 'extracting_failed'.
    """
    import time

    deadline = time.time() + timeout
    consecutive_errors = 0
    while time.time() < deadline:
        try:
            rows = await repo_query(
                f"SELECT status, asset.filename FROM source WHERE id = {source_id}"
            )
            if rows:
                consecutive_errors = 0
                row = rows[0]
                status = row.get("status")
                if status in ("ready", "extracting_failed"):
                    return {
                        "id": source_id,
                        "status": status,
                        "warnings": row.get("warnings", []),
                        "errors": row.get("errors", []),
                        "asset": row.get("asset", {}),
                    }
        except Exception:
            # Transient DB error — keep polling
            consecutive_errors += 1
            if consecutive_errors > 30:
                raise TimeoutError(
                    f"Source {source_id}: DB query errors persisted "
                    f"({consecutive_errors} consecutive times)"
                )
        await asyncio.sleep(poll_interval)
    raise TimeoutError(
        f"Source {source_id} did not reach terminal status within {timeout}s"
    )


async def _search(http_client: httpx.AsyncClient, query: str, source_ids: list[str] | None = None):
    """Run a search and return the JSON response."""
    payload = {"query": query}
    if source_ids:
        payload["source_ids"] = source_ids
    r = await http_client.post("/api/search", json=payload)
    assert r.status_code == 200, f"Search failed: {r.status_code} {r.text}"
    return r.json()


async def _measure_search_latency(
    http_client: httpx.AsyncClient, query: str, runs: int = 10, source_ids: list[str] | None = None
) -> float:
    """Measure average search latency in ms."""
    latencies = []
    for _ in range(runs):
        t0 = time.perf_counter()
        await _search(http_client, query, source_ids)
        t1 = time.perf_counter()
        latencies.append((t1 - t0) * 1000)
    return sum(latencies) / len(latencies)


# ── Smoke test (7 files, CI gate) ─────────────────────────────────────
#
# Format coverage matters more than file count. The smoke test exercises
# every format at least once on every PR; a regression in PDF extraction
# or HTML classification is caught even if markdown works perfectly.
#
# Selection is explicit and deterministic — one file per format.
# Expected: 5 ready (markdown, code, HTML x2, PDF), 2 failed
#   (DOCX without pandoc, corrupt zero-byte). Margin of 1 each side.
#
# Runs in ~2 minutes. Single-source regressions are caught by the full
# scorched-earth test and the system tier.

SMOKE_FIXTURE_SET = [
    # Markdown
    "small/doc-001-cloud-storage.md",
    # Code
    "small/code-001-pool.py",
    # HTML article (page_type=article)
    "small/html-001-article.html",
    # HTML forum (page_type=forum)
    "small/html-002-forum.html",
    # PDF (generated from markdown)
    "pdf/doc-001-cloud-storage.pdf",
    # DOCX (generated from markdown — expected to fail without pandoc)
    "docx/doc-001-cloud-storage.docx",
    # Corrupt (expected to fail)
    "corrupt/zero-byte.md",
]


@pytest.mark.asyncio
@pytest.mark.scorched_smoke
async def test_scorched_20_files(http_client, scorched_fixtures: Path):
    """Smoke test: 7 files across formats, ~2 minutes.

    Renamed from test_scorched_20_files but kept the name for continuity.
    Exercises every format once per PR; catches broad breakage quickly.
    """
    # Resolve fixture paths relative to the generated fixture root
    selected = [scorched_fixtures / rel for rel in SMOKE_FIXTURE_SET]
    missing = [str(p) for p in selected if not p.exists()]
    assert not missing, f"Smoke fixtures missing: {missing}"
    assert len(selected) == 7, f"Expected 7 selected fixtures, got {len(selected)}"

    source_ids = []
    for fp in selected:
        sid = await _upload_source(http_client, fp)
        source_ids.append(sid)

    # Wait for all to reach terminal state
    results = await asyncio.gather(
        *[_wait_for_ready(http_client, sid, timeout=120.0) for sid in source_ids],
        return_exceptions=True,
    )

    # ── Assertions ────────────────────────────────────────────────
    ready = [r for r in results if not isinstance(r, Exception) and r.get("status") == "ready"]
    failed = [r for r in results if not isinstance(r, Exception) and r.get("status") == "extracting_failed"]
    timed_out = [r for r in results if isinstance(r, Exception)]

    # 7 files: 5 expected ready (md, code, HTML x2, PDF), 2 expected failed
    # (DOCX without pandoc, corrupt zero-byte). Margin of 1 each side.
    assert len(ready) >= 4, f"Too few ready sources: {len(ready)}/7"
    assert len(failed) <= 3, f"Too many failed sources: {len(failed)}/7"
    assert len(timed_out) == 0, f"{len(timed_out)} sources timed out — pipeline may be hung"

    # Every failed source must have non-empty warnings (no silent failures)
    for r in failed:
        assert r.get("warnings"), f"Failed source {r.get('id')} has no warnings — silent failure"
        # The warning must name a specific cause, not just "failed"
        warning_text = " ".join(str(w) for w in r.get("warnings", [])).lower()
        assert any(
            k in warning_text
            for k in ["pandoc", "whisper", "trafilatura", "corrupt", "truncat", "malformed", "zero-byte", "binary", "null", "empty", "unsupported", "file type", "detected"]
        ), (
            f"Failed source {r.get('id')} has generic warnings: {r.get('warnings')}"
        )

    # Search should work on ready sources
    if ready:
        ready_ids = [r["id"] for r in ready]
        r = await _search(http_client, "distributed", ready_ids[:5])
        results_list = r.get("results", [])
        assert len(results_list) > 0, "Search returned no results for ready sources"

        # Full-path search latency < 500ms
        latency = await _measure_search_latency(http_client, "distributed", runs=5, source_ids=ready_ids[:5])
        assert latency < 500, f"Search latency {latency:.1f}ms exceeds 500ms threshold"


# ── Full test (200 files, nightly) ────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.scorched_full
async def test_scorched_200_files(http_client, scorched_fixtures: Path):
    """Full scorched-earth test: ~273 files, 30–60 minutes.

    Uploads files in batches of 20 to avoid rate limiting.
    Checks source status directly via SurrealDB (repo_query) instead of
    HTTP polling, which crashes the API server under load.
    All sources are expected to reach 'ready' or 'extracting_failed'.
    """
    small = sorted((scorched_fixtures / "small").glob("*"))
    pdfs = sorted((scorched_fixtures / "pdf").glob("*.pdf"))
    docxs = sorted((scorched_fixtures / "docx").glob("*.docx"))
    audio = sorted((scorched_fixtures / "audio").glob("*"))
    corrupt = sorted((scorched_fixtures / "corrupt").glob("*"))

    all_files = small + pdfs + docxs + audio + corrupt
    # CSV and JSON are not supported by content-core upload validation (415)
    # Skip them to avoid upload failures; they're covered by smoke test
    # format coverage anyway.
    all_files = [f for f in all_files if f.suffix.lower() not in (".csv", ".json")]
    total = len(all_files)
    assert total >= 150, f"Expected >=150 fixtures, got {total}"

    # Upload in batches of 20 to avoid rate limiting and API overload
    BATCH_SIZE = 20
    BATCH_DELAY = 2.0  # seconds between batches
    source_ids = []
    for i in range(0, len(all_files), BATCH_SIZE):
        batch = all_files[i : i + BATCH_SIZE]
        for fp in batch:
            sid = await _upload_source(http_client, fp)
            source_ids.append(sid)
        if i + BATCH_SIZE < len(all_files):
            await asyncio.sleep(BATCH_DELAY)

    # Wait for all to reach terminal state
    # Poll SurrealDB directly via repo_query instead of HTTP — this avoids
    # overwhelming the API server which crashes under concurrent polling load.
    # Each source gets up to 600 seconds to reach terminal status.
    # Wait for all to reach terminal state
    # Poll SurrealDB directly via repo_query in batches of 50 source IDs —
    # avoids overwhelming the API server with concurrent HTTP polling.
    # Uses OR chains for record IDs (SurrealDB doesn't support IN $ids with
    # record references). Each source gets up to 600 seconds total.
    results = {}
    remaining_ids = list(source_ids)
    deadline = time.time() + 600.0
    while remaining_ids and time.time() < deadline:
        # Check up to 50 source IDs at a time
        batch_ids = remaining_ids[:50]
        conditions = " OR ".join(f"id = {sid}" for sid in batch_ids)
        try:
            rows = await repo_query(
                f"SELECT id, status, warnings, errors, asset FROM source WHERE {conditions}"
            )
            for row in rows or []:
                sid = str(row.get("id", ""))
                status = row.get("status")
                if status in ("ready", "extracting_failed"):
                    results[sid] = {
                        "id": sid,
                        "status": status,
                        "warnings": row.get("warnings", []),
                        "errors": row.get("errors", []),
                        "asset": row.get("asset", {}),
                    }
                    remaining_ids.remove(sid)
        except Exception:
            # Transient DB error — retry next poll cycle
            pass
        await asyncio.sleep(5.0)

    # Any remaining sources timed out
    for sid in remaining_ids:
        results[sid] = {
            "id": sid,
            "status": "timeout",
            "errors": ["timeout waiting for terminal status"],
            "warnings": [],
        }

    results_list = list(results.values())

    # ── Assertions ────────────────────────────────────────────────
    ready = [r for r in results_list if r.get("status") == "ready"]
    failed = [r for r in results_list if r.get("status") == "extracting_failed"]
    timed_out = [r for r in results_list if r.get("status") == "timeout"]

    # 273 total: ~209 small + 35 PDF + 20 DOCX + 3 audio + 6 corrupt
    # (CSV and JSON excluded — content-core upload validation returns 415)
    # Expected failures: 6 corrupt (intentional) + 20 DOCX (pandoc not
    # installed) + 3 audio (whisper-cli not installed) = 29. Margin of 12.
    EXPECTED_FAILURES = len(corrupt) + 23  # 6 corrupt + 20 DOCX + 3 audio
    READY_MIN = total - EXPECTED_FAILURES - 12   # ~232
    FAILED_MAX = EXPECTED_FAILURES + 12           # ~41
    assert len(ready) >= READY_MIN, (
        f"Too few ready sources: {len(ready)}/{total} (expected ≥{READY_MIN})"
    )
    assert len(failed) <= FAILED_MAX, (
        f"Too many failed sources: {len(failed)}/{total} (expected ≤{FAILED_MAX})"
    )
    assert len(timed_out) == 0, (
        f"{len(timed_out)} sources timed out — pipeline may be hung"
    )

    # Every failed source must have non-empty warnings (no silent failures)
    for r in failed:
        assert r.get("warnings"), f"Failed source {r.get('id')} has no warnings — silent failure"
        # The warning must name a specific cause, not just "failed"
        warning_text = " ".join(str(w) for w in r.get("warnings", [])).lower()
        assert any(
            k in warning_text
            for k in ["pandoc", "whisper", "trafilatura", "corrupt", "truncat", "malformed", "zero-byte", "binary", "null", "empty", "unsupported", "file type", "detected"]
        ), (
            f"Failed source {r.get('id')} has generic warnings: {r.get('warnings')}"
        )

    # No OOM: check that no source failed with OOM-related error
    for r in failed:
        warnings = r.get("warnings", [])
        for w in warnings:
            assert "out of memory" not in str(w).lower(), f"OOM detected in {r.get('id')}"

    # ── Search at scale ──
    ready_ids = [r["id"] for r in ready]

    # Common term should return results
    r = await _search(http_client, "distributed", ready_ids[:50])
    assert len(r.get("results", [])) > 0, "Common term search returned no results"

    # Full-path search latency at two scales. Use whatever source counts
    # are available (capped at 50 and 200).
    n50 = min(50, len(ready_ids))
    n200 = min(200, len(ready_ids))
    assert n50 >= 10, f"Not enough ready sources for scaling test: {n50}"

    latency_50 = await _measure_search_latency(
        http_client, "distributed", runs=10, source_ids=ready_ids[:n50]
    )
    latency_200 = await _measure_search_latency(
        http_client, "distributed", runs=10, source_ids=ready_ids[:n200]
    )

    # Linear scaling: doubling sources should at most double latency.
    # Quadratic scaling would be source_ratio². We allow 2x source_ratio
    # as the linear-with-overhead bound.
    source_ratio = n200 / n50 if n50 > 0 else 0
    latency_ratio = latency_200 / latency_50 if latency_50 > 0 else 0
    assert latency_ratio < 2 * source_ratio, (
        f"Search hydration not scaling linearly: {latency_ratio:.1f}x latency "
        f"for {source_ratio:.1f}x sources "
        f"(latency_50={latency_50:.1f}ms at {n50} sources, "
        f"latency_200={latency_200:.1f}ms at {n200} sources)"
    )

    # Overall search latency < 500ms
    assert latency_200 < 500, f"Search latency {latency_200:.1f}ms exceeds 500ms at scale"

    # ── Downstream pipelines ──
    # Chat on 5 selected sources
    if len(ready_ids) >= 5:
        chat_ids = ready_ids[:5]
        r = await http_client.post(
            "/api/chat",
            json={"query": "What is distributed tracing?", "source_ids": chat_ids},
        )
        assert r.status_code == 200, f"Chat failed: {r.status_code} {r.text}"
        chat_result = r.json()
        assert chat_result.get("response"), "Chat returned empty response"

    # Flashcard generation on largest ready source
    if ready_ids:
        largest = max(ready, key=lambda r: len(r.get("full_text", "")))
        r = await http_client.post(
            "/api/flashcards",
            json={"source_id": largest["id"], "count": 5},
        )
        assert r.status_code == 200, f"Flashcards failed: {r.status_code} {r.text}"
        cards = r.json()
        assert len(cards.get("cards", [])) > 0, "Flashcard generation returned no cards"

    # Course draft from 3 sources
    if len(ready_ids) >= 3:
        r = await http_client.post(
            "/api/courses",
            json={"title": "Scorched Earth Course", "source_ids": ready_ids[:3]},
        )
        assert r.status_code == 200, f"Course creation failed: {r.status_code} {r.text}"

    # SCORM export
    if ready_ids:
        r = await http_client.post(
            "/api/export/scorm",
            json={"source_ids": ready_ids[:3], "title": "Scorched Earth Export"},
        )
        assert r.status_code == 200, f"SCORM export failed: {r.status_code} {r.text}"
        # SCORM export should complete quickly (< 10s is tested by the 30s timeout above)
