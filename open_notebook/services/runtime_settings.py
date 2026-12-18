"""
Unified runtime settings resolver for ON++ (Commit 18).

Central, cached accessor for all user-configurable runtime overrides across
the 11 settings categories:

  1. Providers & Routing        (fallback chain, RPM caps, provider URLs/creds)
  2. Context & Preprocessing    (turn char caps, ACK chunk size, history turns,
                                 default artifact tier)
  3. Learning & Generation      (FSRS retention/cards-per-day/leech threshold,
                                 storytelling diversion budget, style scorer LLM
                                 weight, podcast TTS priority)
  4. Ingestion, Sync & System   (source staleness threshold, inbox auto-sync)

Backed by the ``open_notebook:runtime_settings`` SurrealDB record, with an
in-memory TTL cache invalidated immediately on PUT /settings. Falls back
cleanly to hardcoded defaults when SurrealDB is unreachable or uninitialized,
so every subsystem that reads from here degrades gracefully.

Subsystems read live overrides via the sync accessor
``get_runtime_settings_sync()`` (safe for Pydantic ``default_factory`` and
non-async call sites) or the async ``get_runtime_settings()``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from loguru import logger

from open_notebook.database.repository import (
    ensure_record_id,
    repo_query,
    repo_upsert,
    repo_update,
    _is_iso_datetime,
)

# ═══════════════════════════════════════════════════════════════════════════════
# Hardcoded defaults (the "current behavior" fallback)
# ═══════════════════════════════════════════════════════════════════════════════

DEFAULT_FALLBACK_CHAIN: List[str] = [
    # Tier 1: Accountless/apiless (zero-config) — tried first for zero-config users
    "ai-horde",
    "pollinations",
    # Tier 2: Account-dependent but apiless (session cookies)
    "google-ai-mode",
    "deepseek-web",
    "duck-ai",
    # Tier 3: API-dependent (requires API key)
    "nvidia",
    "groq",
    "openrouter",
    "gemini",
    "cloudflare-workers",
    # Tier 4: Local lightweight fallback
    "ollama",
]

DEFAULT_PODCAST_TTS_PRIORITY: List[str] = ["piper", "edge-tts", "browser"]

DEEPSEEK_MAX_SINGLE_TURN_CHARS = 38_000
ACK_CHUNK_CHARS = 35_000
ROLLING_HISTORY_TURNS = 4
DEFAULT_ARTIFACT_TIER = "dense_facts"

FSRS_DESIRED_RETENTION = 0.90
FSRS_NEW_CARDS_PER_DAY = 20
FSRS_LEECH_THRESHOLD = 4
STORYTELLING_DIVERSION_BUDGET_MAX = 3
STYLE_SCORER_LLM_WEIGHT = 0.60

SOURCE_STALENESS_THRESHOLD_HOURS = 24
INBOX_AUTO_SYNC_ENABLED = True

# ── Processing mode defaults ──
DEFAULT_PROCESSING_MODE: str = "local_first_escalate"
DEFAULT_CLOUD_RETRY_INTERVAL_SECONDS: int = 30
DEFAULT_CLOUD_RETRY_MAX_MINUTES: int = 5
DEFAULT_VAULT_RETENTION_DAYS: int = 30

PROCESSING_MODES = {
    "cloud_first_immediate",
    "cloud_first_wait",
    "local_only",
    "pause_on_cloud_fail",
    "local_first_escalate",
}

RUNTIME_SETTINGS_RECORD_ID = "open_notebook:runtime_settings"
PROVIDER_CURRENT_STATE_RECORD_ID = "open_notebook:provider_current_state"

# Mask sentinel for secrets on GET /settings (matches frontend expectation).
SECRET_MASK = "••••••••"

# Secret field names that are masked on GET and preserved-on-mask on PUT.
SECRET_FIELDS = {
    "deepseek_authorization_token",
    "deepseek_ds_session_id",
    "gemini_api_key",
}


def is_secret_field(name: str) -> bool:
    """True if a settings field is a secret that must be masked / preserved."""
    if name in SECRET_FIELDS:
        return True
    low = name.lower()
    return low.endswith("_token") or low.endswith("_key") or low.endswith("_secret")


def _is_secret_field(name: str) -> bool:
    """Backward-compatible alias for :func:`is_secret_field`."""
    return is_secret_field(name)


# ═══════════════════════════════════════════════════════════════════════════════
# Runtime settings dataclass
# ═══════════════════════════════════════════════════════════════════════════════


@dataclass
class RuntimeSettings:
    """All user-configurable runtime overrides across the 11 categories.

    Every field carries the current hardcoded default, so a freshly
    constructed instance reproduces the pre-Commit-18 behavior exactly.
    """

    # ── 1. Providers & Routing ──
    fallback_chain: List[str] = field(default_factory=lambda: list(DEFAULT_FALLBACK_CHAIN))
    provider_rpm_limits: Dict[str, int] = field(default_factory=dict)
    lightpanda_cdp_url: Optional[str] = None
    google_ai_mode_url: Optional[str] = None
    duck_ai_url: Optional[str] = None
    ollama_base_url: Optional[str] = None
    deepseek_ds_session_id: Optional[str] = None
    deepseek_authorization_token: Optional[str] = None
    gemini_api_key: Optional[str] = None

    # ── 2. Context & Preprocessing ──
    deepseek_max_single_turn_chars: int = DEEPSEEK_MAX_SINGLE_TURN_CHARS
    ack_chunk_chars: int = ACK_CHUNK_CHARS
    rolling_history_turns: int = ROLLING_HISTORY_TURNS
    default_artifact_tier: str = DEFAULT_ARTIFACT_TIER

    # ── 3. Learning & Generation Pipelines ──
    fsrs_desired_retention: float = FSRS_DESIRED_RETENTION
    fsrs_new_cards_per_day: int = FSRS_NEW_CARDS_PER_DAY
    fsrs_leech_threshold: int = FSRS_LEECH_THRESHOLD
    storytelling_diversion_budget_max: int = STORYTELLING_DIVERSION_BUDGET_MAX
    style_scorer_llm_weight: float = STYLE_SCORER_LLM_WEIGHT
    podcast_tts_priority: List[str] = field(
        default_factory=lambda: list(DEFAULT_PODCAST_TTS_PRIORITY)
    )

    # ── 4. Ingestion, Sync & System ──
    source_staleness_threshold_hours: int = SOURCE_STALENESS_THRESHOLD_HOURS
    inbox_auto_sync_enabled: bool = INBOX_AUTO_SYNC_ENABLED

    # ── 5. Processing Mode (cloud-local switch) ──
    processing_mode: str = DEFAULT_PROCESSING_MODE
    tier_1_order: List[str] = field(default_factory=lambda: list(DEFAULT_FALLBACK_CHAIN))
    tier_2_enabled: bool = True
    tier_3_enabled: bool = True
    prefer_api_key_providers: bool = False
    cloud_retry_interval_seconds: int = DEFAULT_CLOUD_RETRY_INTERVAL_SECONDS
    cloud_retry_max_minutes: int = DEFAULT_CLOUD_RETRY_MAX_MINUTES
    vault_retention_days: int = DEFAULT_VAULT_RETENTION_DAYS

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a plain dict for SurrealDB persistence."""
        return {
            "fallback_chain": self.fallback_chain,
            "provider_rpm_limits": self.provider_rpm_limits,
            "lightpanda_cdp_url": self.lightpanda_cdp_url,
            "google_ai_mode_url": self.google_ai_mode_url,
            "duck_ai_url": self.duck_ai_url,
            "ollama_base_url": self.ollama_base_url,
            "deepseek_ds_session_id": self.deepseek_ds_session_id,
            "deepseek_authorization_token": self.deepseek_authorization_token,
            "gemini_api_key": self.gemini_api_key,
            "deepseek_max_single_turn_chars": self.deepseek_max_single_turn_chars,
            "ack_chunk_chars": self.ack_chunk_chars,
            "rolling_history_turns": self.rolling_history_turns,
            "default_artifact_tier": self.default_artifact_tier,
            "fsrs_desired_retention": self.fsrs_desired_retention,
            "fsrs_new_cards_per_day": self.fsrs_new_cards_per_day,
            "fsrs_leech_threshold": self.fsrs_leech_threshold,
            "storytelling_diversion_budget_max": self.storytelling_diversion_budget_max,
            "style_scorer_llm_weight": self.style_scorer_llm_weight,
            "podcast_tts_priority": self.podcast_tts_priority,
            "source_staleness_threshold_hours": self.source_staleness_threshold_hours,
            "inbox_auto_sync_enabled": self.inbox_auto_sync_enabled,
            # ── Processing mode ──
            "processing_mode": self.processing_mode,
            "tier_1_order": self.tier_1_order,
            "tier_2_enabled": self.tier_2_enabled,
            "tier_3_enabled": self.tier_3_enabled,
            "prefer_api_key_providers": self.prefer_api_key_providers,
            "cloud_retry_interval_seconds": self.cloud_retry_interval_seconds,
            "cloud_retry_max_minutes": self.cloud_retry_max_minutes,
            "vault_retention_days": self.vault_retention_days,
        }

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "RuntimeSettings":
        """Build from a SurrealDB row, falling back to defaults for missing fields."""
        if not data:
            return cls()

        def get(key: str, default: Any) -> Any:
            val = data.get(key)
            return val if val is not None else default

        return cls(
            fallback_chain=get("fallback_chain", list(DEFAULT_FALLBACK_CHAIN)),
            provider_rpm_limits=get("provider_rpm_limits", {}) or {},
            lightpanda_cdp_url=get("lightpanda_cdp_url", None),
            google_ai_mode_url=get("google_ai_mode_url", None),
            duck_ai_url=get("duck_ai_url", None),
            ollama_base_url=get("ollama_base_url", None),
            deepseek_ds_session_id=get("deepseek_ds_session_id", None),
            deepseek_authorization_token=get("deepseek_authorization_token", None),
            gemini_api_key=get("gemini_api_key", None),
            deepseek_max_single_turn_chars=get(
                "deepseek_max_single_turn_chars", DEEPSEEK_MAX_SINGLE_TURN_CHARS
            ),
            ack_chunk_chars=get("ack_chunk_chars", ACK_CHUNK_CHARS),
            rolling_history_turns=get("rolling_history_turns", ROLLING_HISTORY_TURNS),
            default_artifact_tier=get("default_artifact_tier", DEFAULT_ARTIFACT_TIER),
            fsrs_desired_retention=get("fsrs_desired_retention", FSRS_DESIRED_RETENTION),
            fsrs_new_cards_per_day=get("fsrs_new_cards_per_day", FSRS_NEW_CARDS_PER_DAY),
            fsrs_leech_threshold=get("fsrs_leech_threshold", FSRS_LEECH_THRESHOLD),
            storytelling_diversion_budget_max=get(
                "storytelling_diversion_budget_max", STORYTELLING_DIVERSION_BUDGET_MAX
            ),
            style_scorer_llm_weight=get("style_scorer_llm_weight", STYLE_SCORER_LLM_WEIGHT),
            podcast_tts_priority=get(
                "podcast_tts_priority", list(DEFAULT_PODCAST_TTS_PRIORITY)
            ),
            source_staleness_threshold_hours=get(
                "source_staleness_threshold_hours", SOURCE_STALENESS_THRESHOLD_HOURS
            ),
            inbox_auto_sync_enabled=get(
                "inbox_auto_sync_enabled", INBOX_AUTO_SYNC_ENABLED
            ),
            # ── Processing mode ──
            processing_mode=get("processing_mode", DEFAULT_PROCESSING_MODE),
            tier_1_order=get("tier_1_order", list(DEFAULT_FALLBACK_CHAIN)),
            tier_2_enabled=get("tier_2_enabled", True),
            tier_3_enabled=get("tier_3_enabled", True),
            prefer_api_key_providers=get("prefer_api_key_providers", False),
            cloud_retry_interval_seconds=get(
                "cloud_retry_interval_seconds", DEFAULT_CLOUD_RETRY_INTERVAL_SECONDS
            ),
            cloud_retry_max_minutes=get(
                "cloud_retry_max_minutes", DEFAULT_CLOUD_RETRY_MAX_MINUTES
            ),
            vault_retention_days=get("vault_retention_days", DEFAULT_VAULT_RETENTION_DAYS),
        )


