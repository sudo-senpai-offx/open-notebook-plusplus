import os
from datetime import datetime, timezone
from typing import Any, ClassVar, Dict, List, Optional, Sequence, Union, cast

from pydantic import Field

# esperanto imports many optional provider deps at module load time.
# Some may not be installed in minimal environments; make the import
# best-effort so the backend can still start for HTTP-level testing.
try:
    from esperanto import (
        AIFactory,
        EmbeddingModel,
        LanguageModel,
        SpeechToTextModel,
        TextToSpeechModel,
    )
except Exception:  # noqa: BLE001
    AIFactory = None
    EmbeddingModel = None
    LanguageModel = None
    SpeechToTextModel = None
    TextToSpeechModel = None
from loguru import logger
from surrealdb import RecordID

from open_notebook.ai.connection_tester import normalize_anthropic_compatible_base_url
from open_notebook.database.repository import ensure_record_id, repo_query, repo_upsert
from open_notebook.domain.base import ObjectModel, RecordModel
from open_notebook.exceptions import ConfigurationError
from open_notebook.utils.url_validation import validate_url

ModelType = Union[LanguageModel, EmbeddingModel, SpeechToTextModel, TextToSpeechModel]

# Config keys from Credential.to_esperanto_config() that may carry a
# user-configured URL (ollama/azure/openai_compatible/vertex).
_URL_CONFIG_KEYS = (
    "base_url",
    "endpoint",
    "endpoint_llm",
    "endpoint_embedding",
    "endpoint_stt",
    "endpoint_tts",
)


async def _revalidate_config_urls(config: dict, provider: str) -> None:
    """
    Re-validate a credential's URL fields immediately before they're used for
    a real request.

    validate_url() is also enforced when a credential is created/updated, but
    that alone leaves a DNS-rebinding TOCTOU window: a hostname that resolved
    to a public IP at save time can later be repointed to an internal/
    metadata address, and Esperanto/httpx re-resolve DNS fresh on every
    connection. Re-checking here narrows that window to "this call", instead
    of "any time after the credential was saved".
    """
    for key in _URL_CONFIG_KEYS:
        value = config.get(key)
        if value:
            try:
                await validate_url(value, provider)
            except ValueError as e:
                raise ConfigurationError(str(e)) from e


async def resolve_anthropic_compatible_config(
    config: dict, **overrides
) -> tuple[str, dict]:
    """Resolve the shared chat/podcast provider contract without official fallback."""
    if not config:
        config = {
            "api_key": os.environ.get("ANTHROPIC_COMPATIBLE_API_KEY", ""),
            "base_url": os.environ.get("ANTHROPIC_COMPATIBLE_BASE_URL", ""),
        }
    # Resolve the environment before kwargs: max_tokens/temperature alone must
    # not suppress fallback for an unlinked model.
    config = {**config, **overrides}
    if (
        not str(config.get("api_key") or "").strip()
        or not str(config.get("base_url") or "").strip()
    ):
        raise ConfigurationError(
            "Anthropic-compatible models require a base URL and API key"
        )
    await _revalidate_config_urls(config, "anthropic_compatible")
    config["base_url"] = normalize_anthropic_compatible_base_url(
        str(config["base_url"])
    )
    return "anthropic", config


