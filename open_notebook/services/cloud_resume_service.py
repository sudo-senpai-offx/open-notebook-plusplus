"""
Cloud resume service — auto-resume paused_cloud_unavailable jobs when cloud returns.

Global background scanner: scans pending_jobs table every 15 seconds, probes
provider health, and retries paused jobs via send_via_regulated_pipeline.

Q8 design defaults (can be overridden by the user):

  - Poll interval: 30s start, exponential backoff (×2), capped at 5min
  - Max retries: 24 attempts (~2h recovery window)
  - Probe target: any cloud provider reachable (chain-level pause needs any
    cloud back, not a specific provider)
  - Loop structure: single global scanner task (simpler cleanup than per-job
    timers, no dangling-timer bugs on cancel/complete)
  - Escalation: dead_letter_cloud_unavailable state + log notification
  - Probe semantics: any provider that was healthy before pause — chain-level
    pause means ALL cloud was down, so ANY cloud back is sufficient to resume
  - Idempotency: atomic compare-and-swap on status (paused → resuming) via
    SurrealDB conditional UPDATE; manual retry and auto-resume can't double-run
  - Timer cancellation: manual retry completes the job (status → completed),
    so the scanner skips it on the next cycle — no dangling timer
"""

from __future__ import annotations

import asyncio
import datetime
from typing import Any, Dict, Optional

import httpx
from loguru import logger

from open_notebook.ai.models import ProcessingFlags
from open_notebook.ai.provider_registry import get_provider_registry
from open_notebook.ai.regulated_pipeline import send_via_regulated_pipeline
from open_notebook.services.runtime_settings import (
    get_pending_jobs,
    update_pending_job,
)

# ── Tuning (matches Q8 recommended defaults) ──────────────────────────────

INITIAL_INTERVAL_SECONDS = 30
MAX_INTERVAL_SECONDS = 300  # 5 minutes
MAX_RETRIES = 24  # ~2 hours recovery window
SCAN_INTERVAL_SECONDS = 15

# Well-known cloud provider model endpoints for lightweight health probes.
# Any 2xx/4xx response means the host is reachable (connectivity confirmed);
# only connection errors mean "cloud still down".
PROBE_URLS = [
    "https://api.groq.com/openai/v1/models",
    "https://openrouter.ai/api/v1/models",
    "https://integrate.api.nvidia.com/v1/models",
]