# ═══════════════════════════════════════════════════════════════════════════════
# In-memory TTL cache
# ═══════════════════════════════════════════════════════════════════════════════

_cache: Optional[RuntimeSettings] = None
_cache_ts: float = 0.0
CACHE_TTL_SECONDS = 30.0


def invalidate_runtime_settings_cache() -> None:
    """Invalidate the in-memory cache (called immediately on PUT /settings)."""
    global _cache, _cache_ts
    _cache = None
    _cache_ts = 0.0


async def _fetch_from_surrealdb() -> RuntimeSettings:
    """Fetch runtime settings from the ``open_notebook:runtime_settings`` record."""
    rows = await repo_query(
        "SELECT * FROM ONLY $record_id",
        {"record_id": ensure_record_id(RUNTIME_SETTINGS_RECORD_ID)},
    )
    if not rows:
        return RuntimeSettings()
    data = rows[0] if isinstance(rows, list) else rows
    if not isinstance(data, dict):
        return RuntimeSettings()
    return RuntimeSettings.from_dict(data)


async def _save_to_surrealdb(settings: RuntimeSettings) -> None:
    """Persist runtime settings to the ``open_notebook:runtime_settings`` record."""
    await repo_upsert(
        "open_notebook",
        RUNTIME_SETTINGS_RECORD_ID,
        settings.to_dict(),
    )