class Model(ObjectModel):
    table_name: ClassVar[str] = "model"
    nullable_fields: ClassVar[set[str]] = {"credential"}
    name: str
    provider: str
    type: str
    credential: Optional[str] = None

    @classmethod
    async def get_models_by_type(cls, model_type):
        models = await repo_query(
            "SELECT * FROM model WHERE type=$model_type;", {"model_type": model_type}
        )
        return [Model(**model) for model in models]

    @classmethod
    async def get_display_info_for_ids(
        cls, model_ids: Sequence[Union[str, RecordID]]
    ) -> Dict[str, Dict[str, str]]:
        """
        Batch-fetch {provider, name} display info for many model IDs in one
        query.

        Episode listing resolves the model references stored in the
        denormalized episode/speaker profile snapshots (outline_llm,
        transcript_llm, voice_model) into human-readable display fields.
        Doing that with Model.get() would cost one round trip per reference
        per episode (no connection pooling in the repository layer) - this
        collects the distinct IDs and resolves them in a single query,
        mirroring PodcastEpisode.get_job_details_for_commands().

        Unresolvable IDs (deleted models) are simply absent from the result;
        a total query failure returns an empty dict so display resolution
        degrades gracefully instead of breaking the caller.
        """
        ids = sorted({str(mid) for mid in model_ids if mid})
        grouped: Dict[str, Dict[str, str]] = {}
        if not ids:
            return grouped
        try:
            result = await repo_query(
                "SELECT id, name, provider FROM model WHERE id IN $model_ids",
                {"model_ids": [ensure_record_id(mid) for mid in ids]},
            )
        except Exception as e:
            logger.error(f"Error batch-fetching model display info: {e}")
            return grouped
        for row in result:
            grouped[str(row.get("id"))] = {
                "provider": row.get("provider", ""),
                "name": row.get("name", ""),
            }
        return grouped

    @classmethod
    async def get_by_credential(cls, credential_id: str):
        """Get all models linked to a specific credential."""
        models = await repo_query(
            "SELECT * FROM model WHERE credential=$cred_id;",
            {"cred_id": ensure_record_id(credential_id)},
        )
        return [Model(**model) for model in models]

    def _prepare_save_data(self) -> Dict[str, Any]:
        data = super()._prepare_save_data()
        if data.get("credential"):
            data["credential"] = ensure_record_id(data["credential"])
        return data

    async def get_credential_obj(self):
        """Get the Credential object linked to this model, if any."""
        if not self.credential:
            return None
        from open_notebook.domain.credential import Credential

        try:
            return await Credential.get(self.credential)
        except Exception:
            logger.warning(
                f"Could not load credential {self.credential} for model {self.id}"
            )
            return None


class DefaultModels(RecordModel):
    record_id: ClassVar[str] = "open_notebook:default_models"
    default_chat_model: Optional[str] = None
    default_transformation_model: Optional[str] = None
    large_context_model: Optional[str] = None
    default_text_to_speech_model: Optional[str] = None
    default_speech_to_text_model: Optional[str] = None
    # default_vision_model: Optional[str]
    default_embedding_model: Optional[str] = None
    default_tools_model: Optional[str] = None

    @classmethod
    async def get_instance(cls) -> "DefaultModels":
        """Always fetch fresh defaults from database (override parent caching behavior)"""
        result = await repo_query(
            "SELECT * FROM ONLY $record_id",
            {"record_id": ensure_record_id(cls.record_id)},
        )

        if result:
            if isinstance(result, list) and len(result) > 0:
                data = result[0]
            elif isinstance(result, dict):
                data = result
            else:
                data = {}
        else:
            data = {}

        # Create new instance with fresh data (bypass singleton cache)
        instance = object.__new__(cls)
        object.__setattr__(instance, "__dict__", {})
        super(RecordModel, instance).__init__(**data)
        return instance


