"""
Background sync scheduler — Batch D.

Runs periodic background refresh of connected social media accounts
every 6 hours (configurable), respecting platform rate limits with a
15% safety margin below published free-tier limits.

Uses APScheduler AsyncIOScheduler integrated with the FastAPI lifespan.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from loguru import logger

from open_notebook.api.routers.social import social_media_service
from open_notebook.database.repository import repo_query
from open_notebook.domain.social import SocialAccount
from open_notebook.retrieval.fts5_reconcile import reconcile_fts5_safe

# ── Configuration ──────────────────────────────────────────────────────────

# Background refresh interval in hours (default 6 per spec)
BACKGROUND_SYNC_INTERVAL_HOURS = 6

# Max items to fetch per account per background sync
BACKGROUND_SYNC_LIMIT = 50

# Rate-limit safety margin (15% below published free-tier limits)
RATE_LIMIT_SAFETY_MARGIN = 0.15

# ── Scheduler instance ─────────────────────────────────────────────────────

_scheduler: Optional[AsyncIOScheduler] = None
_scheduler_started = False
_scheduler_lock = asyncio.Lock()


async def get_scheduler() -> AsyncIOScheduler:
    """Get or create the background scheduler instance."""
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler()
    return _scheduler


# ── Sync job ───────────────────────────────────────────────────────────────


async def _sync_all_accounts() -> Dict[str, Any]:
    """
    Sync all connected social media accounts.

    Fetches recent content from each account, respecting rate limits.
    Returns a summary of results per platform.
    """
    logger.info("Starting background social sync")

    try:
        accounts = await SocialAccount.get_all()
    except Exception as e:
        logger.error(f"Failed to list social accounts for background sync: {e}")
        return {"status": "error", "error": str(e), "accounts_synced": 0}

    if not accounts:
        logger.info("No social accounts connected — skipping background sync")
        return {"status": "skipped", "reason": "no accounts", "accounts_synced": 0}

    results: List[Dict[str, Any]] = []
    total_fetched = 0

    for account in accounts:
        try:
            # Check rate limit state before syncing
            # (rate limit check is handled inside fetch_account_content)
            posts = await social_media_service.fetch_account_content(
                str(account.id), limit=BACKGROUND_SYNC_LIMIT
            )

            results.append(
                {
                    "account_id": str(account.id),
                    "platform": account.platform,
                    "fetched_count": len(posts),
                    "synced_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            total_fetched += len(posts)

            logger.info(
                f"Background synced {account.platform} account {account.id}: "
                f"{len(posts)} items"
            )

        except Exception as e:  # noqa: BLE001
            logger.error(
                f"Background sync failed for {account.platform} account {account.id}: {e}"
            )
            results.append(
                {
                    "account_id": str(account.id),
                    "platform": account.platform,
                    "error": str(e),
                    "synced_at": datetime.now(timezone.utc).isoformat(),
                }
            )

    logger.info(
        f"Background sync complete: {len(accounts)} accounts, {total_fetched} items"
    )

    return {
        "status": "completed",
        "accounts_synced": len(accounts),
        "total_fetched": total_fetched,
        "results": results,
        "synced_at": datetime.now(timezone.utc).isoformat(),
    }


async def _background_sync_job() -> None:
    """APScheduler job wrapper — catches all exceptions to keep scheduler alive."""
    try:
        await _sync_all_accounts()
    except Exception as e:  # noqa: BLE001
        # Never let a job exception kill the scheduler
        logger.error(f"Background sync job crashed: {e}")


async def _fts5_reconcile_job() -> None:
    """APScheduler job wrapper for FTS5 reconciliation — catches all exceptions."""
    try:
        await reconcile_fts5_safe()
    except Exception as e:  # noqa: BLE001
        # Never let a job exception kill the scheduler
        logger.error(f"FTS5 reconcile job crashed: {e}")


# ── Lifecycle ──────────────────────────────────────────────────────────────


async def start_scheduler() -> None:
    """Start the background sync scheduler. Called from FastAPI lifespan."""
    global _scheduler, _scheduler_started

    async with _scheduler_lock:
        if _scheduler_started:
            logger.debug("Background scheduler already running")
            return

        sched = await get_scheduler()

        # Add the periodic sync job (every N hours)
        sched.add_job(
            _background_sync_job,
            trigger="interval",
            hours=BACKGROUND_SYNC_INTERVAL_HOURS,
            id="background_social_sync",
            replace_existing=True,
            max_instances=1,  # Prevent overlapping runs
            misfire_grace_time=3600,  # Allow 1 hour grace for missed runs
        )

        # Add the nightly FTS5 reconciliation job (every 24 hours)
        sched.add_job(
            _fts5_reconcile_job,
            trigger="interval",
            hours=24,
            id="fts5_reconcile",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=3600,
        )

        sched.start()
        _scheduler_started = True
        logger.info(
            f"Background sync scheduler started: every {BACKGROUND_SYNC_INTERVAL_HOURS} hours"
        )


async def stop_scheduler() -> None:
    """Stop the background sync scheduler. Called from FastAPI lifespan shutdown."""
    global _scheduler, _scheduler_started

    async with _scheduler_lock:
        if not _scheduler_started or _scheduler is None:
            return

        _scheduler.shutdown(wait=False)
        _scheduler_started = False
        _scheduler = None
        logger.info("Background sync scheduler stopped")


async def trigger_manual_sync() -> Dict[str, Any]:
    """Trigger an immediate sync of all accounts (manual override)."""
    return await _sync_all_accounts()


def scheduler_status() -> Dict[str, Any]:
    """Return scheduler status for health/observability endpoints."""
    if _scheduler is None:
        return {"running": False, "jobs": []}

    jobs = []
    for job in _scheduler.get_jobs():
        jobs.append(
            {
                "id": job.id,
                "next_run": job.next_run_time.isoformat()
                if job.next_run_time
                else None,
                "trigger": str(job.trigger),
            }
        )

    return {
        "running": _scheduler_started,
        "interval_hours": BACKGROUND_SYNC_INTERVAL_HOURS,
        "jobs": jobs,
    }