# ═══════════════════════════════════════════════════════════════════════════════
# Public accessors
# ═══════════════════════════════════════════════════════════════════════════════


async def get_runtime_settings() -> RuntimeSettings:
    """Get runtime settings, using the in-memory TTL cache.

    On a cache miss (or expired cache), fetches from SurrealDB. If SurrealDB
    is unreachable or the record is uninitialized, falls back to hardcoded
    defaults and caches that result for the TTL window.
    """
    now = time.monotonic()
    global _cache, _cache_ts
    if _cache is not None and now - _cache_ts < CACHE_TTL_SECONDS:
        return _cache

    try:
        settings = await _fetch_from_surrealdb()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "SurrealDB unreachable for runtime settings; using defaults: %s", exc
        )
        settings = RuntimeSettings()

    _cache = settings
    _cache_ts = now
    return settings


def get_runtime_settings_sync() -> RuntimeSettings:
    """Synchronous accessor for non-async call sites (e.g. Pydantic
    ``default_factory``). Reads from the in-memory cache only; never hits
    SurrealDB. Falls back to hardcoded defaults if the cache is empty."""
    if _cache is not None:
        return _cache
    return RuntimeSettings()


async def save_runtime_settings(settings: RuntimeSettings) -> None:
    """Persist runtime settings to SurrealDB and refresh the in-memory cache."""
    await _save_to_surrealdb(settings)
    global _cache, _cache_ts
    _cache = settings
    _cache_ts = time.monotonic()


