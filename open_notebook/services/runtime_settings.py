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

RUNTIME_SETTINGS_RECORD_ID = "open_notebook:runtime_settings"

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