class CloudResumeService:
    """Singleton background task that auto-resumes paused cloud jobs."""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task[None]] = None
        self._running = False

    async def start(self) -> None:
        """Start the background scanner. Safe to call multiple times."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._scan_loop())
        logger.info("Cloud resume service started (global scanner)")

    async def stop(self) -> None:
        """Stop the background scanner. Safe to call multiple times."""
        if not self._running:
            return
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("Cloud resume service stopped")

    async def _scan_loop(self) -> None:
        """Main scan loop: every SCAN_INTERVAL_SECONDS, check due jobs."""
        await asyncio.sleep(30)  # let the API fully boot first
        while self._running:
            try:
                await self._scan_once()
            except Exception as exc:  # noqa: BLE001 - scan must never crash
                logger.debug(f"Cloud resume scan skipped: {exc}")
            await asyncio.sleep(SCAN_INTERVAL_SECONDS)

    async def _scan_once(self) -> None:
        """Single scan iteration: reap stuck jobs, check due jobs, probe cloud, retry."""
        now = datetime.datetime.now(datetime.timezone.utc)

        # ── Stuck-in-resuming reaper ──
        # Hard-kill during a retry leaves a job in resuming_cloud forever.
        # Reset jobs stuck in resuming_cloud for >5 minutes back to paused
        # so they can be retried on the next scan cycle.
        await self._reap_stuck_resuming(now)

        # ── Idle short-circuit: only probe cloud if there are due jobs ──
        jobs = await get_pending_jobs()
        due_jobs = {
            jid: j for jid, j in jobs.items()
            if j.get("status") == "paused_cloud_unavailable"
            and self._is_due(j, now)
        }
        if not due_jobs:
            return  # nothing due, skip probe entirely

        # ── Cloud health probe ──
        if not await _probe_cloud_health():
            logger.debug(
                "Cloud resume: no cloud provider reachable, skipping scan"
            )
            return

        # ── Retry each due job ──
        for job_id, job in due_jobs.items():
            retry_count = int(job.get("retry_count", 0))
            if retry_count >= MAX_RETRIES:
                # Escalate to dead-letter state
                await update_pending_job(
                    job_id=job_id,
                    status="dead_letter_cloud_unavailable",
                    error=(
                        f"exhausted {MAX_RETRIES} auto-resume attempts "
                        f"over ~{MAX_RETRIES * MAX_INTERVAL_SECONDS // 3600} hours"
                    ),
                )
                logger.warning(
                    f"Cloud resume: job {job_id} escalated to dead_letter "
                    f"after {retry_count} attempts"
                )
                continue

            # Atomic idempotency: claim paused → resuming, then re-read to
            # verify the claim actually succeeded (another path may have
            # taken the job between our query and the claim).
            await _claim_for_resume(job_id)
            refreshed = await self._get_job_by_id(job_id)
            if not refreshed or refreshed.get("status") != "resuming_cloud":
                continue  # another path already took it

            # Retry via regulated pipeline (cloud_first_immediate)
            source_id = refreshed.get("source_id", "")
            count = int(refreshed.get("count", 1))
            logger.info(
                f"Cloud resume: retrying job {job_id} "
                f"(attempt {retry_count + 1}/{MAX_RETRIES})"
            )

            try:
                logger.debug(
                    f"Cloud resume: job {job_id} loading source text, source_id={source_id!r}"
                )
                source = await _load_source_text(source_id)
                logger.debug(
                    f"Cloud resume: job {job_id} source loaded: {bool(source)}, len={len(source) if source else 0}"
                )
                if not source:
                    await update_pending_job(
                        job_id=job_id,
                        status="dead_letter_cloud_unavailable",
                        error="source has no extractable text",
                    )
                    logger.debug(
                        f"Cloud resume: job {job_id} dead-lettered (no source text)"
                    )
                    continue

                try:
                    result = await send_via_regulated_pipeline(
                        message=source,
                        processing_mode="cloud_first_immediate",
                        task="flashcard",
                        source_text=source,
                        expected_count=count,
                    )
                except Exception as exc:
                    logger.debug(
                        f"Cloud resume: job {job_id} send_via_regulated_pipeline raised: {exc}"
                    )
                    result = None

                if result and result.ok:
                    try:
                        await update_pending_job(
                            job_id=job_id,
                            status="completed",
                            generated=getattr(result, "count", 0),
                            provider_used=getattr(result, "provider_used", None),
                            error=None,
                        )
                        logger.info(
                            f"Cloud resume: job {job_id} completed via "
                            f"{getattr(result, 'provider_used', 'unknown')}"
                        )
                    except Exception as exc2:  # noqa: BLE001
                        logger.debug(
                            f"Cloud resume: job {job_id} completed but update failed: {exc2}"
                        )
                else:
                    # Backoff: increment retry, double interval (cap at MAX)
                    next_interval = min(
                        int(refreshed.get("retry_interval_seconds", INITIAL_INTERVAL_SECONDS))
                        * 2,
                        MAX_INTERVAL_SECONDS,
                    )
                    try:
                        await update_pending_job(
                            job_id=job_id,
                            retry_count=retry_count + 1,
                            retry_interval_seconds=next_interval,
                            next_retry_at=_next_retry_at(now, next_interval).isoformat(),
                        )
                        logger.debug(
                            f"Cloud resume: job {job_id} still failing, "
                            f"next retry in {next_interval}s "
                            f"(attempt {retry_count + 1}/{MAX_RETRIES})"
                        )
                    except Exception as exc2:  # noqa: BLE001
                        logger.debug(
                            f"Cloud resume: job {job_id} backoff update failed: {exc2}"
                        )
            except Exception as exc:  # noqa: BLE001 - single job failure must not stop scan
                logger.debug(f"Cloud resume: job {job_id} retry error: {exc}")

    def _is_due(self, job: Dict[str, Any], now: datetime.datetime) -> bool:
        """Check if a paused job's next_retry_at has passed."""
        next_retry_at = job.get("next_retry_at")
        if next_retry_at is None:
            return True  # no timestamp → due immediately
        try:
            retry_time = datetime.datetime.fromisoformat(next_retry_at)
            return now >= retry_time
        except (ValueError, TypeError):
            return True  # malformed timestamp → retry immediately

    async def _reap_stuck_resuming(self, now: datetime.datetime) -> None:
        """Reset jobs stuck in resuming_cloud for >5 minutes back to paused.

        A hard kill during a retry leaves the job in resuming_cloud forever.
        This reaper recovers them so they can be retried on the next cycle.

        Queries ALL pending_job rows (not just paused_cloud_unavailable) via
        repo_query directly, because get_pending_jobs() filters to only
        paused_cloud_unavailable and would never see resuming_cloud jobs.
        """
        from open_notebook.database.repository import repo_query

        rows = await repo_query(
            "SELECT * FROM type::table($tbl)",
            {"tbl": "pending_job"},
        )
        flat_rows: list[Dict[str, Any]] = []
        if rows and isinstance(rows, list):
            for row_group in rows:
                if isinstance(row_group, list):
                    flat_rows.extend(row_group)
                elif isinstance(row_group, dict):
                    flat_rows.append(row_group)
        for row in flat_rows:
            if not isinstance(row, dict):
                continue
            if row.get("status") != "resuming_cloud":
                continue
            job_id = str(row.get("job_id", ""))
            resuming_since = row.get("resuming_since")
            if resuming_since is None:
                # No timestamp → can't determine age, reset to be safe
                await update_pending_job(
                    job_id=job_id,
                    status="paused_cloud_unavailable",
                    retry_count=int(row.get("retry_count", 0)) + 1,
                    next_retry_at=_next_retry_at(
                        now, INITIAL_INTERVAL_SECONDS
                    ).isoformat(),
                )
                logger.warning(
                    f"Cloud resume: job {job_id} stuck in resuming (no "
                    f"timestamp), reset to paused"
                )
                continue
            try:
                stuck_since = datetime.datetime.fromisoformat(resuming_since)
                if now - stuck_since > datetime.timedelta(minutes=5):
                    await update_pending_job(
                        job_id=job_id,
                        status="paused_cloud_unavailable",
                        retry_count=int(row.get("retry_count", 0)) + 1,
                        next_retry_at=_next_retry_at(
                            now, INITIAL_INTERVAL_SECONDS
                        ).isoformat(),
                    )
                    logger.warning(
                        f"Cloud resume: job {job_id} stuck in resuming for "
                        f">{datetime.timedelta(minutes=5)}, reset to paused"
                    )
            except (ValueError, TypeError):
                pass  # malformed timestamp → leave alone

    async def _get_job_by_id(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Read a single pending_job row by job_id.

        job_id may be a bare id (e.g. "job_20261218071851") or a RecordID
        string (e.g. "pending_job:job_20261218071851"). We match on the
        ``job_id`` field (plain string) rather than SurrealDB's ``id`` field
        (RecordID), because ``id = $string_param`` doesn't match RecordIDs.
        """
        from open_notebook.database.repository import repo_query

        bare_id = job_id.split(":")[-1] if ":" in job_id else job_id
        rows = await repo_query(
            "SELECT * FROM type::table($tbl) WHERE job_id = $job_id",
            {"tbl": "pending_job", "job_id": bare_id},
        )
        logger.debug(f"Cloud resume: _get_job_by_id({job_id}) rows={rows!r}")
        if rows and isinstance(rows, list):
            for row_group in rows:
                if isinstance(row_group, list):
                    for row in row_group:
                        if isinstance(row, dict):
                            logger.debug(
                                f"Cloud resume: row job_id={row.get('job_id')!r} vs bare_id={bare_id!r}: match={row.get('job_id') == bare_id}"
                            )
                            if row.get("job_id") == bare_id:
                                return row
                elif isinstance(row_group, dict):
                    if row_group.get("job_id") == bare_id:
                        return row_group
        logger.debug(f"Cloud resume: _get_job_by_id({job_id}) returned None")
        return None


async def _claim_for_resume(job_id: str) -> None:
    """Atomically claim a paused job for resuming.

    Uses SurrealDB conditional UPDATE: only transitions paused → resuming
    if the status is still paused. Sets resuming_since timestamp so the
    stuck-in-resuming reaper can detect and recover orphaned jobs.

    Matches on ``job_id`` (plain string field) rather than SurrealDB's ``id``
    (RecordID), because ``id = $string_param`` doesn't match RecordIDs.
    """
    from open_notebook.database.repository import repo_query

    bare_id = job_id.split(":")[-1] if ":" in job_id else job_id

    await repo_query(
        """
        UPDATE type::table($tbl)
        SET status = $new_status, resuming_since = $resuming_since
        WHERE job_id = $job_id AND status = $old_status
        """,
        {
            "tbl": "pending_job",
            "job_id": bare_id,
            "old_status": "paused_cloud_unavailable",
            "new_status": "resuming_cloud",
            "resuming_since": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        },
    )


def _next_retry_at(
    now: datetime.datetime, interval: int
) -> datetime.datetime:
    return now + datetime.timedelta(seconds=interval)


async def _probe_cloud_health() -> bool:
    """Lightweight health probe: try to reach any cloud provider.

    Returns True if ANY provider responds (even with 4xx/5xx — connectivity
    is what matters, not the response body). Returns False only on connection
    errors (DNS failure, connection refused, timeout).

    Note on 401/403: if ALL providers return auth errors, the probe still
    returns True (hosts are reachable), the scanner retries the job, all
    chain providers fail with 401/403, and retry_count increments. Persistent
    401 across all providers is a config error the user must fix; dead_letter
    correctly flags it after MAX_RETRIES.
    """
    async with httpx.AsyncClient() as client:
        for url in PROBE_URLS:
            try:
                resp = await client.get(url, timeout=5.0)
                # Any HTTP response means the host is reachable
                if resp.status_code < 600:
                    return True
            except Exception:
                continue
    return False


async def _load_source_text(source_id: str) -> Optional[str]:
    """Load source full_text for retrying the flashcard generation job.

    ``source_id`` may be a bare record id (e.g. "6fbf1ezlyo4utfhhndf5") or a
    RecordID string (e.g. "source:6fbf1ezlyo4utfhhndf5"). ``Source.get()``
    requires the table prefix, so we add it if missing.
    """
    try:
        from open_notebook.domain.notebook import Source

        lookup_id = source_id if ":" in source_id else f"source:{source_id}"
        source = await Source.get(lookup_id)
        if source and source.full_text:
            return source.full_text
    except Exception:  # noqa: BLE001 - source load failure is non-fatal
        logger.debug(f"Cloud resume: could not load source {source_id}")
    return None


# Module-level singleton
cloud_resume_service = CloudResumeService()