class ProcessingFlags(RecordModel):
    """Global processing flag configuration — controls whether local resources
    (LLM, embeddings, STT, TTS) may be used. Persisted in SurrealDB as
    `open_notebook:processing_flags`; a single record with one boolean field."""

    record_id: ClassVar[str] = "open_notebook:processing_flags"
    allow_local_processing: bool = True
    # Fine-grained local fallback control per feature.
    # Maps feature name -> whether local fallback is allowed for that feature.
    # Features: chat, source_chat, transformation, podcast, social, flashcard,
    # search, training, tts, stt, embedding.
    # When a feature is not listed, falls back to allow_local_processing.
    local_fallback_by_feature: Dict[str, bool] = Field(default_factory=dict)
    # DeepSeek-web direct API credentials (session-cookie based, no browser needed).
    # Obtained by logging into chat.deepseek.com in a browser and copying:
    #   1. ds_session_id cookie value
    #   2. authorization Bearer token from request headers
    deepseek_ds_session_id: Optional[str] = None
    deepseek_authorization_token: Optional[str] = None
    # PC fallback URL for browser-use automation (x86 machine with Chromium).
    # When PoW solving fails locally, the phone delegates to the PC's API.
    deepseek_pc_url: Optional[str] = None
    # Google AI Mode (Gemini 4 Hydrogen) configuration.
    # URL of the local lightweight OpenAI-compatible wrapper (e.g. XD06/google-ai-mode).
    # Defaults to a public wrapper if available; can be overridden in Settings.
    google_ai_mode_url: Optional[str] = None
    # Lightpanda CDP server URL for Google AI Mode browser automation.
    # Lightpanda is a Zig-based headless browser (~123MB RAM vs Chrome's 2GB+)
    # that speaks CDP and Playwright can connect via connect_over_cdp().
    # Run: lightpanda serve --host 127.0.0.1 --port 9222
    lightpanda_cdp_url: Optional[str] = None
    # Gemini API key for direct access to Gemini 4 Hydrogen via
    # https://generativelanguage.googleapis.com/v1beta/openai/
    gemini_api_key: Optional[str] = None
    # Duck.ai configuration.
    # URL of the local lightweight OpenAI-compatible wrapper (e.g. pavnxet/duckai-api or amirkabiri/duckai).
    # Defaults to a public wrapper if available; can be overridden in Settings.
    duck_ai_url: Optional[str] = None
    # Groq API key (OpenAI-compatible: https://api.groq.com/openai/v1).
    groq_api_key: Optional[str] = None
    # NVIDIA NIM API key (OpenAI-compatible: https://integrate.api.nvidia.com/v1).
    nvidia_api_key: Optional[str] = None
    # OpenRouter API key (OpenAI-compatible: https://openrouter.ai/api/v1).
    openrouter_api_key: Optional[str] = None
    # Cloudflare Workers AI API key and account ID.
    # Base URL: https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/
    cloudflare_api_key: Optional[str] = None
    cloudflare_base_url: Optional[str] = None
    # Default Duck.ai model (one of: gpt-6-luna, claude-haiku-5.5, gpt-5.4-mini,
    # mistral-small-4, gpt-oss-120b, gemma-4-31b).
    duck_ai_default_model: Optional[str] = "gpt-6-luna"
    # Ollama local LLM configuration.
    # URL of the local Ollama server (default http://localhost:11434).
    ollama_url: Optional[str] = None
    # Default Ollama model (e.g. llama3.2:1b-instruct-q2_k, qwen3:8b, gemma3:12b).
    ollama_default_model: Optional[str] = "llama3.2:1b-instruct-q2_k"
    # Session-level cloud/local switching. Global setting by default with
    # per-session emergency override. When allow_local_processing is true,
    # sessions auto-switch to local models when internet is down; otherwise
    # the user is prompted before switching.
    session_cloud_local_switching: bool = True
    # Context compaction auto-trigger threshold (0.0-1.0). Auto-warning at
    # this level; auto-compaction at hard limit.
    session_auto_compaction_threshold: float = 0.7
    # Hard limit for auto-compaction (0.0-1.0). When context usage reaches
    # this level, compaction is triggered automatically.
    session_auto_compaction_hard_limit: float = 0.95
    # Days of inactivity before a high-priority session becomes eligible for
    # auto-compaction. High-priority sessions are barred from auto-compaction
    # during this window.
    session_high_priority_timeout_days: int = 30
    # Session lazy loading: auto-load from most recent chat location with
    # scroll to bottom on session open.
    session_lazy_load_enabled: bool = True
    # Context preprocessor per-group toggles (B6).
    # Unsupported/misc file types are force-enabled and cannot be disabled.
    preprocess_documents: bool = True
    preprocess_audio: bool = True
    preprocess_image: bool = True
    preprocess_video: bool = True
    preprocess_force_enabled: bool = True
    # Cloud file-processing offload (Finding 6). When enabled, heavy PDF/
    # table/layout extraction is offloaded to cloud services (VLM Run
    # Gateway, MinerU, hardparse) when online, saving CPU cycles and
    # transient RAM (~150MB+) on 3GB devices. Local pdftotext/tesseract
    # pipeline is preserved as the offline fallback — documents are never
    # unextractable.
    cloud_parse_enabled: bool = True
    # Which cloud provider to use: "vlm-run", "mineru", or "hardparse".
    # Defaults to "vlm-run" (no signup, per-IP free tier).
    cloud_parse_provider: Optional[str] = "vlm-run"
    # Sync configuration (userspace sync between PC and mobile).
    # Sync is opt-in, user-initiated, and uses client-side last-write-wins
    # with wall-clock timestamps for conflict resolution.
    sync_dir: Optional[str] = None
    # Path to the sync directory (git repo checked out on each device)
    sync_token: Optional[str] = None
    # Shared token for blob transfer authentication between devices
    sync_paired_devices: List[str] = []
    # List of paired device IDs (e.g. ["phone-abc123", "pc-def456"])
    sync_auto_sync: bool = False
    # Whether to auto-sync when a paired device is detected (default: false,
    # user must explicitly initiate sync)
    sync_userspace_only: bool = True
    # Only sync userspace data by default. Notebooks/sessions require
    # explicit user approval to be included in sync.
    sync_notebooks: bool = False
    # Whether to include notebooks in sync (requires user approval)
    sync_sessions: bool = False
    # Whether to include chat sessions in sync (requires user approval)
    sync_analytics_enabled: bool = False
    # Whether analytics/telemetry collection is enabled (user-configurable)
    sync_last_sync_at: Optional[datetime] = None
    # Timestamp of the last successful sync
    sync_conflict_resolution: str = "last_write_wins"
    # Conflict resolution strategy: "last_write_wins" (default) uses
    # wall-clock timestamps; "manual" prompts the user for each conflict
    # Generic provider configuration storage: {provider_id: {key: value}}.
    # Used for provider-specific settings not covered by dedicated fields above.
    provider_configs: Dict[str, Dict[str, Any]] = {}

    @classmethod
    async def get_instance(cls) -> "ProcessingFlags":
        """Always fetch fresh flags from database (override parent caching behavior)"""
        result = await repo_query(
            "SELECT * FROM ONLY $record_id",
            {"record_id": ensure_record_id(cls.record_id)},
        )

        if result:
            if isinstance(result, list) and len(result) > 0:
                data = result[0]
            elif isinstance(result, dict):
                data = result
            else:
                data = {}
        else:
            data = {}

        if data is None:
            data = {}

        # Create new instance with fresh data (bypass singleton cache)
        instance = object.__new__(cls)
        object.__setattr__(instance, "__dict__", {})
        super(RecordModel, instance).__init__(**data)
        return instance


