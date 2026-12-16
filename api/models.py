from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# Notebook models
class NotebookCreate(BaseModel):
    name: str = Field(..., description="Name of the notebook")
    description: str = Field(default="", description="Description of the notebook")
    field: Optional[str] = Field(
        None,
        description="Field of study: art|music|biology|astronomy|geography|general|cultural|custom|unused",
    )
    expected_completion_duration: Optional[int] = Field(
        None, description="Expected completion duration in days"
    )
    curated: Optional[bool] = Field(
        None,
        description="True = ON++ dynamic course, False = custom freeform course",
    )
    fsrs_desired_retention: Optional[float] = Field(
        None, description="Per-notebook FSRS desired retention (None = inherit global)"
    )
    fsrs_new_cards_per_day: Optional[int] = Field(
        None, description="Per-notebook new cards per day cap (None = inherit global)"
    )
    cards_per_source_min: Optional[int] = Field(
        None, description="Minimum flashcards to generate per source (None = inherit global default 20)"
    )
    cards_per_source_max: Optional[int] = Field(
        None, description="Maximum flashcards to generate per source (None = inherit global default 50)"
    )


class NotebookUpdate(BaseModel):
    name: Optional[str] = Field(None, description="Name of the notebook")
    description: Optional[str] = Field(None, description="Description of the notebook")
    archived: Optional[bool] = Field(
        None, description="Whether the notebook is archived"
    )
    field: Optional[str] = Field(
        None,
        description="Field of study: art|music|biology|astronomy|geography|general|cultural|custom|unused",
    )
    expected_completion_duration: Optional[int] = Field(
        None, description="Expected completion duration in days"
    )
    curated: Optional[bool] = Field(
        None,
        description="True = ON++ dynamic course, False = custom freeform course",
    )
    status: Optional[Literal["draft", "active", "locked"]] = Field(
        None,
        description="Notebook lifecycle: draft=setup, active=normal, locked=course locked",
    )
    fsrs_desired_retention: Optional[float] = Field(
        None, description="Per-notebook FSRS desired retention (None = inherit global)"
    )
    fsrs_new_cards_per_day: Optional[int] = Field(
        None, description="Per-notebook new cards per day cap (None = inherit global)"
    )
    cards_per_source_min: Optional[int] = Field(
        None, description="Minimum flashcards to generate per source (None = inherit global default 20)"
    )
    cards_per_source_max: Optional[int] = Field(
        None, description="Maximum flashcards to generate per source (None = inherit global default 50)"
    )


class NotebookResponse(BaseModel):
    id: str
    name: str
    description: str
    archived: bool
    created: str
    updated: str
    source_count: int
    note_count: int
    flashcard_count: int
    due_count: int
    field: Optional[str] = None
    expected_completion_duration: Optional[int] = None
    curated: Optional[bool] = None
    status: Optional[str] = None
    fsrs_desired_retention: Optional[float] = None
    fsrs_new_cards_per_day: Optional[int] = None
    cards_per_source_min: Optional[int] = None
    cards_per_source_max: Optional[int] = None


class RecentlyViewedResponse(BaseModel):
    type: Literal["notebook", "source"]
    id: str
    title: str
    last_viewed_at: str


# Search models
class NotebookScopeMixin(BaseModel):
    """Optional notebook scope shared by Search and Ask requests (#574, #87).

    Both `notebook_id` (single, the shape #574 proposed and existing clients
    already send) and `notebook_ids` (several) are accepted; `scope_notebook_ids`
    merges them. An empty scope means the whole knowledge base.
    """

    notebook_id: Optional[str] = Field(
        None, description="Restrict results to a single notebook"
    )
    notebook_ids: Optional[List[str]] = Field(
        None,
        max_length=50,
        description="Restrict results to these notebooks (omit or empty for all)",
    )

    @property
    def scope_notebook_ids(self) -> List[str]:
        # Keep empty strings so validation rejects them instead of silently
        # widening the scope to the whole knowledge base.
        merged: List[str] = []
        for nb_id in [self.notebook_id, *(self.notebook_ids or [])]:
            if nb_id is not None and nb_id not in merged:
                merged.append(nb_id)
        return merged


class SearchRequest(NotebookScopeMixin):
    query: str = Field(..., description="Search query")
    type: Literal["text", "vector", "hybrid"] = Field(
        "hybrid", description="Search type: text, vector, or hybrid"
    )
    mode: Literal["hybrid", "vector", "text"] = Field(
        "hybrid", description="Search mode: hybrid (RRF), vector, or text (FTS only)"
    )
    limit: int = Field(20, description="Maximum number of results", ge=1, le=100)
    search_sources: bool = Field(True, description="Include sources in search")
    search_notes: bool = Field(True, description="Include notes in search")
    minimum_score: float = Field(
        0.62, description="Minimum cosine similarity for vector search", ge=0, le=1
    )


class SearchResponse(BaseModel):
    results: List[Dict[str, Any]] = Field(..., description="Search results")
    total_count: int = Field(..., description="Total number of results")
    search_type: str = Field(..., description="Type of search performed")


class AskRequest(NotebookScopeMixin):
    question: str = Field(..., description="Question to ask the knowledge base")
    strategy_model: str = Field(..., description="Model ID for query strategy")
    answer_model: str = Field(..., description="Model ID for individual answers")
    final_answer_model: str = Field(..., description="Model ID for final answer")
    allow_general_knowledge: bool = Field(
        False,
        description="Allow general knowledge fallback when sources don't cover the question",
    )
    stream: bool = Field(
        True, description="Stream the response via SSE (true) or return JSON (false)"
    )
    session_id: Optional[str] = Field(
        None, description="Session ID for topic drift tracking"
    )


class AskResponse(BaseModel):
    answer: str = Field(..., description="Final answer from the knowledge base")
    question: str = Field(..., description="Original question")
    grounded: bool = Field(
        True, description="Whether the answer is grounded in sources"
    )
    mode: str = Field("rag", description="Answering mode: rag or extractive_fallback")
    model: str | None = Field(None, description="Model used for the answer")
    provider: str | None = Field(None, description="Provider used for the answer")
    tokens_used: dict | None = Field(
        None, description="Token usage {prompt, completion}"
    )
    citations: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Structured citations with coordinates and verification",
    )


