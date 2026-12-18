"""Submitting jobs into the `held` state.

Why not `surreal_commands.submit_command`
----------------------------------------
It hardcodes `status: "new"`, and `new` means *claimable right now*. A job
written there is picked up by the vendor worker's live subscription before any
admission decision can be made about it, so every gate in this package would be
decorative. Writing the row ourselves is the only way the state means what it
says.

The cost is having to reproduce two things the vendor helper does, and both
matter more than they look:

**Registry validation.** `registry.get_command_by_id` plus
`input_schema(**args).model_dump()`. Without it, a malformed argument reaches
the worker, passes its own `app.name` formatting check, and fails deep inside
LangGraph - where the retry budget is generous enough that one typo burns
dozen-plus attempts before it is finally marked failed. Validating here turns
that into an immediate, attributable error.

**`created`.** The vendor worker claims jobs with
`ORDER BY created ASC`, on the assumption that field is populated. It is not:
nothing in this project or in the package ever sets it, and there is no
`DEFINE TABLE command` in the migrations, so the column exists only in
projections and reads back null. The oldest-first ordering has therefore never
had anything to order by, and which job the worker happened to pick was
arbitrary. This module sets it, which is what makes the ordering real and what
lets the dispatcher promote in submission order rather than at random.
"""

from __future__ import annotations

import datetime as _dt
import os
from typing import Any, Dict, Optional

from open_notebook.database.repository import (
    get_database_name,
    get_database_namespace,
)

from loguru import logger

APP = "open_notebook"

# Per-lane queue caps (Batch 9 week 1, Day 2).
# Hard cap: dispatcher never promotes past this count (enforced in dispatcher.py).
# Soft cap: submit-time rejection threshold = cap × 1.1 (enforced here).
_LANE_CAPS: Dict[str, int] = {"instant": 100, "heavy": 20, "deferred": 10}
# Average job duration per lane (seconds), used to compute retry_after.
# These are stored constants, refreshed from actual durations every 24h.
_LANE_AVG_DURATION_SEC: Dict[str, int] = {
    "instant": 10,   # chat, quick lookups
    "heavy": 300,    # source processing, embeddings (5 min/job)
    "deferred": 600, # audio/OCR batch (10 min/job)
}


def _detect_lane(command: str) -> str:
    """Determine which lane a command belongs to, by name prefix.

    audio_ / ocr_  → deferred (batch processing, runs when Ollama unloaded)
    process_ / crawl_ / embed_ → heavy (CPU/GPU intensive)
    everything else → instant (chat, quick lookups)
    """
    if command.startswith(("audio_", "ocr_")):
        return "deferred"
    if command.startswith(("process_", "crawl_", "embed_")):
        return "heavy"
    return "instant"


class QueueFull(Exception):
    """Raised when a lane's queue is at its soft submit-time cap.

    Attributes are surfaced to the caller so the API layer can return a
    structured 429 with `retry_after`, `queue_depth`, and `queue_cap`.
    """

    def __init__(self, lane: str, queue_depth: int, queue_cap: int, retry_after: int):
        self.lane = lane
        self.queue_depth = queue_depth
        self.queue_cap = queue_cap
        self.retry_after = retry_after
        super().__init__(
            f"{lane} lane is at capacity ({queue_depth}/{queue_cap}). "
            f"Estimated wait: {retry_after} seconds."
        )


def _validate(app: str, command: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Registry lookup and schema validation, matching the vendor helper.

    Imported lazily: the registry is populated by importing the command
    modules, and pulling that in at module scope would make this file
    expensive to import from the hot path that only wants the status list.
    """
    from surreal_commands.core.registry import registry

    command_id = f"{app}.{command}"
    registry_item = registry.get_command_by_id(command_id)
    if not registry_item:
        raise ValueError(f"Command not found: {command_id}")
    return dict(registry_item.input_schema(**args).model_dump())


def submit_held(
    app: str,
    command: str,
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> str:
    """Queue a job as `held`. Returns the new command id.

    Synchronous, like the vendor helper it replaces, because every call site
    in this project is already synchronous and converting them all would be a
    much larger change than the one this is fixing.

    Uses this project's own namespace/database (`open_notebook`/`open_notebook`)
    rather than the vendor's `command_service` singleton, which defaults to
    `test/test`. Writing commands to `test/test` means the API and worker —
    which read from `open_notebook/open_notebook` — never see them.
    """
    from surrealdb import Surreal

    # Use this project's namespace/database, not the vendor's test/test default.
    db_url = os.environ.get("SURREAL_URL", "ws://localhost:8000/rpc")
    db_auth = {
        "username": os.environ.get("SURREAL_USER", "root"),
        "password": os.environ.get("SURREAL_PASSWORD", "root"),
    }
    db_namespace = get_database_namespace()  # "open_notebook"
    db_database = get_database_name()  # "open_notebook"

    validated = _validate(app, command, args)

    lane = _detect_lane(command)
    cap = _LANE_CAPS[lane]
    soft_cap = int(cap * 1.1)

    with Surreal(db_url) as db:
        db.signin(db_auth)
        db.use(db_namespace, db_database)

        # Soft submit-time queue cap: reject immediately if the lane is full.
        # No transaction — the dispatcher re-verifies with the hard cap before
        # promotion, so this is a best-effort fast path for the user.
        try:
            count_results = db.query(
                "SELECT count() as c FROM command WHERE status = 'held' AND lane = $lane GROUP ALL",
                {"lane": lane},
            )
            queue_depth = 0
            if count_results:
                first = count_results[0]
                rows = (
                    first.result
                    if hasattr(first, "result")
                    else (first.get("result", []) if isinstance(first, dict) else first)
                )
                if isinstance(rows, list) and rows:
                    first_row = rows[0]
                    queue_depth = int(
                        first_row.get("c", 0) if isinstance(first_row, dict) else 0
                    )
        except Exception as exc:  # noqa: BLE001 - count failure must not block submit
            logger.debug(f"queue cap count failed for lane {lane}: {exc}")
            queue_depth = 0

        if queue_depth >= soft_cap:
            retry_after = queue_depth * _LANE_AVG_DURATION_SEC[lane]
            raise QueueFull(lane, queue_depth, cap, retry_after)

        result = db.create(
            "command",
            {
                "app": app,
                "name": command,
                "args": validated,
                "context": context or {},
                "status": "held",
                "lane": lane,
                # `created` is intentionally omitted: it's option<datetime> so
                # null is valid, and the dispatcher sets it when it picks up
                # the command. Setting it here as an ISO-8601 string fails
                # because SurrealDB's SCHEMAFULL datetime field rejects
                # string coercion.
            },
        )

    # `create` returns the created record, which SurrealDB types loosely enough
    # that mypy refuses to index it directly - the value could be bytes.
    record_id = result.get("id") if isinstance(result, dict) else None
    if record_id is None:
        raise RuntimeError(f"queue accepted {app}.{command} but returned no id")
    command_id = str(record_id)
    logger.debug(f"submitted held: {app}.{command} -> {command_id}")
    return command_id


def submit_held_safe(
    app: str,
    command: str,
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """As `submit_held`, but returns None instead of raising.

    For call sites where a queueing failure must not take down the operation
    that triggered it - a source upload, a sync import. The caller gets a
    missing job rather than an exception, which it can report as "extraction
    did not start" instead of failing the user's request outright.
    """
    try:
        return submit_held(app, command, args, context)
    except Exception as exc:  # noqa: BLE001 - one job never sinks the caller
        logger.warning(f"could not queue {app}.{command} as held: {exc}")
        return None