class SessionState(RecordModel):
    """Hybrid session management (Option C): client session ID + server state.

    Tracks session metadata for browser/Playwright capture-based processing,
    including rate limit state per provider and whether local processing
    resources are available."""

    record_id: ClassVar[str] = "open_notebook:session_state"
    session_id: str = ""
    local_processing_enabled: bool = False
    cloud_processing_enabled: bool = True
    browser_session_active: bool = False
    last_refresh_at: Optional[str] = None
    rate_limits: Dict[str, Any] = {}
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    @classmethod
    async def get_instance(cls) -> "SessionState":
        """Always fetch fresh session state from database."""
        result = await repo_query(
            "SELECT * FROM ONLY $record_id",
            {"record_id": ensure_record_id(cls.record_id)},
        )

        if result:
            if isinstance(result, list) and len(result) > 0:
                data = result[0]
            elif isinstance(result, dict):
                data = result
            else:
                data = {}
        else:
            data = {}

        instance = object.__new__(cls)
        object.__setattr__(instance, "__dict__", {})
        super(RecordModel, instance).__init__(**data)
        return instance


class SyncConflict(RecordModel):
    """A sync conflict waiting for user resolution.

    Detected during import when a record exists on both sides, the
    `updated` timestamps differ, *and* the full record content differs.
    Both versions are stored so the user can pick a winner or merge.
    """

    record_id: ClassVar[str] = "open_notebook:sync_conflict"

    collection: str = ""
    db_record_id: str = ""
    local_updated: Optional[str] = None
    remote_updated: Optional[str] = None
    local_data: Dict[str, Any] = {}
    remote_data: Dict[str, Any] = {}
    resolved: bool = False
    resolution: Optional[str] = None  # "local" | "remote" | "merge"
    resolved_at: Optional[str] = None

    @classmethod
    async def get_instance(cls) -> "SyncConflict":
        """Fetch the conflict record (singleton)."""
        result = await repo_query(
            "SELECT * FROM ONLY $record_id",
            {"record_id": ensure_record_id(cls.record_id)},
        )
        if result:
            if isinstance(result, list) and len(result) > 0:
                data = result[0]
            elif isinstance(result, dict):
                data = result
            else:
                data = {}
        else:
            data = {}
        instance = object.__new__(cls)
        object.__setattr__(instance, "__dict__", {})
        super(RecordModel, instance).__init__(**data)
        return instance