# Models API models
class ModelCreate(BaseModel):
    name: str = Field(..., description="Model name (e.g., gpt-5-mini, claude, gemini)")
    provider: str = Field(
        ..., description="Provider name (e.g., openai, anthropic, gemini)"
    )
    type: str = Field(
        ...,
        description="Model type (language, embedding, text_to_speech, speech_to_text)",
    )
    credential: Optional[str] = Field(
        None, description="Credential ID to link this model to"
    )


class ModelResponse(BaseModel):
    id: str
    name: str
    provider: str
    type: str
    credential: Optional[str] = None
    created: str
    updated: str


class DefaultModelsResponse(BaseModel):
    default_chat_model: Optional[str] = None
    default_transformation_model: Optional[str] = None
    large_context_model: Optional[str] = None
    default_text_to_speech_model: Optional[str] = None
    default_speech_to_text_model: Optional[str] = None
    default_embedding_model: Optional[str] = None
    default_tools_model: Optional[str] = None


class ProviderAvailabilityResponse(BaseModel):
    available: List[str] = Field(..., description="List of available providers")
    unavailable: List[str] = Field(..., description="List of unavailable providers")
    supported_types: Dict[str, List[str]] = Field(
        ..., description="Provider to supported model types mapping"
    )


# Transformations API models
class TransformationCreate(BaseModel):
    name: str = Field(..., description="Transformation name")
    title: str = Field(..., description="Display title for the transformation")
    description: str = Field(
        ..., description="Description of what this transformation does"
    )
    prompt: str = Field(..., description="The transformation prompt")
    apply_default: bool = Field(
        False, description="Whether to apply this transformation by default"
    )
    model_id: Optional[str] = Field(
        None, description="Model ID to use by default for this transformation"
    )


class TransformationUpdate(BaseModel):
    name: Optional[str] = Field(None, description="Transformation name")
    title: Optional[str] = Field(
        None, description="Display title for the transformation"
    )
    description: Optional[str] = Field(
        None, description="Description of what this transformation does"
    )
    prompt: Optional[str] = Field(None, description="The transformation prompt")
    apply_default: Optional[bool] = Field(
        None, description="Whether to apply this transformation by default"
    )
    model_id: Optional[str] = Field(
        None, description="Model ID to use by default for this transformation"
    )


class TransformationResponse(BaseModel):
    id: str
    name: str
    title: str
    description: str
    prompt: str
    apply_default: bool
    model_id: Optional[str] = None
    created: str
    updated: str


class TransformationExecuteRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    transformation_id: str = Field(
        ..., description="ID of the transformation to execute"
    )
    input_text: str = Field(..., description="Text to transform")
    model_id: Optional[str] = Field(
        None, description="Model ID to use for this transformation run"
    )
    artifact_tier: Optional[str] = Field(
        "auto",
        description="Artifact tier: raw | dense_facts | hierarchical_summary | auto",
    )
    source_id: Optional[str] = Field(
        None, description="Source ID for loading multi-resolution artifacts"
    )


class TransformationExecuteResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    output: str = Field(..., description="Transformed text")
    transformation_id: str = Field(..., description="ID of the transformation used")
    model_id: Optional[str] = Field(None, description="Model ID used")
    model_tier: str = Field("local", description="Model tier: cloud|cloud_free|local")
    is_sandbox: bool = Field(False, description="Whether this was a sandbox run")
    cached: bool = Field(False, description="Whether result was served from cache")
    map_reduce_used: bool = Field(
        False, description="Whether Map-Reduce was triggered (70% context window)"
    )
    citations: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Structured citations with coordinates",
    )
    # Regulated pipeline metadata
    provider_used: Optional[str] = Field(
        None, description="Provider used for this run"
    )
    artifact_tier_used: Optional[str] = Field(
        None, description="Artifact tier used (raw | dense_facts | hierarchical_summary | auto)"
    )
    latency_ms: Optional[int] = Field(
        None, description="Latency in milliseconds"
    )
    input_chars: Optional[int] = Field(
        None, description="Character count of input"
    )
    output_chars: Optional[int] = Field(
        None, description="Character count of output"
    )
    reasoning: Optional[str] = Field(
        None, description="Reasoning/thinking content (collapsible in UI)"
    )


class TransformationTestingGroundRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    transformation_id: str = Field(..., description="ID of the transformation to test")
    input_text: Optional[str] = Field(None, description="Text to transform (required if no source_id)")
    source_id: Optional[str] = Field(None, description="Source ID to extract text from")
    prompt_override: Optional[str] = Field(None, description="Inline prompt override for testing")
    model_id: Optional[str] = Field(None, description="Model ID to use for this run")
    artifact_tier: Optional[str] = Field(
        "auto",
        description="Artifact tier: raw | dense_facts | hierarchical_summary | auto",
    )


class TransformationTestingGroundResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    output: str = Field(..., description="Transformed text")
    transformation_id: str = Field(..., description="ID of the transformation used")
    model_id: Optional[str] = Field(None, description="Model ID used")
    prompt_used: str = Field(..., description="The actual prompt sent to the model")
    token_count: int = Field(0, description="Estimated token count of output")
    estimated_cost: float = Field(0.0, description="Estimated cost in USD")
    input_chars: int = Field(0, description="Character count of input")
    output_chars: int = Field(0, description="Character count of output")
    is_sandbox: bool = Field(True, description="Whether this was a sandbox run")
    cached: bool = Field(False, description="Whether result was served from cache")
    # Regulated pipeline metadata
    provider_used: Optional[str] = Field(
        None, description="Provider used for this run"
    )
    artifact_tier_used: Optional[str] = Field(
        None, description="Artifact tier used"
    )
    latency_ms: Optional[int] = Field(
        None, description="Latency in milliseconds"
    )
    reasoning: Optional[str] = Field(
        None, description="Reasoning/thinking content (collapsible in UI)"
    )


class TransformationRunResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: str
    template_id: Optional[str]
    input_hash: str
    model_tier: str
    model: Optional[str]
    status: str
    input_chunk_ids: List[str]
    output_source_id: Optional[str]
    error_message: Optional[str]
    created_at: Optional[str]
    completed_at: Optional[str]
    is_sandbox: bool
    # Regulated pipeline fields
    provider_used: Optional[str] = None
    artifact_tier_used: Optional[str] = None
    reasoning_content: Optional[str] = None
    latency_ms: Optional[int] = None
    input_chars: Optional[int] = None
    output_chars: Optional[int] = None
    step_outputs: List[Dict[str, Any]] = Field(default_factory=list)


# Chain execution models
class ChainStepRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    transformation_id: str = Field(
        ..., description="ID of the transformation in this chain step"
    )
    artifact_tier: Optional[str] = Field(
        "auto",
        description="Artifact tier: raw | dense_facts | hierarchical_summary | auto",
    )
    model_id: Optional[str] = Field(
        None, description="Model ID override for this step"
    )
    prompt_override: Optional[str] = Field(
        None, description="Inline prompt override for this step"
    )


class TransformationChainRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    chain: List[ChainStepRequest] = Field(
        ..., description="Ordered list of transformation steps (A → B → C)"
    )
    source_id: Optional[str] = Field(
        None, description="Source ID for loading multi-resolution artifacts"
    )
    model_tier: str = Field(
        "local", description="Default model tier: cloud|cloud_free|local"
    )


class TransformationChainResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    final_output: str = Field(..., description="Final output of the last chain step")
    step_outputs: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Per-step results with provider, tier, latency, and output"
    )
    total_latency_ms: int = Field(0, description="Total latency in milliseconds")
    source_id: Optional[str] = Field(None, description="Source ID used")
    steps_completed: int = Field(0, description="Number of steps completed")
    total_steps: int = Field(0, description="Total number of steps")


# Default Prompt API models
class DefaultPromptResponse(BaseModel):
    transformation_instructions: str = Field(
        ..., description="Default transformation instructions"
    )


class DefaultPromptUpdate(BaseModel):
    transformation_instructions: str = Field(
        ..., description="Default transformation instructions"
    )


# Notes API models
class NoteCreate(BaseModel):
    title: Optional[str] = Field(None, description="Note title")
    content: str = Field(..., description="Note content")
    note_type: Optional[str] = Field("human", description="Type of note (human, ai)")
    notebook_id: Optional[str] = Field(
        None, description="Notebook ID to add the note to"
    )


class NoteUpdate(BaseModel):
    title: Optional[str] = Field(None, description="Note title")
    content: Optional[str] = Field(None, description="Note content")
    note_type: Optional[str] = Field(None, description="Type of note (human, ai)")


class NoteResponse(BaseModel):
    id: str
    title: Optional[str]
    content: Optional[str]
    note_type: Optional[str]
    created: str
    updated: str
    command_id: Optional[str] = None


# Embedding API models
class EmbedRequest(BaseModel):
    item_id: str = Field(..., description="ID of the item to embed")
    item_type: str = Field(..., description="Type of item (source, note)")
    async_processing: bool = Field(
        False, description="Process asynchronously in background"
    )


class EmbedResponse(BaseModel):
    success: bool = Field(..., description="Whether embedding was successful")
    message: str = Field(..., description="Result message")
    item_id: str = Field(..., description="ID of the item that was embedded")
    item_type: str = Field(..., description="Type of item that was embedded")
    command_id: Optional[str] = Field(
        None, description="Command ID for async processing"
    )


# Rebuild request/response models
class RebuildRequest(BaseModel):
    mode: Literal["existing", "all"] = Field(
        ...,
        description="Rebuild mode: 'existing' only re-embeds items with embeddings, 'all' embeds everything",
    )
    include_sources: bool = Field(True, description="Include sources in rebuild")
    include_notes: bool = Field(True, description="Include notes in rebuild")
    include_insights: bool = Field(True, description="Include insights in rebuild")


class RebuildResponse(BaseModel):
    command_id: str = Field(..., description="Command ID to track progress")
    total_items: int = Field(..., description="Estimated number of items to process")
    message: str = Field(..., description="Status message")


class RebuildProgress(BaseModel):
    processed: int = Field(..., description="Number of items processed")
    total: int = Field(..., description="Total items to process")
    percentage: float = Field(..., description="Progress percentage")


class RebuildStats(BaseModel):
    sources: int = Field(0, description="Sources processed")
    notes: int = Field(0, description="Notes processed")
    insights: int = Field(0, description="Insights processed")
    failed: int = Field(0, description="Failed items")


class RebuildStatusResponse(BaseModel):
    command_id: str = Field(..., description="Command ID")
    status: str = Field(..., description="Status: queued, running, completed, failed")
    progress: Optional[RebuildProgress] = None
    stats: Optional[RebuildStats] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    error_message: Optional[str] = None


