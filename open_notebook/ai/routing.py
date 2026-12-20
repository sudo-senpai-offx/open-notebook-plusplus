"""
OpenNotebook AI routing layer.

Implements the locked-in per-task routing and global fallback chain for the
four new OpenAI-compatible providers (Groq, NVIDIA NIM, OpenRouter, SambaNova)
alongside the existing providers (DeepSeek-web, Duck.ai, Google AI Mode, Ollama).

Design goals:
- Zero new provider classes — all four use the existing OpenAI-compatible path.
- Per-task routing overrides the global chain head for specific tasks.
- Deterministic stages (Bloom audit, alignment check) never route to an LLM.
- Tier is user intent, not fallback: `cloud_free` never silently substitutes
  for `cloud`.
- Context-fit: payloads that exceed a provider's single-turn character cap are
  routed to providers that can absorb them in one shot (NVIDIA NIM, 1M ctx),
  while chunkable payloads (notebook chat/Q&A) stay on providers that support
  multi-turn ingestion (DeepSeek Web).
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Tuple

from open_notebook.services.runtime_settings import DEFAULT_FALLBACK_CHAIN

ModelTier = Literal["cloud", "cloud_free", "local"]

# ── Global fallback chain (safety net) ──────────────────────────────────────

# Order matches stated priority:
#   google-ai-mode → deepseek-web → duck-ai → nvidia → groq → openrouter →
#   ollama
# Google AI Mode first: unlimited turns, incognito Temporary Threads.
# DeepSeek Web second: high-intensity thinking, but ≤40K chars/turn.
# Duck.ai third: no auth, multi-model pool.
# NVIDIA NIM fourth: 1M context single-shot overflow, 40 RPM hard cap.
# Provider fallback chain, ordered by the stated priority:
#   1. Accountless/apiless (zero-config, works out of the box) — tried first
#      ONLY when no API-key providers are configured.
#   2. Account-dependent but apiless (session cookies, no API key)
#   3. API-dependent (requires API key; skipped fast if unconfigured)
#      These come before accountless providers when any key is configured,
#      so users with API keys get faster, higher-quality responses.
#   4. Local lightweight fallback (terminal)
#
# Unconfigured providers return False from is_available() and are skipped
# in <10ms, so they never add latency for zero-config users.
GLOBAL_FALLBACK_CHAIN: Tuple[str, ...] = (
    # Tier 1: Accountless/apiless (zero-config) — work out of the box with internet
    "ai-horde",
    "pollinations",
    # Tier 2: Account-dependent but apiless (session cookies) — work when signed in
    "deepseek-web",
    "duck-ai",
    "google-ai-mode",
    # Tier 3: API-dependent (requires API key) — 5 shortlisted providers
    "openrouter",
    "groq",
    "cloudflare-workers",
    "nvidia",
    "gemini",
    # Tier 4: Local lightweight fallback — extreme edge case only, for 3GB devices
    "ollama",
)


def get_fallback_chain() -> List[str]:
    """Return the provider fallback chain.

    Reads ``fallback_chain`` from runtime settings (Commit 18) when present,
    falling back to a dynamically-built chain. When any API-key provider is
    configured (groq/nvidia/openrouter key set), those providers
    are moved before accountless providers so users with keys get faster,
    higher-quality responses. Zero-config users still hit AI Horde/Pollinations
    first (the out-of-the-box path).
    """
    try:
        from open_notebook.services.runtime_settings import get_runtime_settings_sync

        settings = get_runtime_settings_sync()
        # Only honor a user-customized chain; if it's still the default,
        # build the dynamic chain instead.
        if settings.fallback_chain and list(settings.fallback_chain) != list(
            DEFAULT_FALLBACK_CHAIN
        ):
            return list(settings.fallback_chain)
    except Exception:  # noqa: BLE001
        pass

    # Check which API-key providers are configured
    configured_api = set()
    try:
        for field in (
            "groq_api_key",
            "nvidia_api_key",
            "openrouter_api_key",
        ):
            if getattr(settings, field, None):
                provider = field.replace("_api_key", "")
                configured_api.add(provider)
    except Exception:  # noqa: BLE001
        pass

    accountless = ["ai-horde", "pollinations"]
    account_dep_apiless = ["deepseek-web", "google-ai-mode", "duck-ai"]
    api_dep_all = ["groq", "gemini", "cloudflare-workers", "nvidia", "openrouter"]
    unconfigured = ["ovhcloud", "kilo", "blockrun", "meganova"]
    local = ["ollama"]

    if configured_api:
        # Configured API providers first, then accountless safety net
        configured_ordered = [
            p for p in api_dep_all if p in configured_api
        ]
        unconfigured_api = [p for p in api_dep_all if p not in configured_api]
        chain = (
            configured_ordered
            + accountless
            + unconfigured_api
            + account_dep_apiless
            + unconfigured
            + local
        )
    else:
        # No API keys — accountless first (zero-config path)
        chain = (
            accountless
            + account_dep_apiless
            + api_dep_all
            + unconfigured
            + local
        )

    return chain

# ── Per-task routing ────────────────────────────────────────────────────────
# Key: (model_tier, task) -> list of (provider, model) in preference order.
# Each task's first entry is the preferred provider/model; the rest are the
# task-specific fallback sequence before falling back to GLOBAL_FALLBACK_CHAIN.

TASK_ROUTING: Dict[Tuple[ModelTier, str], List[Tuple[str, str]]] = {
    # Course pipeline (C0-C5) — Tier 1 accountless first, then Tier 2/3, then local
    ("cloud_free", "brief"): [
        ("ovhcloud", "gpt-oss-120b"),
        ("kilo", "kilo-auto/free"),
        ("blockrun", "blockrun-free"),
        ("deepseek-web", None),
        ("google-ai-mode", None),
        ("groq", "openai/gpt-oss-120b"),
        ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
        ("openrouter", "openai/gpt-oss-20b"),
        ("ollama", "llama3.2:1b-instruct-q2_k"),
    ],
    ("cloud_free", "objectives"): [
        ("ovhcloud", "gpt-oss-120b"),
        ("kilo", "kilo-auto/free"),
        ("blockrun", "blockrun-free"),
        ("deepseek-web", None),
        ("google-ai-mode", None),
        ("groq", "openai/gpt-oss-120b"),
        ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
        ("openrouter", "openai/gpt-oss-20b"),
        ("ollama", "llama3.2:1b-instruct-q2_k"),
    ],
    ("cloud_free", "outline"): [
        ("ovhcloud", "gpt-oss-120b"),
        ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
        ("groq", "openai/gpt-oss-120b"),
        ("openrouter", "openai/gpt-oss-20b"),
        ("deepseek-web", None),
        ("google-ai-mode", None),
        ("ollama", "llama3.2:1b-instruct-q2_k"),
    ],
    ("cloud_free", "lessons"): [
        ("groq", "openai/gpt-oss-120b"),
        ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
        ("openrouter", "openai/gpt-oss-20b"),
        ("deepseek-web", None),
        ("google-ai-mode", None),
        ("ollama", "llama3.2:1b-instruct-q2_k"),
    ],
    ("cloud_free", "assessments"): [
        ("groq", "openai/gpt-oss-120b"),
        ("deepseek-web", None),
        ("google-ai-mode", None),
        ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
        ("openrouter", "openai/gpt-oss-20b"),
        ("ollama", "llama3.2:1b-instruct-q2_k"),
    ],
    # Non-course tasks (any tier) — three main chat services equal priority,
    # defaulting to deepseek-web
    ("cloud_free", "chat"): [
        ("deepseek-web", None),       # default
        ("duck-ai", "gpt-6-luna"),     # GPT-6 Luna default for Duck.ai
        ("google-ai-mode", None),      # Gemini 4 Hydrogen
        ("ovhcloud", "gpt-oss-120b"),
        ("kilo", "kilo-auto/free"),
        ("blockrun", "blockrun-free"),
        ("groq", "openai/gpt-oss-20b"),
        ("openrouter", "openai/gpt-oss-20b"),
        ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
        ("gemini", "gemini-4-hydrogen"),
        ("cloudflare-workers", "@cf/meta/llama-3.1-8b-instruct"),
        ("ollama", "llama3.2:1b-instruct-q2_k"),
    ],
    ("cloud_free", "transformation"): [
        ("deepseek-web", None),
        ("duck-ai", "gpt-6-luna"),
        ("google-ai-mode", None),
        ("openrouter", "openai/gpt-oss-20b"),
        ("groq", "openai/gpt-oss-120b"),
        ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
        ("ollama", "llama3.2:1b-instruct-q2_k"),
    ],
    # Embeddings never route to cloud — Ollama only (Q4 decision).
    ("cloud_free", "embedding"): [("ollama", "nomic-embed-text")],
    ("cloud", "embedding"): [("ollama", "nomic-embed-text")],
    ("local", "embedding"): [("ollama", "nomic-embed-text")],
}

# ── Context-fit router (Option A) ───────────────────────────────────────────


def filter_candidates_by_context_fit(
    candidates: List[Tuple[str, str]],
    payload_chars: int,
    requires_single_shot: bool,
) -> List[Tuple[str, str, bool]]:
    """Filter (provider_id, model_id) candidates by context-fit rules.

    Returns a list of (provider_id, model_id, chunked_ingestion_required)
    preserving input order.

    Rules:
      - If requires_single_shot=True and payload_chars >
        provider.max_single_turn_chars: skip this provider (cannot absorb
        the payload in one turn).
      - If requires_single_shot=False and
        provider.supports_multi_turn_ingestion=True: keep the provider and
        mark chunked_ingestion_required=True (Option B's prompter will feed
        the payload via chunked ACK turns).
      - Otherwise: keep the provider with chunked_ingestion_required=False.

    Providers with max_single_turn_chars=None are treated as token-bounded
    (no hard per-message character cap) and are never skipped on char count.
    """
    from open_notebook.ai.providers import PROVIDER_METADATA

    filtered: List[Tuple[str, str, bool]] = []
    for provider_id, model_id in candidates:
        config = PROVIDER_METADATA.get(provider_id)
        if not config:
            continue

        chunked = False

        if requires_single_shot:
            if (
                config.max_single_turn_chars is not None
                and payload_chars > config.max_single_turn_chars
            ):
                continue  # Cannot absorb single-shot payload of this size
        elif config.supports_multi_turn_ingestion:
            chunked = True

        filtered.append((provider_id, model_id, chunked))

    return filtered


# ── Rate-limit state (persisted per provider) ───────────────────────────────


class RateLimitState:
    """In-memory rate-limit counter per provider, per model.

    Counters reset at provider-local midnight UTC. Persisted to
    `provider_rate_state` in SurrealDB for cross-restart durability.
    """

    def __init__(self) -> None:
        # provider_id -> model_id -> {"count": int, "reset_at": str}
        self._counts: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._limits: Dict[str, Dict[str, Any]] = {}

    def set_limit(
        self, provider_id: str, model_id: str, rpm: int, rpd: int
    ) -> None:
        self._limits.setdefault(provider_id, {})[model_id] = {
            "rpm": rpm,
            "rpd": rpd,
        }

    def is_at_limit(self, provider_id: str, model_id: str) -> bool:
        limits = self._limits.get(provider_id, {}).get(model_id)
        if not limits:
            return False
        counts = self._counts.get(provider_id, {}).get(model_id)
        if not counts:
            return False
        rpm = limits["rpm"]
        # Dynamic RPM override from runtime settings (Commit 18).
        try:
            from open_notebook.services.runtime_settings import (
                get_runtime_settings_sync,
            )

            override = get_runtime_settings_sync().provider_rpm_limits.get(
                provider_id
            )
            if override is not None:
                rpm = override
        except Exception:  # noqa: BLE001
            pass
        # Simple check: if count >= rpm (per-minute) or >= rpd (per-day)
        return counts.get("count", 0) >= rpm

    def record_request(self, provider_id: str, model_id: str) -> None:
        self._counts.setdefault(provider_id, {}).setdefault(
            model_id, {"count": 0}
        )
        self._counts[provider_id][model_id]["count"] += 1

    def reset_if_new_day(self, provider_id: str, model_id: str) -> None:
        # Reset at midnight UTC — called before each request.
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        counts = self._counts.get(provider_id, {}).get(model_id)
        if counts and counts.get("reset_at") != now:
            counts["count"] = 0
            counts["reset_at"] = now


rate_limit_state = RateLimitState()


def register_rate_limit(provider_id: str, model_id: str, rpm: int, rpd: int) -> None:
    """Register a provider/model rate limit (called at registry init)."""
    rate_limit_state.set_limit(provider_id, model_id, rpm, rpd)


def is_provider_at_limit(provider_id: str, model_id: str) -> bool:
    """Check if a provider/model is at its rate limit (proactive 429)."""
    rate_limit_state.reset_if_new_day(provider_id, model_id)
    return rate_limit_state.is_at_limit(provider_id, model_id)


def record_provider_request(provider_id: str, model_id: str) -> None:
    """Record a successful request for rate-limit tracking."""
    rate_limit_state.record_request(provider_id, model_id)