class SyncOptOut(RecordModel):
    """Collections and record ids excluded from sync.

    Everything is synced by default; opt-out is the escape hatch for
    collections or individual records the operator wants to keep
    device-local.
    """

    record_id: ClassVar[str] = "open_notebook:sync_optout"

    collections: List[str] = []
    record_ids: List[str] = []

    @classmethod
    async def get_instance(cls) -> "SyncOptOut":
        """Fetch the opt-out record (singleton)."""
        result = await repo_query(
            "SELECT * FROM ONLY $record_id",
            {"record_id": ensure_record_id(cls.record_id)},
        )
        if result:
            if isinstance(result, list) and len(result) > 0:
                data = result[0]
            elif isinstance(result, dict):
                data = result
            else:
                data = {}
        else:
            data = {}
        instance = object.__new__(cls)
        object.__setattr__(instance, "__dict__", {})
        super(RecordModel, instance).__init__(**data)
        return instance


class ModelManager:
    def __init__(self):
        pass  # No caching needed

    async def get_model(self, model_id: str, **kwargs) -> Optional[ModelType]:
        """Get a model by ID. Esperanto will cache the actual model instance."""
        if not model_id:
            return None

        try:
            model: Model = await Model.get(model_id)
        except Exception:
            raise ConfigurationError(f"Model with ID {model_id} not found")

        if not model.type or model.type not in [
            "language",
            "embedding",
            "speech_to_text",
            "text_to_speech",
        ]:
            raise ConfigurationError(f"Invalid model type: {model.type}")

        # Build config from credential if linked, otherwise fall back to env vars
        config: dict = {}
        if model.credential:
            credential = await model.get_credential_obj()
            if credential:
                config = credential.to_esperanto_config()
                if model.provider != "anthropic_compatible":
                    await _revalidate_config_urls(config, model.provider)
                logger.debug(
                    f"Using credential '{credential.name}' for model {model.name}"
                )
            else:
                logger.warning(
                    f"Model {model.id} has credential {model.credential} but it could not be loaded. "
                    f"Falling back to env vars."
                )
                # Fall back to env var provisioning
                from open_notebook.ai.key_provider import provision_provider_keys

                await provision_provider_keys(model.provider)
        else:
            # No credential linked - use env var fallback
            from open_notebook.ai.key_provider import provision_provider_keys

            await provision_provider_keys(model.provider)

        if model.provider == "anthropic_compatible":
            provider, config = await resolve_anthropic_compatible_config(
                config, **kwargs
            )
        else:
            config.update(kwargs)
            # DB stores underscores but Esperanto expects hyphens.
            provider = model.provider.replace("_", "-")

        # Create model based on type (Esperanto will cache the instance)
        if model.type == "language":
            return AIFactory.create_language(
                model_name=model.name,
                provider=provider,
                config=config,
            )
        elif model.type == "embedding":
            return AIFactory.create_embedding(
                model_name=model.name,
                provider=provider,
                config=config,
            )
        elif model.type == "speech_to_text":
            return AIFactory.create_speech_to_text(
                model_name=model.name,
                provider=provider,
                config=config,
            )
        elif model.type == "text_to_speech":
            return AIFactory.create_text_to_speech(
                model_name=model.name,
                provider=provider,
                config=config,
            )
        else:
            raise ConfigurationError(f"Invalid model type: {model.type}")

    async def get_defaults(self) -> DefaultModels:
        """Get the default models configuration from database"""
        defaults = await DefaultModels.get_instance()
        if not defaults:
            raise RuntimeError("Failed to load default models configuration")
        return defaults

    async def get_speech_to_text(self, **kwargs) -> Optional[SpeechToTextModel]:
        """Get the default speech-to-text model"""
        defaults = await self.get_defaults()
        model_id = defaults.default_speech_to_text_model
        if not model_id:
            return None
        model = await self.get_model(model_id, **kwargs)
        assert model is None or isinstance(model, SpeechToTextModel), (
            f"Expected SpeechToTextModel but got {type(model)}"
        )
        return model

    async def get_text_to_speech(self, **kwargs) -> Optional[TextToSpeechModel]:
        """Get the default text-to-speech model"""
        defaults = await self.get_defaults()
        model_id = defaults.default_text_to_speech_model
        if not model_id:
            return None
        model = await self.get_model(model_id, **kwargs)
        assert model is None or isinstance(model, TextToSpeechModel), (
            f"Expected TextToSpeechModel but got {type(model)}"
        )
        return model

    async def get_embedding_model(self, **kwargs) -> Optional[EmbeddingModel]:
        """Get the default embedding model"""
        defaults = await self.get_defaults()
        model_id = defaults.default_embedding_model
        if not model_id:
            return None
        model = await self.get_model(model_id, **kwargs)
        assert model is None or isinstance(model, EmbeddingModel), (
            f"Expected EmbeddingModel but got {type(model)}"
        )
        return model

    async def get_default_model(self, model_type: str, **kwargs) -> Optional[ModelType]:
        """
        Get the default model for a specific type.

        Args:
            model_type: The type of model to retrieve (e.g., 'chat', 'embedding', etc.)
            **kwargs: Additional arguments to pass to the model constructor
        """
        defaults = await self.get_defaults()
        model_id = None

        if model_type == "chat":
            model_id = defaults.default_chat_model
        elif model_type == "transformation":
            model_id = (
                defaults.default_transformation_model or defaults.default_chat_model
            )
        elif model_type == "tools":
            model_id = defaults.default_tools_model or defaults.default_chat_model
        elif model_type == "embedding":
            model_id = defaults.default_embedding_model
        elif model_type == "text_to_speech":
            model_id = defaults.default_text_to_speech_model
        elif model_type == "speech_to_text":
            model_id = defaults.default_speech_to_text_model
        elif model_type == "large_context":
            model_id = defaults.large_context_model or defaults.default_chat_model

        if not model_id:
            logger.warning(
                f"No default model configured for type '{model_type}'. "
                f"Please go to Manage → Models and set a default model."
            )
            return None

        try:
            return await self.get_model(model_id, **kwargs)
        except (ValueError, ConfigurationError) as e:
            logger.error(
                f"Failed to load default model for type '{model_type}': {e}. "
                f"The configured model_id '{model_id}' may have been deleted or misconfigured. "
                f"Please go to Manage → Models and reconfigure the default model."
            )
            return None