# Settings API models
class SettingsResponse(BaseModel):
    default_content_processing_engine_doc: Optional[str] = None
    default_content_processing_engine_url: Optional[str] = None
    default_embedding_option: Optional[str] = None
    auto_delete_files: Optional[str] = None
    docling_ocr: Optional[bool] = None
    docling_formulas: Optional[bool] = None
    docling_vision: Optional[bool] = None
    youtube_preferred_languages: Optional[List[str]] = None
    allow_local_processing: Optional[bool] = None
    deepseek_ds_session_id: Optional[str] = None
    deepseek_authorization_token: Optional[str] = None
    deepseek_pc_url: Optional[str] = None
    google_ai_mode_url: Optional[str] = None
    lightpanda_cdp_url: Optional[str] = None
    gemini_api_key: Optional[str] = None
    duck_ai_url: Optional[str] = None
    duck_ai_default_model: Optional[str] = None
    ollama_base_url: Optional[str] = None
    # Session-level cloud/local switching.
    session_cloud_local_switching: Optional[bool] = None
    # Context compaction auto-trigger threshold (0.0-1.0).
    session_auto_compaction_threshold: Optional[float] = None
    # Hard limit for auto-compaction (0.0-1.0).
    session_auto_compaction_hard_limit: Optional[float] = None
    # Days before high-priority sessions become eligible for auto-compaction.
    session_high_priority_timeout_days: Optional[int] = None
    # Session lazy loading enabled.
    session_lazy_load_enabled: Optional[bool] = None
    # ── 1. Providers & Routing (runtime overrides) ──
    fallback_chain: Optional[List[str]] = None
    provider_rpm_limits: Optional[Dict[str, int]] = None
    # ── 2. Context & Preprocessing (runtime overrides) ──
    deepseek_max_single_turn_chars: Optional[int] = None
    ack_chunk_chars: Optional[int] = None
    rolling_history_turns: Optional[int] = None
    default_artifact_tier: Optional[str] = None
    # ── 3. Learning & Generation Pipelines (runtime overrides) ──
    fsrs_desired_retention: Optional[float] = None
    fsrs_new_cards_per_day: Optional[int] = None
    fsrs_leech_threshold: Optional[int] = None
    storytelling_diversion_budget_max: Optional[int] = None
    style_scorer_llm_weight: Optional[float] = None
    podcast_tts_priority: Optional[List[str]] = None
    # ── 4. Ingestion, Sync & System (runtime overrides) ──
    source_staleness_threshold_hours: Optional[int] = None
    inbox_auto_sync_enabled: Optional[bool] = None
    # ── 5. Processing Mode (cloud-local switch) ──
    processing_mode: Optional[str] = None
    tier_1_order: Optional[List[str]] = None
    tier_2_enabled: Optional[bool] = None
    tier_3_enabled: Optional[bool] = None
    prefer_api_key_providers: Optional[bool] = None
    cloud_retry_interval_seconds: Optional[int] = None
    cloud_retry_max_minutes: Optional[int] = None
    vault_retention_days: Optional[int] = None
    # ── Secret configuration flags (frontend knows if a secret is saved) ──
    deepseek_authorization_token_configured: Optional[bool] = None
    deepseek_ds_session_id_configured: Optional[bool] = None
    gemini_api_key_configured: Optional[bool] = None


class SessionStatusResponse(BaseModel):
    session_id: Optional[str] = None
    local_processing_enabled: Optional[bool] = None
    cloud_processing_enabled: Optional[bool] = None
    browser_session_active: Optional[bool] = None
    last_refresh_at: Optional[str] = None
    rate_limits: Optional[dict] = None
    allow_local_processing: Optional[bool] = None


class SettingsUpdate(BaseModel):
    default_content_processing_engine_doc: Optional[str] = None
    default_content_processing_engine_url: Optional[str] = None
    default_embedding_option: Optional[str] = None
    auto_delete_files: Optional[str] = None
    docling_ocr: Optional[bool] = None
    docling_formulas: Optional[bool] = None
    docling_vision: Optional[bool] = None
    youtube_preferred_languages: Optional[List[str]] = None
    allow_local_processing: Optional[bool] = None
    deepseek_ds_session_id: Optional[str] = None
    deepseek_authorization_token: Optional[str] = None
    deepseek_pc_url: Optional[str] = None
    google_ai_mode_url: Optional[str] = None
    lightpanda_cdp_url: Optional[str] = None
    gemini_api_key: Optional[str] = None
    duck_ai_url: Optional[str] = None
    duck_ai_default_model: Optional[str] = None
    ollama_base_url: Optional[str] = None
    # Session-level cloud/local switching.
    session_cloud_local_switching: Optional[bool] = None
    # Context compaction auto-trigger threshold (0.0-1.0).
    session_auto_compaction_threshold: Optional[float] = None
    # Hard limit for auto-compaction (0.0-1.0).
    session_auto_compaction_hard_limit: Optional[float] = None
    # Days before high-priority sessions become eligible for auto-compaction.
    session_high_priority_timeout_days: Optional[int] = None
    # Session lazy loading enabled.
    session_lazy_load_enabled: Optional[bool] = None
    # ── 1. Providers & Routing (runtime overrides) ──
    fallback_chain: Optional[List[str]] = None
    provider_rpm_limits: Optional[Dict[str, int]] = None
    # ── 2. Context & Preprocessing (runtime overrides) ──
    deepseek_max_single_turn_chars: Optional[int] = None
    ack_chunk_chars: Optional[int] = None
    rolling_history_turns: Optional[int] = None
    default_artifact_tier: Optional[str] = None
    # ── 3. Learning & Generation Pipelines (runtime overrides) ──
    fsrs_desired_retention: Optional[float] = None
    fsrs_new_cards_per_day: Optional[int] = None
    fsrs_leech_threshold: Optional[int] = None
    storytelling_diversion_budget_max: Optional[int] = None
    style_scorer_llm_weight: Optional[float] = None
    podcast_tts_priority: Optional[List[str]] = None
    # ── 4. Ingestion, Sync & System (runtime overrides) ──
    source_staleness_threshold_hours: Optional[int] = None
    inbox_auto_sync_enabled: Optional[bool] = None
    # ── 5. Processing Mode (cloud-local switch) ──
    processing_mode: Optional[str] = None
    tier_1_order: Optional[List[str]] = None
    tier_2_enabled: Optional[bool] = None
    tier_3_enabled: Optional[bool] = None
    prefer_api_key_providers: Optional[bool] = None
    cloud_retry_interval_seconds: Optional[int] = None
    cloud_retry_max_minutes: Optional[int] = None
    vault_retention_days: Optional[int] = None


# Sources API models
class AssetModel(BaseModel):
    # file_path is the path on *this* device, or None when the bytes have
    # not arrived yet. sha256 and filename are what identify the content
    # across devices: the path is derived from the hash and is meaningless
    # anywhere else, while the filename is the one the user recognises -
    # blobs are stored under their hash, so without it a download would
    # be offered as "a3f9....pdf".
    file_path: Optional[str] = None
    url: Optional[str] = None
    sha256: Optional[str] = None
    filename: Optional[str] = None
    size: Optional[int] = None


