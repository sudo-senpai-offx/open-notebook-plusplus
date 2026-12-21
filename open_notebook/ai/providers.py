"""
Provider abstraction layer for ON++ cloud AI services.

Separates the concept of a *provider* (DeepSeek-web, Google AI Mode, Duck.ai,
Ollama/local) from a *model* (deepseek-chat, gemini-4-hydrogen, gpt-6-luna,
llama3.2:1b-instruct-q2_k). Each provider has its own credentials, rate limits, attachment
limits, and context window, and knows how to send messages to its upstream API.

Design goals:
- No Playwright/CDP — lightweight wrappers only (curl_cffi, httpx, p2d-duck)
- Provider-agnostic chat routing: chat.py uses ProviderRegistry to dispatch
- Per-provider attachment limits and context windows respected by preprocessor
- Resumable switching: context can be fed to any provider via preprocessing
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
from loguru import logger

# ---------------------------------------------------------------------------
# Provider metadata
# ---------------------------------------------------------------------------

# ── Tier 1: Accountless / API-less cloud services (no signup, no key) ──
PROVIDER_OVHCLOUD = "ovhcloud"
PROVIDER_KILO = "kilo"
PROVIDER_BLOCKRUN = "blockrun"
PROVIDER_AI_HORDE = "ai-horde"
PROVIDER_POLLINATIONS = "pollinations"
PROVIDER_MEGANOVA = "meganova"

# ── Tier 2: Account-dependent, API-less (session-cookie based) ──
PROVIDER_DEEPSEEK_WEB = "deepseek-web"
PROVIDER_GOOGLE_AI_MODE = "google-ai-mode"
PROVIDER_DUCK_AI = "duck-ai"

# ── Tier 3: API-dependent (free tiers, no card required — narrowed to 5) ──
PROVIDER_GROQ = "groq"
PROVIDER_NVIDIA = "nvidia"
PROVIDER_OPENROUTER = "openrouter"
PROVIDER_GEMINI = "gemini"
PROVIDER_CLOUDFLARE_WORKERS = "cloudflare-workers"

# ── Tier 4: Local (Ollama) ──
PROVIDER_OLLAMA = "ollama"

ALL_CLOUD_PROVIDERS = [
    PROVIDER_OVHCLOUD,
    PROVIDER_KILO,
    PROVIDER_BLOCKRUN,
    PROVIDER_AI_HORDE,
    PROVIDER_POLLINATIONS,
    PROVIDER_MEGANOVA,
    PROVIDER_DEEPSEEK_WEB,
    PROVIDER_GOOGLE_AI_MODE,
    PROVIDER_DUCK_AI,
    PROVIDER_GROQ,
    PROVIDER_NVIDIA,
    PROVIDER_OPENROUTER,
    PROVIDER_GEMINI,
    PROVIDER_CLOUDFLARE_WORKERS,
]

DEFAULT_DUCK_AI_MODELS = [
    "gpt-6-luna",
    "claude-haiku-5.5",
    "gpt-5.4-mini",
    "mistral-small-4",
    "gpt-oss-120b",
    "gemma-4-31b",
]

DEFAULT_DUCK_AI_MODEL = "gpt-6-luna"


@dataclass(frozen=True)
class ProviderConfig:
    """Immutable metadata for a cloud AI provider."""

    provider_id: str
    display_name: str
    supports_attachments: bool
    supports_reasoning: bool
    max_files: int
    max_size_mb: int
    context_window_tokens: int
    default_model: Optional[str]
    available_models: List[str]
    # Rate limits (requests per window)
    rate_limit_requests: int
    rate_limit_window_seconds: int
    min_interval_seconds: float
    # Test model for connection testing (model_name, model_type)
    test_model: Optional[str] = None
    test_model_type: Optional[str] = None
    # OpenAI-compatible discovery URL (for providers that expose one)
    openai_compat_discovery_url: Optional[str] = None
    # Required environment variable for API key
    required_env: Tuple[str, ...] = ()
    # Base URL environment variable override
    base_url_env: Optional[str] = None
    # Supported modalities (language, embedding, text_to_speech, speech_to_text)
    modalities: Tuple[str, ...] = ("language",)
    # Environment configuration for migration checks
    # Returns dict with keys: "required", "required_any", "optional"
    env_config: Optional[Callable[[], Dict[str, List[str]]]] = None
    # Curated default model whitelist per provider (used for UI default,
    # fallback routing, and smoke tests). Discovery still runs on /v1/models
    # but routing prefers these models.
    default_models: List[str] = field(default_factory=list)
    # Extra HTTP headers merged into every request (e.g. OpenRouter attribution).
    extra_headers: Dict[str, str] = field(default_factory=dict)
    # ── Context envelope (Option A) ──────────────────────────────────────
    # Split single-turn input from total session window:
    #   max_single_turn_chars = hard per-message character cap (None if only
    #     token-bounded, e.g. most OpenAI-compatible APIs).
    #   max_session_tokens = total context window across a session/thread.
    #   session_ttl_hours = after this many hours of inactivity, the thread
    #     may be locked/reset server-side (None if no known TTL).
    #   supports_multi_turn_ingestion = True if the provider can accept >N
    #     chars via chunked ACK turns (e.g. DeepSeek Web), False for stateless
    #     per-request wrappers (e.g. Duck.ai).
    #   reasoning_format = how the provider surfaces reasoning: "none",
    #     "think_tags" (<think>...</think>), "reasoning_content" delta, or
    #     "unknown".
    max_single_turn_chars: Optional[int] = None
    max_session_tokens: int = 131_072
    session_ttl_hours: Optional[int] = None
    supports_multi_turn_ingestion: bool = False
    reasoning_format: str = "unknown"


def _default_env_config() -> Dict[str, List[str]]:
    """Default env config: providers get config from DB, not env vars."""
    return {"required": [], "required_any": [], "optional": []}


PROVIDER_METADATA: Dict[str, ProviderConfig] = {
    PROVIDER_DEEPSEEK_WEB: ProviderConfig(
        provider_id=PROVIDER_DEEPSEEK_WEB,
        display_name="DeepSeek-web",
        supports_attachments=True,
        supports_reasoning=True,
        max_files=50,
        max_size_mb=100,
        context_window_tokens=1_000_000,
        default_model="deepseek-chat",
        available_models=["deepseek-chat"],
        rate_limit_requests=60,
        rate_limit_window_seconds=60,
        min_interval_seconds=1.0,
        test_model="deepseek-chat",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        # ── Context envelope ─────────────────────────────────────────────
        # DeepSeek Web enforces an unpublished ~40K-char single-input cap and
        # locks threads after ~72h–7d of inactivity. 38K leaves a 2K buffer.
        max_single_turn_chars=38_000,
        max_session_tokens=1_000_000,
        session_ttl_hours=168,
        supports_multi_turn_ingestion=True,
        reasoning_format="think_tags",
    ),
    PROVIDER_GOOGLE_AI_MODE: ProviderConfig(
        provider_id=PROVIDER_GOOGLE_AI_MODE,
        display_name="Google AI Mode (Gemini 4 Hydrogen)",
        supports_attachments=True,
        supports_reasoning=True,
        max_files=10,
        max_size_mb=100,
        context_window_tokens=32_000,  # Free tier; sliding window
        default_model="gemini-4-hydrogen",
        available_models=["gemini-4-hydrogen"],
        rate_limit_requests=60,
        rate_limit_window_seconds=60,
        min_interval_seconds=2.0,
        test_model="gemini-4-hydrogen",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        # Lightpanda CDP server URL for browser-based Google AI Mode access.
        # Run: lightpanda serve --host 127.0.0.1 --port 9222
        base_url_env="LIGHTPANDA_CDP_URL",
        # ── Context envelope ─────────────────────────────────────────────
        # Temporary Threads are unauthenticated and lose state on reset.
        # Per-turn context window is enforced; no multi-turn ingestion.
        max_single_turn_chars=None,
        max_session_tokens=32_000,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="none",
    ),
    PROVIDER_DUCK_AI: ProviderConfig(
        provider_id=PROVIDER_DUCK_AI,
        display_name="Duck.ai",
        supports_attachments=True,
        supports_reasoning=False,
        max_files=1,
        max_size_mb=100,
        context_window_tokens=32_000,  # Unpublished; estimated
        default_model=DEFAULT_DUCK_AI_MODEL,
        available_models=list(DEFAULT_DUCK_AI_MODELS),
        rate_limit_requests=20,
        rate_limit_window_seconds=60,
        min_interval_seconds=1.0,
        test_model="gpt-6-luna",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        # ── Context envelope ─────────────────────────────────────────────
        # Stateless per-request wrapper; no multi-turn ingestion, no session
        # persistence across browser restarts (localStorage only).
        max_single_turn_chars=None,
        max_session_tokens=32_000,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="none",
    ),
    PROVIDER_OLLAMA: ProviderConfig(
        provider_id=PROVIDER_OLLAMA,
        display_name="Ollama (Local)",
        supports_attachments=False,
        supports_reasoning=False,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=8192,
        default_model="llama3.2:1b-instruct-q2_k",
        available_models=[],
        rate_limit_requests=0,
        rate_limit_window_seconds=60,
        min_interval_seconds=0.0,
        test_model="llama3.2:1b-instruct-q2_k",
        test_model_type="chat",
        modalities=("language", "embedding"),
        env_config=_default_env_config,
        # ── Context envelope ─────────────────────────────────────────────
        # Local Ollama: token-bounded, no multi-turn ingestion protocol.
        max_single_turn_chars=None,
        max_session_tokens=8192,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="none",
    ),
    PROVIDER_GROQ: ProviderConfig(
        provider_id=PROVIDER_GROQ,
        display_name="Groq",
        supports_attachments=False,
        supports_reasoning=True,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=131_072,
        default_model="openai/gpt-oss-120b",
        default_models=[
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
            "qwen/qwen3.8-27b",
        ],
        available_models=[],
        rate_limit_requests=25,
        rate_limit_window_seconds=60,
        min_interval_seconds=2.4,
        test_model="openai/gpt-oss-120b",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url="https://api.groq.com/openai/v1/models",
        required_env=("GROQ_API_KEY",),
        base_url_env="GROQ_API_BASE",
        # ── Context envelope ─────────────────────────────────────────────
        # Token-bounded OpenAI-compatible API; no multi-turn ingestion needed.
        max_single_turn_chars=None,
        max_session_tokens=131_072,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="reasoning_content",
    ),
    PROVIDER_NVIDIA: ProviderConfig(
        provider_id=PROVIDER_NVIDIA,
        display_name="NVIDIA NIM",
        supports_attachments=False,
        supports_reasoning=True,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=1_000_000,
        default_model="nvidia/nemotron-3.5-super-vl-120b-a12b",
        default_models=[
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "deepseek-ai/deepseek-v4-pro",
            "google/gemma-4-31b-it",
        ],
        available_models=[
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "deepseek-ai/deepseek-v4-pro",
            "google/gemma-4-31b-it",
        ],
        rate_limit_requests=38,
        rate_limit_window_seconds=60,
        min_interval_seconds=1.6,
        test_model="nvidia/nemotron-3.5-super-vl-120b-a12b",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url="https://integrate.api.nvidia.com/v1/models",
        required_env=("NVIDIA_API_KEY",),
        base_url_env="NVIDIA_API_BASE",
        # ── Context envelope ─────────────────────────────────────────────
        # Free tier capped at ~40 RPM (hard 429 above). 1M context on
        # deepseek-v4-pro and nemotron-3.5-super-vl makes NVIDIA NIM the
        # single-shot overflow target for payloads > DeepSeek Web's 40K cap.
        max_single_turn_chars=None,
        max_session_tokens=1_000_000,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="reasoning_content",
    ),
    PROVIDER_OPENROUTER: ProviderConfig(
        provider_id=PROVIDER_OPENROUTER,
        display_name="OpenRouter",
        supports_attachments=False,
        supports_reasoning=True,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=131_072,
        default_model="openai/gpt-oss-20b",
        default_models=[
            "openai/gpt-oss-20b",
            "google/gemma-4-31b-it:free",
        ],
        available_models=[],
        rate_limit_requests=17,
        rate_limit_window_seconds=60,
        min_interval_seconds=3.5,
        test_model="openai/gpt-oss-20b",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url="https://openrouter.ai/api/v1/models",
        required_env=("OPENROUTER_API_KEY",),
        base_url_env="OPENROUTER_API_BASE",
        extra_headers={
            "HTTP-Referer": "https://github.com/sudo-senpai-offx/open-notebook-plusplus",
            "X-OpenRouter-Title": "Open Notebook++",
            "X-OpenRouter-Categories": "education,productivity",
        },
        # ── Context envelope ─────────────────────────────────────────────
        max_single_turn_chars=None,
        max_session_tokens=131_072,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="reasoning_content",
    ),
    # ── Tier 1: Accountless / API-less (OpenAI-compatible) ──
    PROVIDER_OVHCLOUD: ProviderConfig(
        provider_id=PROVIDER_OVHCLOUD,
        display_name="OVHcloud AI Endpoints",
        supports_attachments=False,
        supports_reasoning=True,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=262_144,
        default_model="gpt-oss-120b",
        available_models=[
            "gpt-oss-120b",
            "gpt-oss-20b",
            "Meta-Llama-3_3-70B-Instruct",
            "Qwen3.8-27B",
            "Qwen3.5-397B-A17B",
            "DeepSeek-V4.1-Flash-1017",
            "Mistral-Small-3.2-24B-Instruct-2506",
        ],
        rate_limit_requests=2,
        rate_limit_window_seconds=60,
        min_interval_seconds=30.0,
        test_model="gpt-oss-20b",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url="https://oai.endpoints.kepler.ai.cloud.ovh.net/v1/models",
        required_env=(),
        base_url_env="OVHCLOUD_API_BASE",
        max_single_turn_chars=None,
        max_session_tokens=262_144,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="reasoning_content",
    ),
    PROVIDER_KILO: ProviderConfig(
        provider_id=PROVIDER_KILO,
        display_name="Kilo AI Gateway",
        supports_attachments=False,
        supports_reasoning=True,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=131_072,
        default_model="kilo-auto/free",
        available_models=[
            "kilo-auto/free",
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3.5-super-vl:free",
            "recursive/flint-v1.0:free",
            "baidu/ernie-5.5-flash-preview:free",
        ],
        rate_limit_requests=200,
        rate_limit_window_seconds=3600,
        min_interval_seconds=18.0,
        test_model="kilo-auto/free",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url="https://ai-gateway.kilo.ai/api/v1/models",
        required_env=(),
        base_url_env="KILO_API_BASE",
        max_single_turn_chars=None,
        max_session_tokens=131_072,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="reasoning_content",
    ),
    PROVIDER_BLOCKRUN: ProviderConfig(
        provider_id=PROVIDER_BLOCKRUN,
        display_name="BlockRun",
        supports_attachments=False,
        supports_reasoning=True,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=131_072,
        default_model="blockrun-free",
        available_models=["blockrun-free"],
        rate_limit_requests=30,
        rate_limit_window_seconds=60,
        min_interval_seconds=2.0,
        test_model="blockrun-free",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url="https://api.blockrun.co/v1/models",
        required_env=(),
        base_url_env="BLOCKRUN_API_BASE",
        max_single_turn_chars=None,
        max_session_tokens=131_072,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="reasoning_content",
    ),
    PROVIDER_AI_HORDE: ProviderConfig(
        provider_id=PROVIDER_AI_HORDE,
        display_name="AI Horde",
        supports_attachments=False,
        supports_reasoning=False,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=131_072,
        default_model="koboldcpp/Qwen3-0.6B",
        available_models=["koboldcpp/Qwen3-0.6B"],
        rate_limit_requests=2,
        rate_limit_window_seconds=1,
        min_interval_seconds=0.5,
        test_model="koboldcpp/Qwen3-0.6B",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url="https://oai.aihorde.net/v1/models",
        required_env=(),
        base_url_env="AI_HORDE_API_BASE",
        max_single_turn_chars=None,
        max_session_tokens=131_072,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="none",
    ),
    PROVIDER_POLLINATIONS: ProviderConfig(
        provider_id=PROVIDER_POLLINATIONS,
        display_name="Pollinations",
        supports_attachments=False,
        supports_reasoning=False,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=131_072,
        default_model="openai",
        available_models=["openai"],
        rate_limit_requests=60,
        rate_limit_window_seconds=60,
        min_interval_seconds=1.0,
        test_model="openai",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url=None,
        required_env=(),
        base_url_env="POLLINATIONS_API_BASE",
        max_single_turn_chars=None,
        max_session_tokens=131_072,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="none",
    ),
    PROVIDER_MEGANOVA: ProviderConfig(
        provider_id=PROVIDER_MEGANOVA,
        display_name="MegaNova",
        supports_attachments=False,
        supports_reasoning=True,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=131_072,
        default_model="manta-mini-1.0",
        available_models=["manta-mini-1.0"],
        rate_limit_requests=50,
        rate_limit_window_seconds=86400,
        min_interval_seconds=1728.0,
        test_model="manta-mini-1.0",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url="https://api.meganova.ai/v1/models",
        required_env=(),
        base_url_env="MEGANOVA_API_BASE",
        max_single_turn_chars=None,
        max_session_tokens=131_072,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="reasoning_content",
    ),
    # ── Tier 3: API-dependent (narrowed to 5) ──
    PROVIDER_GEMINI: ProviderConfig(
        provider_id=PROVIDER_GEMINI,
        display_name="Google Gemini",
        supports_attachments=True,
        supports_reasoning=True,
        max_files=10,
        max_size_mb=100,
        context_window_tokens=1_000_000,
        default_model="gemini-4-hydrogen",
        available_models=[
            "gemini-4-hydrogen",
            "gemini-3.8-flash",
            "gemini-3.6-flash",
            "gemini-2.5-flash",
            "gemma-4",
        ],
        rate_limit_requests=60,
        rate_limit_window_seconds=60,
        min_interval_seconds=1.0,
        test_model="gemini-4-hydrogen",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url="https://generativelanguage.googleapis.com/v1beta/openai/models",
        required_env=("GEMINI_API_KEY",),
        base_url_env="GEMINI_API_BASE",
        max_single_turn_chars=None,
        max_session_tokens=1_000_000,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="reasoning_content",
    ),
    PROVIDER_CLOUDFLARE_WORKERS: ProviderConfig(
        provider_id=PROVIDER_CLOUDFLARE_WORKERS,
        display_name="Cloudflare Workers AI",
        supports_attachments=False,
        supports_reasoning=True,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=131_072,
        default_model="@cf/meta/llama-3.1-8b-instruct",
        available_models=[
            "@cf/meta/llama-3.1-8b-instruct",
            "@cf/meta/llama-3.2-1b-instruct",
            "@cf/mistral/mistral-7b-instruct-v0.1",
        ],
        rate_limit_requests=100,
        rate_limit_window_seconds=86400,
        min_interval_seconds=864.0,
        test_model="@cf/meta/llama-3.1-8b-instruct",
        test_model_type="chat",
        modalities=("language",),
        env_config=_default_env_config,
        openai_compat_discovery_url=None,
        required_env=("CLOUDFLARE_API_TOKEN",),
        base_url_env="CLOUDFLARE_API_BASE",
        max_single_turn_chars=None,
        max_session_tokens=131_072,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="reasoning_content",
    ),
}


# PROVIDERS dict exported for connection_tester.py (avoids circular import)
PROVIDERS: Dict[str, ProviderConfig] = dict(PROVIDER_METADATA)


def get_provider_config(provider_id: str) -> Optional[ProviderConfig]:
    """Return metadata for a provider, or None if unknown."""
    return PROVIDER_METADATA.get(provider_id)


# ---------------------------------------------------------------------------
# Provider base class
# ---------------------------------------------------------------------------


class ProviderRateLimitOrCaptchaError(Exception):
    """Raised when a provider hits a rate limit or CAPTCHA that requires
    immediate failover to the next provider in the fallback chain.

    Attributes:
        provider_id: The provider that raised the error.
        message: Human-readable error message.
        retry_after: Suggested seconds to wait before retrying this provider,
            or None if the provider should be skipped until its cooldown
            expires (e.g. daily quota until 00:00 UTC).
    """

    def __init__(
        self,
        provider_id: str,
        message: str,
        retry_after: Optional[float] = None,
    ):
        super().__init__(message)
        self.provider_id = provider_id
        self.message = message
        self.retry_after = retry_after


class ProviderSendResult:
    """Outcome of sending a message through a provider."""

    def __init__(
        self,
        *,
        ok: bool,
        response: Optional[str] = None,
        thinking: Optional[str] = None,
        reasoning_content: Optional[str] = None,
        error: Optional[str] = None,
        manual_login_required: bool = False,
        rate_limited: bool = False,
        retry_after: Optional[float] = None,
        session_id: Optional[str] = None,
        provider_session_id: Optional[str] = None,
        used_provider: Optional[str] = None,
        provider_used: Optional[str] = None,
        escalated: bool = False,
        ref_file_ids: Optional[List[str]] = None,
        paused: bool = False,
        job_id: Optional[str] = None,
    ):
        self.ok = ok
        self.response = response
        self.thinking = thinking
        self.reasoning_content = reasoning_content
        self.error = error
        self.manual_login_required = manual_login_required
        self.rate_limited = rate_limited
        self.retry_after = retry_after
        self.session_id = session_id
        self.provider_session_id = provider_session_id
        # provider_used is the frontend-facing alias; used_provider is the internal name.
        self.used_provider = used_provider or provider_used
        self.provider_used = self.used_provider
        self.escalated = escalated
        self.count: int = (
            0  # Number of items generated (e.g., flashcards) — set by callers
        )
        self.ref_file_ids = ref_file_ids
        self.paused = paused
        self.job_id = job_id or []


class BaseProvider:
    """Abstract base class for cloud AI providers."""

    provider_id: str
    config: ProviderConfig

    def __init__(self, provider_id: str, config: ProviderConfig):
        self.provider_id = provider_id
        self.config = config
        # Rate limit tracking: timestamps of requests in the current window
        self._request_times: List[float] = []
        self._lock = asyncio.Lock()

    async def _check_rate_limit(self) -> Optional[str]:
        """Check if a request would exceed the rate limit.

        Returns an error message if rate limited, None otherwise.
        Proactively returns 429 before hitting the provider's actual limit
        to avoid client bans and ToS violations.
        """
        async with self._lock:
            now = time.monotonic()
            # Drop requests outside the window
            self._request_times = [
                t
                for t in self._request_times
                if now - t < self.config.rate_limit_window_seconds
            ]
            if len(self._request_times) >= self.config.rate_limit_requests:
                return (
                    f"Rate limit exceeded: {self.config.rate_limit_requests} "
                    f"requests per {self.config.rate_limit_window_seconds}s. "
                    f"Wait for quota reset."
                )
            self._request_times.append(now)
        return None

    async def is_available(self) -> bool:
        """Return True if the provider is currently reachable and configured."""
        raise NotImplementedError

    async def _send_message_impl(
        self,
        message: str,
        *,
        session_id: Optional[str] = None,
        thinking_enabled: bool = False,
        ref_file_ids: Optional[List[str]] = None,
        timeout: float = 120.0,
        model: Optional[str] = None,
        pc_fallback: bool = False,
        notebook_id: Optional[str] = None,
        hierarchical_summary: Optional[str] = None,
        session_ttl_hours: Optional[int] = None,
    ) -> ProviderSendResult:
        """Send a message and return the result. Implemented by each provider."""
        raise NotImplementedError

    async def send_message(
        self,
        message: str,
        *,
        session_id: Optional[str] = None,
        thinking_enabled: bool = False,
        ref_file_ids: Optional[List[str]] = None,
        timeout: float = 300.0,
        model: Optional[str] = None,
        pc_fallback: bool = False,
        notebook_id: Optional[str] = None,
        hierarchical_summary: Optional[str] = None,
        session_ttl_hours: Optional[int] = None,
    ) -> ProviderSendResult:
        """Send a message with transient-error retry and exponential backoff.

        Retry classification:
          - 429 (rate_limited=True), timeout, connection errors → transient,
            retried with exponential backoff + jitter. Retry-After header
            (provider sets retry_after on ProviderSendResult) is honored.
          - 401, 403, 404, invalid API key → permanent, fail fast.
          - Circuit breaker open → permanent for this call.

        Returns the final ProviderSendResult (ok=True on success, or the
        last error result if all retries are exhausted).
        """
        from open_notebook.utils.retry_classification import should_retry

        max_attempts = 3
        attempt = 0

        while True:
            attempt += 1
            try:
                result = await self._send_message_impl(
                    message,
                    session_id=session_id,
                    thinking_enabled=thinking_enabled,
                    ref_file_ids=ref_file_ids,
                    timeout=timeout,
                    model=model,
                    pc_fallback=pc_fallback,
                    notebook_id=notebook_id,
                    hierarchical_summary=hierarchical_summary,
                    session_ttl_hours=session_ttl_hours,
                )
            except httpx.HTTPStatusError as e:
                # _send_message_impl raises httpx.HTTPStatusError for permanent
                # client errors (401/403/410). The circuit breaker already
                # recorded the failure inside _send_message_impl. Convert
                # back to ok=False so the pipeline can move to the next
                # provider.
                result = ProviderSendResult(
                    ok=False,
                    error=f"Provider {self.provider_id} HTTP {e.response.status_code}: {e.response.text[:200]}",
                    used_provider=self.provider_id,
                )

            if result.ok:
                return result

            # Classify the error
            should, delay = should_retry(
                RuntimeError(result.error or "provider error"),
                attempt,
                max_attempts=max_attempts,
                retry_unknown=False,  # unknown errors → don't retry
            )

            if not should:
                return result

            # Honor Retry-After if the provider sent one
            if result.retry_after is not None:
                delay = result.retry_after

            # Cap retry delay — never sleep longer than MAX_RETRY_AFTER_SECONDS.
            # If a provider asks us to wait longer, open the circuit breaker
            # and fall to the next provider instead of hanging the pipeline
            # for an hour (e.g. Retry-After: 3600 on a free tier).
            MAX_RETRY_AFTER_SECONDS = 60.0
            if (
                result.retry_after is not None
                and result.retry_after > MAX_RETRY_AFTER_SECONDS
            ):
                from open_notebook.utils.circuit_breaker import (
                    get_circuit_breaker,
                )

                cb = await get_circuit_breaker(self.provider_id)
                cb._state.state = "open"
                cb._state.last_failure_time = time.monotonic()
                logger.warning(
                    f"Provider {self.provider_id}: Retry-After "
                    f"{result.retry_after:.0f}s exceeds "
                    f"{MAX_RETRY_AFTER_SECONDS:.0f}s cap — opening circuit "
                    f"breaker, falling to next provider"
                )
                return result

            delay = min(delay, MAX_RETRY_AFTER_SECONDS)
            logger.debug(
                f"Provider {self.provider_id}: transient error on attempt "
                f"{attempt}/{max_attempts}, retrying in {delay:.1f}s: "
                f"{result.error}"
            )
            await asyncio.sleep(delay)

    async def upload_attachment(self, file_path: str) -> Optional[str]:
        """Upload a file and return a provider-specific file reference ID."""
        raise NotImplementedError

    async def delete_session(self, session_id: str) -> bool:
        """Delete a session on the provider side (best effort)."""
        raise NotImplementedError

    def get_credentials(self) -> Dict[str, Any]:
        """Return provider-specific credentials for diagnostics."""
        raise NotImplementedError


# ---------------------------------------------------------------------------
# Provider registry
# ---------------------------------------------------------------------------


class ProviderRegistry:
    """Singleton registry mapping provider_id -> provider instance."""

    def __init__(self):
        self._providers: Dict[str, BaseProvider] = {}

    def register(self, provider: BaseProvider) -> None:
        self._providers[provider.provider_id] = provider

    def get(self, provider_id: str) -> Optional[BaseProvider]:
        return self._providers.get(provider_id)

    def get_all(self) -> Dict[str, BaseProvider]:
        return dict(self._providers)

    def is_available(self, provider_id: str) -> bool:
        provider = self._providers.get(provider_id)
        if provider is None:
            return False
        return provider.is_available()


registry = ProviderRegistry()


def register_provider(provider: BaseProvider) -> None:
    """Convenience function to register a provider with the global registry."""
    registry.register(provider)


def get_provider(provider_id: str) -> Optional[BaseProvider]:
    """Convenience function to get a provider from the global registry."""
    return registry.get(provider_id)