model_manager = ModelManager()


class JobCheckpoint:
    """Per-job checkpoint for durable resume-on-reopen.

    Stored in SurrealDB as `job_checkpoint:<command_id>` records.
    The checkpoint payload is a JSON blob — opaque to the store, interpreted
    by the command itself — so any job type can record whatever progress
    makes sense for it (sources embedded, pages processed, etc.).

    Attempt counting lives here so a job interrupted by device restart is
    retried up to max_attempts (3) before being marked failed with a clear
    reason. Nothing is ever silently abandoned.

    Not a RecordModel subclass: each command id gets its own record, so the
    RecordModel singleton pattern does not apply. DB access goes through
    repo_upsert / repo_query directly.
    """

    def __init__(
        self,
        command_id: str,
        checkpoint: Optional[Dict[str, Any]] = None,
        attempt_count: int = 0,
        max_attempts: int = 3,
        last_attempt_at: Optional[str] = None,
        created_at: Optional[str] = None,
        updated_at: Optional[str] = None,
    ) -> None:
        self.command_id = command_id
        self.checkpoint = checkpoint or {}
        self.attempt_count = attempt_count
        self.max_attempts = max_attempts
        self.last_attempt_at = last_attempt_at
        self.created_at = created_at
        self.updated_at = updated_at

    @classmethod
    async def get_for_command(cls, command_id: str) -> Optional["JobCheckpoint"]:
        """Fetch the checkpoint for a specific command id."""
        try:
            _ckpt_id = (
                command_id[len("command:") :]
                if command_id.startswith("command:")
                else command_id
            )
            rows = await repo_query(
                "SELECT * FROM $id",
                {"id": ensure_record_id(f"job_checkpoint:{_ckpt_id}")},
            )
        except Exception:
            return None
        if not rows:
            return None
        data = rows[0]
        return cls(
            command_id=str(data.get("command_id", command_id)),
            checkpoint=data.get("checkpoint") or {},
            attempt_count=int(data.get("attempt_count") or 0),
            max_attempts=int(data.get("max_attempts") or 3),
            last_attempt_at=data.get("last_attempt_at"),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
        )

    @classmethod
    async def upsert_for_command(
        cls,
        command_id: str,
        checkpoint: Optional[Dict[str, Any]] = None,
        increment_attempt: bool = False,
    ) -> "JobCheckpoint":
        """Create or update the checkpoint for a command id.

        If increment_attempt is True, the attempt counter is bumped —
        callers use this when a job is re-dispatched after interruption.
        """
        existing = await cls.get_for_command(command_id)
        now = datetime.now(timezone.utc).isoformat()

        if existing is None:
            attempt_count = 1 if increment_attempt else 0
            last_attempt = now if increment_attempt else None
            data = {
                "command_id": command_id,
                "checkpoint": checkpoint or {},
                "attempt_count": attempt_count,
                "max_attempts": 3,
                "last_attempt_at": last_attempt,
                "created_at": now,
                "updated_at": now,
            }
        else:
            data = {
                "command_id": command_id,
                "checkpoint": checkpoint
                if checkpoint is not None
                else existing.checkpoint,
                "attempt_count": (existing.attempt_count + 1)
                if increment_attempt
                else existing.attempt_count,
                "max_attempts": existing.max_attempts,
                "last_attempt_at": now
                if increment_attempt
                else existing.last_attempt_at,
                "created_at": existing.created_at,
                "updated_at": now,
            }

        _ckpt_id = (
            command_id[len("command:") :]
            if command_id.startswith("command:")
            else command_id
        )
        await repo_upsert(
            "job_checkpoint",
            f"job_checkpoint:{_ckpt_id}",
            data,
            add_timestamp=True,
        )
        result = await cls.get_for_command(command_id)
        if result is None:
            # Should not happen after a successful upsert, but mypy needs it.
            ac = data.get("attempt_count")
            ma = data.get("max_attempts")
            return cls(
                command_id=command_id,
                checkpoint=cast(Dict[str, Any], data.get("checkpoint") or {}),
                attempt_count=int(ac) if isinstance(ac, int) else 0,
                max_attempts=int(ma) if isinstance(ma, int) else 3,
                last_attempt_at=cast(Optional[str], data.get("last_attempt_at")),
                created_at=cast(Optional[str], data.get("created_at")),
                updated_at=cast(Optional[str], data.get("updated_at")),
            )
        return result

    async def can_retry(self) -> bool:
        """True if the job has attempts remaining."""
        return self.attempt_count < self.max_attempts

    async def mark_exhausted(self) -> None:
        """Record that no attempts remain."""
        self.attempt_count += 1
        self.updated_at = datetime.now(timezone.utc).isoformat()
        _ckpt_id = (
            self.command_id[len("command:") :]
            if self.command_id.startswith("command:")
            else self.command_id
        )
        await repo_upsert(
            "job_checkpoint",
            f"job_checkpoint:{_ckpt_id}",
            {
                "command_id": self.command_id,
                "checkpoint": self.checkpoint,
                "attempt_count": self.attempt_count,
                "max_attempts": self.max_attempts,
                "last_attempt_at": self.last_attempt_at,
                "created_at": self.created_at,
                "updated_at": self.updated_at,
            },
            add_timestamp=True,
        )