class SourceCreate(BaseModel):
    # Backward compatibility: support old single notebook_id
    notebook_id: Optional[str] = Field(
        None, description="Notebook ID to add the source to (deprecated, use notebooks)"
    )
    # New multi-notebook support
    notebooks: Optional[List[str]] = Field(
        None,
        max_length=50,
        description="List of notebook IDs to add the source to (max 50)",
    )
    # Required fields
    type: str = Field(..., description="Source type: link, upload, or text")
    url: Optional[str] = Field(None, description="URL for link type")
    file_path: Optional[str] = Field(None, description="File path for upload type")
    content: Optional[str] = Field(None, description="Text content for text type")
    title: Optional[str] = Field(None, description="Source title")
    language: Optional[str] = Field(
        None,
        max_length=8,
        description=(
            "Language of the content, as a two-letter code (en, zh, ja, ta). "
            "Set it for media: the speech model cannot be trusted to detect the "
            "language of a short clip, and a declared language also selects the "
            "model tier - Mandarin is wrong on the small model and exact on the "
            "large one."
        ),
    )
    transformations: Optional[List[str]] = Field(
        default_factory=list,
        max_length=50,
        description="Transformation IDs to apply (max 50)",
    )
    embed: bool = Field(False, description="Whether to embed content for vector search")
    delete_source: bool = Field(
        False, description="Whether to delete uploaded file after processing"
    )
    # New async processing support
    async_processing: bool = Field(
        False, description="Whether to process source asynchronously"
    )
    # Optional topic tags applied at creation time
    topics: Optional[List[str]] = Field(
        None,
        max_length=50,
        description="Topic tags to set on the source (max 50)",
    )
    extract_frames: bool = Field(
        False, description="Whether to OCR keyframes for video sources"
    )

    @model_validator(mode="after")
    def validate_notebook_fields(self):
        # Ensure only one of notebook_id or notebooks is provided
        if self.notebook_id is not None and self.notebooks is not None:
            raise ValueError(
                "Cannot specify both 'notebook_id' and 'notebooks'. Use 'notebooks' for multi-notebook support."
            )

        # Convert single notebook_id to notebooks array for internal processing
        if self.notebook_id is not None:
            self.notebooks = [self.notebook_id]
            # Keep notebook_id for backward compatibility in response

        # Set empty array if no notebooks specified (allow sources without notebooks)
        if self.notebooks is None:
            self.notebooks = []

        return self


class SourceUpdate(BaseModel):
    title: Optional[str] = Field(None, description="Source title")
    topics: Optional[List[str]] = Field(None, description="Source topics")
    language: Optional[str] = Field(
        None,
        description="Source language (two-letter code, e.g. 'en', 'zh', 'ja', 'ta'). "
        "Used when re-processing media after correcting Whisper auto-detection.",
    )


class SourceResponse(BaseModel):
    id: str
    title: Optional[str]
    topics: Optional[List[str]]
    asset: Optional[AssetModel]
    full_text: Optional[str]
    embedded: bool
    embedded_chunks: int
    file_available: Optional[bool] = None
    # Provenance, as last written into the sync manifest by whichever
    # device exported most recently. `origin` is "file", "link" or
    # "text"; `bytes_held_by` names the device that actually has the
    # file. None when the entry has never been exported.
    origin: Optional[str] = None
    exported_by: Optional[str] = None
    bytes_held_by: Optional[str] = None
    created: str
    updated: str
    # New fields for async processing
    command_id: Optional[str] = None
    status: Optional[str] = None
    processing_info: Optional[Dict] = None
    # Extraction observability (Week 5 Day 5 / Week 6 Day 1)
    warnings: Optional[List[str]] = Field(
        default_factory=list,
        description="Extraction warnings (partial timeouts, low confidence, etc.)",
    )
    timed_out_pages: Optional[List[int]] = Field(
        default_factory=list,
        description="Page/segment indices that timed out during extraction",
    )
    # Notebook associations
    notebooks: Optional[List[str]] = None
    # Extraction observability (Week 6 Day 1)
    page_type: Optional[str] = Field(
        None, description="Page type: article | forum | product | collection | listing | documentation | service"
    )
    extraction_quality: Optional[float] = Field(
        None, description="Extraction quality score 0.0-1.0 from rs-trafilatura"
    )
    classification_confidence: Optional[float] = Field(
        None, description="Page-type classification confidence 0.0-1.0"
    )
    # Phase 1 extraction observability
    extraction_method: Optional[str] = Field(
        None, description="Extraction method used for this source"
    )
    raw_char_count: Optional[int] = Field(
        None, description="Raw character count of extracted text"
    )
    extraction_warnings: Optional[List[str]] = Field(
        default_factory=list,
        description="Extraction warnings (partial timeouts, low confidence, etc.)",
    )
    artifacts: Optional[Dict[str, Any]] = Field(
        None, description="Multi-resolution artifacts and AV-extract data"
    )


class SourceListResponse(BaseModel):
    id: str
    title: Optional[str]
    topics: Optional[List[str]]
    asset: Optional[AssetModel]
    embedded: bool  # Boolean flag indicating if source has embeddings
    embedded_chunks: int  # Number of embedded chunks
    insights_count: int
    created: str
    updated: str
    file_available: Optional[bool] = None
    # Provenance, as last written into the sync manifest by whichever
    # device exported most recently. `origin` is "file", "link" or
    # "text"; `bytes_held_by` names the device that actually has the
    # file. None when the entry has never been exported.
    origin: Optional[str] = None
    exported_by: Optional[str] = None
    bytes_held_by: Optional[str] = None
    # Status fields for async processing
    command_id: Optional[str] = None
    status: Optional[str] = None
    processing_info: Optional[Dict[str, Any]] = None
    # Extraction observability (Week 5 Day 5 / Week 6 Day 1)
    warnings: Optional[List[str]] = Field(
        default_factory=list,
        description="Extraction warnings (partial timeouts, low confidence, etc.)",
    )
    timed_out_pages: Optional[List[int]] = Field(
        default_factory=list,
        description="Page/segment indices that timed out during extraction",
    )
    # Extraction observability (Week 6 Day 1)
    page_type: Optional[str] = Field(
        None, description="Page type: article | forum | product | collection | listing | documentation | service"
    )
    extraction_quality: Optional[float] = Field(
        None, description="Extraction quality score 0.0-1.0 from rs-trafilatura"
    )
    classification_confidence: Optional[float] = Field(
        None, description="Page-type classification confidence 0.0-1.0"
    )
    # Phase 1 extraction observability
    extraction_method: Optional[str] = Field(
        None, description="Extraction method used for this source"
    )
    raw_char_count: Optional[int] = Field(
        None, description="Raw character count of extracted text"
    )
    extraction_warnings: Optional[List[str]] = Field(
        default_factory=list,
        description="Extraction warnings (partial timeouts, low confidence, etc.)",
    )