# ════════════════════════════════════════════════════════════════════════════════
# Provider current-state singleton (for dashboard live indicator)
# ════════════════════════════════════════════════════════════════════════════════

_provider_state_cache: Optional[Dict[str, Any]] = None
_provider_state_cache_ts: float = 0.0
_PROVIDER_STATE_CACHE_TTL = 5.0  # 5 seconds — dashboard polls frequently


async def get_provider_current_state() -> Dict[str, Any]:
    """Get the provider current-state singleton from SurrealDB.

    Returns a dict with keys:
      mode, current_provider, current_tier, last_switch_at, switch_reason,
      fallback_count_24h, updated_at

    Falls back to defaults if SurrealDB is unreachable or uninitialized.
    """
    now = time.monotonic()
    global _provider_state_cache, _provider_state_cache_ts
    if (
        _provider_state_cache is not None
        and now - _provider_state_cache_ts < _PROVIDER_STATE_CACHE_TTL
    ):
        return _provider_state_cache

    try:
        rows = await repo_query(
            "SELECT * FROM ONLY $record_id",
            {"record_id": ensure_record_id(PROVIDER_CURRENT_STATE_RECORD_ID)},
        )
        if rows:
            data = rows[0] if isinstance(rows, list) else rows
            if isinstance(data, dict):
                _provider_state_cache = data
                _provider_state_cache_ts = now
                return data
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "SurrealDB unreachable for provider current state: %s", exc
        )

    # Fallback defaults
    fallback = {
        "mode": DEFAULT_PROCESSING_MODE,
        "current_provider": None,
        "current_tier": None,
        "last_switch_at": None,
        "switch_reason": None,
        "fallback_count_24h": 0,
        "updated_at": None,
    }
    _provider_state_cache = fallback
    _provider_state_cache_ts = now
    return fallback