class QuotaCounters:
    """Per-provider request counters with a unified cumulative budget.

    Stored in SurrealDB as a single record `open_notebook:quota_counters`.
    Each provider tracks its own `requests_used`, `limit`, and `reset_at`.
    The cumulative total across all providers is the "budget" — when it is
    exhausted, cloud processing falls back to local (if enabled) or a
    warning is shown.

    Default limit is 0 (unlimited) per provider; operators configure limits
    to avoid ToS on free tiers. Requests are the limiting factor, not tokens
    or minutes.
    """

    def __init__(
        self,
        providers: Optional[Dict[str, Dict[str, Any]]] = None,
        cumulative_used: int = 0,
        cumulative_limit: int = 0,
        updated_at: Optional[str] = None,
    ) -> None:
        self.providers = providers or {}
        self.cumulative_used = cumulative_used
        self.cumulative_limit = cumulative_limit
        self.updated_at = updated_at or datetime.now(timezone.utc).isoformat()

    @classmethod
    async def get_instance(cls) -> "QuotaCounters":
        """Fetch the quota counters record (singleton)."""
        try:
            rows = await repo_query(
                "SELECT * FROM ONLY $record_id",
                {"record_id": ensure_record_id("open_notebook:quota_counters")},
            )
        except Exception:
            return cls()
        if not rows:
            return cls()
        data = rows[0]
        return cls(
            providers=data.get("providers") or {},
            cumulative_used=int(data.get("cumulative_used") or 0),
            cumulative_limit=int(data.get("cumulative_limit") or 0),
            updated_at=data.get("updated_at"),
        )

    async def save(self) -> None:
        """Persist counters to SurrealDB."""
        data = {
            "providers": self.providers,
            "cumulative_used": self.cumulative_used,
            "cumulative_limit": self.cumulative_limit,
            "updated_at": self.updated_at,
        }
        await repo_upsert(
            "quota_counters",
            "open_notebook:quota_counters",
            data,
            add_timestamp=True,
        )

    def provider_remaining(self, provider: str) -> int:
        """Requests remaining for a provider before its limit is hit."""
        p = self.providers.get(provider, {})
        used = int(p.get("requests_used") or 0)
        limit = int(p.get("limit") or 0)
        if limit <= 0:
            return 10**9  # effectively unlimited
        return max(0, limit - used)

    def provider_exceeded(self, provider: str) -> bool:
        """True if the provider has hit its request limit."""
        return self.provider_remaining(provider) <= 0

    def cumulative_remaining(self) -> int:
        """Requests remaining across all providers before budget is hit."""
        if self.cumulative_limit <= 0:
            return 10**9
        return max(0, self.cumulative_limit - self.cumulative_used)

    def cumulative_exceeded(self) -> bool:
        """True if the cumulative budget is exhausted."""
        return self.cumulative_remaining() <= 0

    def increment(self, provider: str, count: int = 1) -> None:
        """Record `count` requests for a provider."""
        now = datetime.now(timezone.utc).isoformat()
        p = self.providers.get(provider, {})
        used = int(p.get("requests_used") or 0) + count
        p["requests_used"] = used
        p["last_used_at"] = now
        self.providers[provider] = p
        self.cumulative_used += count
        self.updated_at = now

    def can_make_cloud_request(self, provider: str) -> bool:
        """True if a cloud request to `provider` is within quota."""
        return not self.provider_exceeded(provider) and not self.cumulative_exceeded()

    def set_limit(
        self, provider: str, limit: int, reset_at: Optional[str] = None
    ) -> None:
        """Set the request limit for a provider."""
        now = datetime.now(timezone.utc).isoformat()
        p = self.providers.get(provider, {})
        p["limit"] = limit
        p["reset_at"] = reset_at or now
        self.providers[provider] = p
        self.cumulative_limit = sum(
            int(v.get("limit") or 0) for v in self.providers.values()
        )
        self.updated_at = now