# Insights API models
class SourceInsightResponse(BaseModel):
    id: str
    source_id: str
    insight_type: str
    content: str
    # Optional: insights created before migration 19 have no timestamps,
    # and the API must return null for them (never the string "None").
    created: Optional[str] = None
    updated: Optional[str] = None
    # Provider telemetry (migration 3).
    provider_used: Optional[str] = None
    latency_ms: Optional[int] = None


class InsightCreationResponse(BaseModel):
    """Response for async insight creation."""

    status: Literal["pending"] = "pending"
    message: str = "Insight generation started"
    source_id: str
    transformation_id: str
    command_id: Optional[str] = None


class SaveAsNoteRequest(BaseModel):
    notebook_id: Optional[str] = Field(None, description="Notebook ID to add note to")


class CreateSourceInsightRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    transformation_id: str = Field(..., description="ID of transformation to apply")
    model_id: Optional[str] = Field(
        None, description="Model ID (uses default if not provided)"
    )


# Source status response
class SourceStatusResponse(BaseModel):
    status: Optional[str] = Field(None, description="Processing status")
    message: str = Field(..., description="Descriptive message about the status")
    processing_info: Optional[Dict[str, Any]] = Field(
        None, description="Detailed processing information"
    )
    command_id: Optional[str] = Field(None, description="Command ID if available")


# Site crawling API models (ADR-008)
class SiteCreate(BaseModel):
    url: str = Field(..., description="Seed URL the crawl starts from")
    name: Optional[str] = Field(None, description="Display name for the site")
    restrict_to_origin: bool = Field(
        True, description="Only crawl pages on the seed origin"
    )
    follow_sitemap: bool = Field(True, description="Seed the crawl from /sitemap.xml")
    respect_robots_txt: bool = Field(
        True, description="Honor robots.txt disallow rules"
    )
    max_pages: int = Field(50, ge=1, le=1000, description="Max pages per crawl")
    user_agent: Optional[str] = Field(None, description="User-Agent for the crawl")


class SiteUpdate(BaseModel):
    name: Optional[str] = Field(None, description="Display name for the site")
    restrict_to_origin: Optional[bool] = Field(
        None, description="Only crawl pages on the seed origin"
    )
    follow_sitemap: Optional[bool] = Field(
        None, description="Seed the crawl from /sitemap.xml"
    )
    respect_robots_txt: Optional[bool] = Field(
        None, description="Honor robots.txt disallow rules"
    )
    max_pages: Optional[int] = Field(
        None, ge=1, le=1000, description="Max pages per crawl"
    )
    user_agent: Optional[str] = Field(None, description="User-Agent for the crawl")


class SiteResponse(BaseModel):
    id: str
    url: str
    name: Optional[str]
    restrict_to_origin: bool
    follow_sitemap: bool
    respect_robots_txt: bool
    max_pages: int
    user_agent: Optional[str]
    status: Optional[str]
    last_run_at: Optional[str]
    last_run_duration: Optional[float]
    last_error: Optional[str]
    created: str
    updated: str


class SiteListResponse(BaseModel):
    id: str
    url: str
    name: Optional[str]
    max_pages: int
    status: Optional[str]
    last_run_at: Optional[str]
    last_run_duration: Optional[float]
    last_error: Optional[str]
    created: str
    updated: str
    source_count: int = 0


class CrawlSiteRequest(BaseModel):
    notebook_ids: List[str] = Field(
        default_factory=list,
        max_length=50,
        description="Notebooks to attach crawled sources to (max 50)",
    )
    transformations: List[str] = Field(
        default_factory=list,
        max_length=50,
        description="Transformation IDs to apply to each crawled page (max 50)",
    )
    embed: bool = Field(True, description="Whether to embed crawled pages for search")
    max_pages: Optional[int] = Field(
        None, ge=1, le=1000, description="Override the site's max_pages for this run"
    )


class CrawlSiteResponse(BaseModel):
    job_id: str
    message: str = "Crawl job submitted"


class SiteSourceResponse(BaseModel):
    id: str
    title: Optional[str]
    url: Optional[str]
    status: Optional[str]
    created: str
    updated: str


# Error response
class ErrorResponse(BaseModel):
    error: str
    message: str


# API Key Configuration models
class SetApiKeyRequest(BaseModel):
    """Request to set an API key for a provider."""

    api_key: Optional[str] = Field(None, description="API key for the provider")
    base_url: Optional[str] = Field(
        None, description="Base URL for URL-based providers (Ollama, OpenAI-compatible)"
    )
    endpoint: Optional[str] = Field(None, description="Endpoint URL for Azure OpenAI")
    api_version: Optional[str] = Field(None, description="API version for Azure OpenAI")
    endpoint_llm: Optional[str] = Field(
        None, description="Service-specific endpoint for LLM (Azure)"
    )
    endpoint_embedding: Optional[str] = Field(
        None, description="Service-specific endpoint for embedding (Azure)"
    )
    endpoint_stt: Optional[str] = Field(
        None, description="Service-specific endpoint for STT (Azure)"
    )
    endpoint_tts: Optional[str] = Field(
        None, description="Service-specific endpoint for TTS (Azure)"
    )
    service_type: Optional[Literal["llm", "embedding", "stt", "tts"]] = Field(
        None,
        description="Service type for OpenAI-compatible providers (llm, embedding, stt, tts)",
    )
    # Vertex AI specific fields
    vertex_project: Optional[str] = Field(
        None, description="Google Cloud Project ID for Vertex AI"
    )
    vertex_location: Optional[str] = Field(
        None, description="Google Cloud Region for Vertex AI (e.g., us-central1)"
    )
    vertex_credentials_path: Optional[str] = Field(
        None, description="Path to Google Cloud service account JSON file"
    )

    @field_validator(
        "api_key",
        "base_url",
        "endpoint",
        "api_version",
        "endpoint_llm",
        "endpoint_embedding",
        "endpoint_stt",
        "endpoint_tts",
        "vertex_project",
        "vertex_location",
        "vertex_credentials_path",
        mode="before",
    )
    @classmethod
    def validate_not_empty_string(cls, v: Optional[str]) -> Optional[str]:
        """Reject empty strings - convert to None or raise error."""
        if v is not None:
            stripped = v.strip()
            if not stripped:
                return None  # Treat empty/whitespace-only as None
            return stripped
        return v