async def update_provider_current_state(
    *,
    mode: Optional[str] = None,
    current_provider: Optional[str] = None,
    current_tier: Optional[str] = None,
    last_switch_at: Optional[str] = None,
    switch_reason: Optional[str] = None,
    fallback_count_24h: Optional[int] = None,
    updated_at: Optional[str] = None,
) -> None:
    """Upsert the provider current-state singleton row.

    Creates the row if it doesn't exist (id = "singleton"), otherwise merges
    the provided fields over the existing row.
    """
    import datetime

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    # Fetch existing row (if any)
    rows = await repo_query(
        "SELECT * FROM ONLY $record_id",
        {"record_id": ensure_record_id(PROVIDER_CURRENT_STATE_RECORD_ID)},
    )
    existing: Dict[str, Any] = {}
    if rows:
        data = rows[0] if isinstance(rows, list) else rows
        if isinstance(data, dict):
            existing = data

    merged: Dict[str, Any] = dict(existing)
    if mode is not None:
        merged["mode"] = mode
    if current_provider is not None:
        merged["current_provider"] = current_provider
    if current_tier is not None:
        merged["current_tier"] = current_tier
    if last_switch_at is not None:
        merged["last_switch_at"] = last_switch_at
    if switch_reason is not None:
        merged["switch_reason"] = switch_reason
    if fallback_count_24h is not None:
        merged["fallback_count_24h"] = fallback_count_24h
    merged["updated_at"] = updated_at or now_iso

    await repo_upsert(
        "open_notebook",
        PROVIDER_CURRENT_STATE_RECORD_ID,
        merged,
    )

    # Refresh cache
    _provider_state_cache = merged
    _provider_state_cache_ts = time.monotonic()


# ════════════════════════════════════════════════════════════════════════════════
# Pending jobs for pause_on_cloud_fail mode (Landmine 1: persistent state)
# ════════════════════════════════════════════════════════════════════════════════

_pending_jobs_cache: Optional[Dict[str, Dict[str, Any]]] = None
_pending_jobs_cache_ts: float = 0.0
_PENDING_JOBS_CACHE_TTL = 2.0