class ApiKeyStatusResponse(BaseModel):
    """Response showing which providers are configured and their source."""

    configured: Dict[str, bool] = Field(
        ..., description="Map of provider name to whether it is configured"
    )
    source: Dict[str, Literal["database", "environment", "none"]] = Field(
        ...,
        description="Map of provider name to configuration source (database, environment, or none)",
    )
    encryption_configured: bool = Field(
        ...,
        description="Whether OPEN_NOTEBOOK_ENCRYPTION_KEY is set (required to store keys in database)",
    )


class TestConnectionResponse(BaseModel):
    """Response from testing a provider connection."""

    provider: str = Field(..., description="Provider name that was tested")
    success: bool = Field(..., description="Whether connection test succeeded")
    message: str = Field(..., description="Result message with details")


class MigrateFromEnvRequest(BaseModel):
    """Request to migrate API keys from environment variables to database."""

    force: bool = Field(
        False, description="Force overwrite existing database configurations"
    )


class MigrationResult(BaseModel):
    """Response from migrating API keys from environment to database."""

    message: str = Field(..., description="Summary message")
    migrated: List[str] = Field(
        default_factory=list, description="Providers successfully migrated"
    )
    skipped: List[str] = Field(
        default_factory=list, description="Providers skipped (already in DB)"
    )
    errors: List[str] = Field(
        default_factory=list, description="Migration errors by provider"
    )


# Notebook delete cascade models
# Credential models

# Kept in sync with the provider registry
# (open_notebook/ai/provider_registry.py PROVIDERS — the backend source of
# truth). A Literal can't be built at runtime, so this is the one remaining
# manual copy; tests/test_credential_provider_validation.py enforces the sync.
# The frontend consumes GET /api/providers at runtime and needs no edit.
SupportedProvider = Literal[
    "openai",
    "anthropic",
    "google",
    "groq",
    "mistral",
    "deepseek",
    "xai",
    "openrouter",
    "dashscope",
    "minimax",
    "novita",
    "siliconflow",
    "zai",
    "ppq",
    "cohere",
    "voyage",
    "elevenlabs",
    "deepgram",
    "ollama",
    "omlx",
    "azure",
    "vertex",
    "openai_compatible",
    "anthropic_compatible",
]


class ProviderInfoResponse(BaseModel):
    """Provider metadata from the provider registry."""

    name: str = Field(..., description="Provider identifier (e.g. openai)")
    display_name: str = Field(..., description="Human-friendly provider name")
    modalities: List[str] = Field(
        ..., description="Default modalities supported by the provider"
    )
    docs_url: Optional[str] = Field(
        None, description="Where to get an API key / set the provider up"
    )
    env_configured: bool = Field(
        ..., description="Whether the provider is configured via environment variables"
    )
    required_env: List[str] = Field(
        default_factory=list,
        description="Required environment variables (empty for zero-config providers)",
    )


class CapabilitiesResponse(BaseModel):
    """Runtime availability of the opt-in heavy extraction engines.

    Reflects what is actually importable/reachable in this container — not merely
    what the OPEN_NOTEBOOK_ENABLE_* flags request — so the UI can gate engine
    options honestly (e.g. still show "unavailable" while a first-boot install
    is in progress). See docs/7-DEVELOPMENT/decisions/ADR-007-optin-runtimes.md.
    """

    docling_available: bool = Field(
        ...,
        description="Docling is installed: the docling document engine, OCR toggle and image sources work.",
    )
    crawl4ai_available: bool = Field(
        ...,
        description="Crawl4AI is usable: the local package is installed OR a remote server is configured.",
    )
    crawl4ai_remote_configured: bool = Field(
        ...,
        description="A remote Crawl4AI endpoint is configured via CRAWL4AI_API_URL (no local install needed).",
    )


def validate_url_key_provider_required_fields(
    provider: Optional[str],
    base_url: Optional[str],
    api_key: Optional[str],
) -> None:
    """Shared required-field rule for providers that need BOTH a base URL and an
    API key (currently anthropic_compatible).

    Called from both the create path (CreateCredentialRequest validator, which sees
    the full request payload) and the update path
    (credentials_service.ensure_provider_required_fields, which runs against the
    merged credential). Raises ValueError when a required field is missing.
    """
    if (provider or "").lower() == "anthropic_compatible":
        if not base_url or not str(base_url).strip():
            raise ValueError("Anthropic-compatible credentials require a base URL")
        if not api_key or not str(api_key).strip():
            raise ValueError("Anthropic-compatible credentials require an API key")


class CreateCredentialRequest(BaseModel):
    """Request to create a new credential."""

    name: str = Field(..., description="Credential name")
    provider: SupportedProvider = Field(
        ..., description="Provider name (openai, anthropic, etc.)"
    )
    modalities: List[str] = Field(
        default_factory=list,
        description="Supported modalities (language, embedding, text_to_speech, speech_to_text)",
    )
    api_key: Optional[str] = Field(None, description="API key (stored encrypted)")
    base_url: Optional[str] = Field(None, description="Base URL")
    endpoint: Optional[str] = Field(None, description="Endpoint URL (Azure)")
    api_version: Optional[str] = Field(None, description="API version (Azure)")
    endpoint_llm: Optional[str] = Field(None, description="LLM endpoint")
    endpoint_embedding: Optional[str] = Field(None, description="Embedding endpoint")
    endpoint_stt: Optional[str] = Field(None, description="STT endpoint")
    endpoint_tts: Optional[str] = Field(None, description="TTS endpoint")
    project: Optional[str] = Field(None, description="Project ID (Vertex)")
    location: Optional[str] = Field(None, description="Location (Vertex)")
    credentials_path: Optional[str] = Field(
        None, description="Credentials file path (Vertex)"
    )
    num_ctx: Optional[int] = Field(
        None, description="Context window size (Ollama only; defaults to 8192)"
    )

    @model_validator(mode="after")
    def _validate_provider_required_fields(self):
        validate_url_key_provider_required_fields(
            self.provider, self.base_url, self.api_key
        )
        return self