async def get_pending_jobs() -> Dict[str, Dict[str, Any]]:
    """Get all pending (paused) jobs from SurrealDB.

    Returns {job_id: {job data dict}}.
    """
    now = time.monotonic()
    global _pending_jobs_cache, _pending_jobs_cache_ts
    if (
        _pending_jobs_cache is not None
        and now - _pending_jobs_cache_ts < _PENDING_JOBS_CACHE_TTL
    ):
        return _pending_jobs_cache

    try:
        rows = await repo_query(
            "SELECT * FROM type::table($tbl) WHERE status = $status",
            {"tbl": "pending_job", "status": "paused_cloud_unavailable"},
        )
        jobs: Dict[str, Dict[str, Any]] = {}
        # SurrealDB returns [[{...}]] — rows is a list of lists of dicts
        flat_rows: List[Dict[str, Any]] = []
        if rows and isinstance(rows, list):
            for row_group in rows:
                if isinstance(row_group, list):
                    flat_rows.extend(row_group)
                elif isinstance(row_group, dict):
                    flat_rows.append(row_group)
        for row in flat_rows:
            if isinstance(row, dict):
                job_id = row.get("id", row.get("job_id", ""))
                jobs[str(job_id)] = row
        _pending_jobs_cache = jobs
        _pending_jobs_cache_ts = now
        return jobs
    except Exception as exc:  # noqa: BLE001
        logger.warning("SurrealDB unreachable for pending jobs: %s", exc)
        return {}


async def save_pending_job(
    job_id: str,
    status: str,
    source_id: str,
    count: int,
    mode: str,
    paused_at: Optional[str] = None,
    retry_after: Optional[str] = None,
    provider_locked_to: Optional[str] = None,
    retry_count: int = 0,
    retry_interval_seconds: int = 30,
    next_retry_at: Optional[str] = None,
) -> None:
    """Create or update a pending job row in SurrealDB."""
    import datetime

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    row: Dict[str, Any] = {
        "id": job_id,
        "job_id": job_id,
        "status": status,
        "source_id": source_id,
        "count": count,
        "mode": mode,
        "created_at": now_iso,
        "updated_at": now_iso,
        "retry_count": retry_count,
        "retry_interval_seconds": retry_interval_seconds,
    }
    if paused_at is not None:
        row["paused_at"] = paused_at
    if retry_after is not None:
        row["retry_after"] = retry_after
    if provider_locked_to is not None:
        row["provider_locked_to"] = provider_locked_to
    if next_retry_at is not None:
        row["next_retry_at"] = next_retry_at

    await repo_upsert("open_notebook", f"pending_job:{job_id}", row)

    # Invalidate cache
    global _pending_jobs_cache, _pending_jobs_cache_ts
    _pending_jobs_cache = None
    _pending_jobs_cache_ts = 0.0


async def update_pending_job(
    job_id: str,
    **updates,
) -> None:
    """Update fields on an existing pending job row."""
    import datetime

    from open_notebook.database.repository import repo_query

    # Build SET clauses for a raw UPDATE ... SET ... WHERE query.
    # Uses time::now() for timestamps (avoids ISO-string-as-var issues with
    # SurrealDB datetime fields) and NONE for nulls.
    set_parts: list[str] = []
    vars_dict: dict[str, Any] = {"job_id": job_id}
    var_idx = 0
    for key, value in updates.items():
        if key == "id":
            continue
        if value is None:
            set_parts.append(f"{key} = NONE")
        elif isinstance(value, bool):
            set_parts.append(f"{key} = {'true' if value else 'false'}")
        elif isinstance(value, (int, float)):
            set_parts.append(f"{key} = {value}")
        elif isinstance(value, str):
            var_name = f"v{var_idx}"
            set_parts.append(f"{key} = ${var_name}")
            vars_dict[var_name] = value
            var_idx += 1
        else:
            set_parts.append(f"{key} = time::now()")

    set_parts.append("updated_at = time::now()")
    set_clause = ", ".join(set_parts)
    query = f"UPDATE type::table($tbl) SET {set_clause} WHERE job_id = $job_id;"

    await repo_query(query, {"tbl": "pending_job", **vars_dict})

    # Invalidate cache
    global _pending_jobs_cache, _pending_jobs_cache_ts
    _pending_jobs_cache = None
    _pending_jobs_cache_ts = 0.0