class UpdateCredentialRequest(BaseModel):
    """Request to update an existing credential."""

    name: Optional[str] = Field(None, description="Credential name")
    modalities: Optional[List[str]] = Field(None, description="Supported modalities")
    api_key: Optional[str] = Field(None, description="API key (stored encrypted)")
    base_url: Optional[str] = Field(None, description="Base URL")
    endpoint: Optional[str] = Field(None, description="Endpoint URL")
    api_version: Optional[str] = Field(None, description="API version")
    endpoint_llm: Optional[str] = Field(None, description="LLM endpoint")
    endpoint_embedding: Optional[str] = Field(None, description="Embedding endpoint")
    endpoint_stt: Optional[str] = Field(None, description="STT endpoint")
    endpoint_tts: Optional[str] = Field(None, description="TTS endpoint")
    project: Optional[str] = Field(None, description="Project ID")
    location: Optional[str] = Field(None, description="Location")
    credentials_path: Optional[str] = Field(None, description="Credentials path")
    num_ctx: Optional[int] = Field(
        None, description="Context window size (Ollama only; defaults to 8192)"
    )


class CredentialResponse(BaseModel):
    """Response for a credential (never includes api_key)."""

    id: str
    name: str
    provider: str
    modalities: List[str]
    base_url: Optional[str] = None
    endpoint: Optional[str] = None
    api_version: Optional[str] = None
    endpoint_llm: Optional[str] = None
    endpoint_embedding: Optional[str] = None
    endpoint_stt: Optional[str] = None
    endpoint_tts: Optional[str] = None
    project: Optional[str] = None
    location: Optional[str] = None
    credentials_path: Optional[str] = None
    num_ctx: Optional[int] = None
    has_api_key: bool = False
    created: str
    updated: str
    model_count: int = 0
    decryption_error: Optional[str] = None


class CredentialDeleteResponse(BaseModel):
    """Response for credential deletion."""

    message: str
    deleted_models: int = 0


class DiscoveredModelResponse(BaseModel):
    """A model discovered from a provider."""

    name: str
    provider: str
    model_type: Optional[str] = None
    description: Optional[str] = None


class DiscoverModelsResponse(BaseModel):
    """Response from model discovery."""

    credential_id: str
    provider: str
    discovered: List[DiscoveredModelResponse]


class RegisterModelData(BaseModel):
    """A model to register with user-specified type."""

    name: str
    provider: str
    model_type: str  # Required: user specifies the type


class RegisterModelsRequest(BaseModel):
    """Request to register discovered models."""

    models: List[RegisterModelData]


class RegisterModelsResponse(BaseModel):
    """Response from model registration."""

    created: int
    existing: int


class NotebookDeletePreview(BaseModel):
    notebook_id: str = Field(..., description="ID of the notebook")
    notebook_name: str = Field(..., description="Name of the notebook")
    note_count: int = Field(..., description="Number of notes that will be deleted")
    exclusive_source_count: int = Field(
        ..., description="Number of sources only in this notebook"
    )
    shared_source_count: int = Field(
        ..., description="Number of sources shared with other notebooks"
    )


class NotebookDeleteResponse(BaseModel):
    message: str = Field(..., description="Success message")
    deleted_notes: int = Field(..., description="Number of notes deleted")
    deleted_sources: int = Field(..., description="Number of exclusive sources deleted")
    unlinked_sources: int = Field(
        ..., description="Number of sources unlinked from notebook"
    )
    deleted_chat_sessions: int = Field(
        ..., description="Number of chat sessions deleted"
    )


# Study OS — Assessments (Phase 3)
class AssessmentCreate(BaseModel):
    notebook_id: str = Field(..., description="Notebook (course) being assessed")
    field: str = Field(
        ...,
        description="Field of study: art|music|biology|astronomy|geography|general|cultural|custom|unused",
    )
    type: Literal["quiz", "exam", "mock"] = Field(..., description="Assessment type")
    score: int = Field(..., ge=0, le=100, description="Score 0-100")
    total_questions: Optional[int] = Field(
        None, ge=1, description="Total number of questions"
    )
    correct_answers: Optional[int] = Field(
        None, ge=0, description="Number of correct answers"
    )
    notes: Optional[str] = Field(None, description="Post-completion reflection notes")


class AssessmentResponse(BaseModel):
    id: str
    notebook_id: str
    field: str
    type: str
    score: int
    total_questions: Optional[int]
    correct_answers: Optional[int]
    notes: Optional[str]
    created_at: str


# Study OS — Timetable (Phase 3)
class TimetableBlockCreate(BaseModel):
    notebook_id: Optional[str] = Field(
        None, description="Notebook (course) for this block"
    )
    title: str = Field(..., description="Block title")
    activity_type: Literal["study", "flashcard", "assessment", "break"] = Field(
        ..., description="Activity type"
    )
    field: Optional[str] = Field(None, description="Field of study")
    start_time: str = Field(..., description="ISO start datetime")
    end_time: str = Field(..., description="ISO end datetime")
    is_high_intensity: bool = Field(False, description="High-intensity focus block")


class TimetableBlockResponse(BaseModel):
    id: str
    notebook_id: Optional[str]
    title: str
    activity_type: str
    field: Optional[str]
    start_time: str
    end_time: str
    is_high_intensity: bool
    created_at: str


# Study OS — Dynamic Course Creation (Phase 3)
class DynamicCourseCreate(BaseModel):
    topic: str = Field(..., description="What the user wants to learn/master")
    field: str = Field(..., description="Field of study")
    estimated_duration_days: Optional[int] = Field(
        None, description="Target completion time in days"
    )
    user_preferences: Optional[str] = Field(
        None, description="User preferences for customization"
    )


class DynamicCourseModule(BaseModel):
    module_title: str
    module_description: str
    estimated_hours: float
    lessons: List[str]


class DynamicCourseResponse(BaseModel):
    notebook_id: str
    topic: str
    field: str
    estimated_duration_days: int
    modules: List[DynamicCourseModule]
    exam_mock_topics: List[str]
