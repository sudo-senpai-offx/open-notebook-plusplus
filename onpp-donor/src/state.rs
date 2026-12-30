//! Application state management.
//!
//! Holds the SQLite database path and provider registry.
//! All database operations run inside tokio::task::spawn_blocking.

use crate::crypto::Crypto;
use crate::db::{box_param, query_row, DbPath};
use crate::providers::ProviderRegistry;
use anyhow::Result;
use std::collections::HashMap;
use std::sync::Arc;
use tokio::sync::Mutex;

/// Shared application state managed by the Axum server.
pub struct AppState {
    pub db_path: DbPath,
    pub providers: Arc<ProviderRegistry>,
    pub crypto: Crypto,
    /// Live API key overrides — updated via PUT /api/settings/processing-flags
    /// without restarting the binary. Checked by providers before startup keys.
    pub live_keys: Arc<Mutex<HashMap<String, Option<String>>>>,
    /// PseudoMedusa sidecar client — capability discovery, embeddings, URL ingestion.
    /// Reads PSEUDOMEDUSA_URL / PSEUDOMEDUSA_API_KEY from env at startup.
    pub pseudomedusa: crate::pseudomedusa::PseudoMedusaClient,
    /// PseudoMedusa gateway client — URL ingest, embeddings, OCR, STT, and
    /// future capabilities via the PseudoMedusa gateway (127.0.0.1:8080).
    /// Reads PSEUDOMEDUSA_GATEWAY_URL / PSEUDOMEDUSA_GATEWAY_API_KEY from env.
    pub pseudomedusa_gateway: crate::pseudomedusa_gateway::PseudoMedusaGatewayClient,
}

impl AppState {
    pub fn new(db_path: &str) -> Result<Self> {
        let db_path = DbPath(db_path.to_string());
        let crypto = Crypto::from_env();
        if crypto.is_configured() {
            tracing::info!("At-rest encryption for API keys is configured");
        } else {
            tracing::warn!("OPEN_NOTEBOOK_ENCRYPTION_KEY not set — API keys will be stored plaintext in SQLite");
        }
        // Initialize schema on startup
        if let Err(e) = db_path.init() {
            tracing::error!("Failed to init database: {e}");
        }

        // ── Read decrypted API keys from DB for fallback ──
        // Keys saved via UI/API are stored encrypted in processing_flags.
        // We decrypt them here so they can serve as fallback when env vars are unset.
        let db_keys: HashMap<String, Option<String>> = {
            let mut m = HashMap::new();
            let conn_result = db_path.open();
            if let Ok(conn) = conn_result {
                if let Ok(Some((g, n, o, gm, cf))) = query_row(
                    &conn,
                    "SELECT groq_api_key, nvidia_api_key, openrouter_api_key, gemini_api_key, cloudflare_api_key
                     FROM processing_flags WHERE id = 'open_notebook:processing_flags'",
                    vec![],
                    |row| {
                        Ok((
                            row.get::<_, Option<String>>(0).ok().flatten(),
                            row.get::<_, Option<String>>(1).ok().flatten(),
                            row.get::<_, Option<String>>(2).ok().flatten(),
                            row.get::<_, Option<String>>(3).ok().flatten(),
                            row.get::<_, Option<String>>(4).ok().flatten(),
                        ))
                    },
                ) {
                    let decrypt_opt = |v: Option<String>| v.and_then(|s| {
                        if s.is_empty() { None } else if crypto.is_ciphertext(&s) { Some(crypto.decrypt(&s)) } else { Some(s) }
                    });
                    m.insert("groq".to_string(), decrypt_opt(g));
                    m.insert("nvidia".to_string(), decrypt_opt(n));
                    m.insert("openrouter".to_string(), decrypt_opt(o));
                    m.insert("gemini".to_string(), decrypt_opt(gm));
                    m.insert("cloudflare".to_string(), decrypt_opt(cf));
                } else {
                    tracing::warn!("No processing_flags row found; API keys will rely on env vars only");
                }
            } else {
                tracing::error!("Failed to open DB for key resolution");
            }
            m
        };

        // Helper: resolve key from DB first, then env var
        let resolve_key = |provider: &str, env_var: &str, db_keys: &HashMap<String, Option<String>>| -> Option<String> {
            db_keys.get(provider)
                .and_then(|v| v.clone())
                .or_else(|| std::env::var(env_var).ok().filter(|v| !v.is_empty()))
        };

        // Initialize provider registry with all 15 providers
        // ── Live API key override map (updated via PUT without restart) ──
        let live_keys = Arc::new(Mutex::new(HashMap::new()));

        let mut providers = ProviderRegistry::new();

        // ── Tier 1: Accountless / API-less cloud services (no signup, no key) ──
        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "ovhcloud".to_string(),
                display_name: "OVHcloud AI Endpoints".to_string(),
                supports_attachments: false,
                supports_reasoning: true,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 262_144,
                default_model: Some("gpt-oss-120b".to_string()),
                available_models: vec![
                    "gpt-oss-120b".to_string(),
                    "gpt-oss-20b".to_string(),
                    "Meta-Llama-3_3-70B-Instruct".to_string(),
                    "Qwen3.8-27B".to_string(),
                    "Qwen3.5-397B-A17B".to_string(),
                    "DeepSeek-V4.1-Flash-1017".to_string(),
                    "Mistral-Small-3.2-24B-Instruct-2506".to_string(),
                ],
                rate_limit_requests: 2,
                rate_limit_window_seconds: 60,
                tier: "tier_1".to_string(),
                api_key: None,
                base_url: Some("https://oai.endpoints.kepler.ai.cloud.ovh.net/v1".to_string()),
                live_keys: None,
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "kilo".to_string(),
                display_name: "Kilo AI Gateway".to_string(),
                supports_attachments: false,
                supports_reasoning: true,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 131_072,
                default_model: Some("kilo-auto/free".to_string()),
                available_models: vec![
                    "kilo-auto/free".to_string(),
                    "nvidia/nemotron-3-ultra-550b-a55b:free".to_string(),
                    "nvidia/nemotron-3.5-super-vl:free".to_string(),
                    "recursive/flint-v1.0:free".to_string(),
                    "baidu/ernie-5.5-flash-preview:free".to_string(),
                ],
                rate_limit_requests: 200,
                rate_limit_window_seconds: 3600,
                tier: "tier_1".to_string(),
                api_key: None,
                base_url: Some("https://ai-gateway.kilo.ai/api/v1".to_string()),
                live_keys: None,
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "blockrun".to_string(),
                display_name: "BlockRun".to_string(),
                supports_attachments: false,
                supports_reasoning: true,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 131_072,
                default_model: Some("blockrun-free".to_string()),
                available_models: vec!["blockrun-free".to_string()],
                rate_limit_requests: 30,
                rate_limit_window_seconds: 60,
                tier: "tier_1".to_string(),
                api_key: None,
                base_url: Some("https://api.blockrun.co/v1".to_string()),
                live_keys: None,
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "ai-horde".to_string(),
                display_name: "AI Horde".to_string(),
                supports_attachments: false,
                supports_reasoning: false,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 131_072,
                default_model: Some("koboldcpp/Qwen3-0.6B".to_string()),
                available_models: vec!["koboldcpp/Qwen3-0.6B".to_string()],
                rate_limit_requests: 2,
                rate_limit_window_seconds: 1,
                tier: "tier_1".to_string(),
                api_key: None,
                base_url: Some("https://oai.aihorde.net/v1".to_string()),
                live_keys: None,
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "pollinations".to_string(),
                display_name: "Pollinations".to_string(),
                supports_attachments: false,
                supports_reasoning: false,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 131_072,
                default_model: Some("openai".to_string()),
                available_models: vec!["openai".to_string()],
                rate_limit_requests: 60,
                rate_limit_window_seconds: 60,
                tier: "tier_1".to_string(),
                api_key: None,
                base_url: Some("https://api.pollinations.ai/v1".to_string()),
                live_keys: None,
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "meganova".to_string(),
                display_name: "MegaNova".to_string(),
                supports_attachments: false,
                supports_reasoning: true,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 131_072,
                default_model: Some("manta-mini-1.0".to_string()),
                available_models: vec!["manta-mini-1.0".to_string()],
                rate_limit_requests: 50,
                rate_limit_window_seconds: 86_400,
                tier: "tier_1".to_string(),
                api_key: None,
                base_url: Some("https://api.meganova.ai/v1".to_string()),
                live_keys: None,
            },
        )));

        // ── Tier 2: Account-dependent, session-cookie based ──
        // deepseek-web, google-ai-mode, duck-ai use browser/CDP automation,
        // not OpenAI-compatible HTTP. Register as stubs until dedicated
        // clients are implemented; they'll fail gracefully in the chain.
        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "deepseek-web".to_string(),
                display_name: "DeepSeek-web".to_string(),
                supports_attachments: true,
                supports_reasoning: true,
                max_files: 50,
                max_size_mb: 100,
                context_window_tokens: 1_000_000,
                default_model: Some("deepseek-chat".to_string()),
                available_models: vec!["deepseek-chat".to_string()],
                rate_limit_requests: 60,
                rate_limit_window_seconds: 60,
                tier: "tier_2".to_string(),
                api_key: None,
                base_url: None,
                live_keys: None,
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "google-ai-mode".to_string(),
                display_name: "Google AI Mode (Gemini 4 Hydrogen)".to_string(),
                supports_attachments: true,
                supports_reasoning: true,
                max_files: 10,
                max_size_mb: 100,
                context_window_tokens: 32_000,
                default_model: Some("gemini-4-hydrogen".to_string()),
                available_models: vec!["gemini-4-hydrogen".to_string()],
                rate_limit_requests: 60,
                rate_limit_window_seconds: 60,
                tier: "tier_2".to_string(),
                api_key: None,
                base_url: None,
                live_keys: None,
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "duck-ai".to_string(),
                display_name: "Duck.ai".to_string(),
                supports_attachments: true,
                supports_reasoning: false,
                max_files: 1,
                max_size_mb: 100,
                context_window_tokens: 32_000,
                default_model: Some("gpt-6-luna".to_string()),
                available_models: vec![
                    "gpt-6-luna".to_string(),
                    "claude-haiku-5.5".to_string(),
                    "gpt-5.4-mini".to_string(),
                    "mistral-small-4".to_string(),
                    "gpt-oss-120b".to_string(),
                    "gemma-4-31b".to_string(),
                ],
                rate_limit_requests: 20,
                rate_limit_window_seconds: 60,
                tier: "tier_2".to_string(),
                api_key: None,
                base_url: None,
                live_keys: None,
            },
        )));

        // ── Tier 3: API-dependent (free tiers, API key required) ──
        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "groq".to_string(),
                display_name: "Groq".to_string(),
                supports_attachments: false,
                supports_reasoning: true,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 131_072,
                default_model: Some("openai/gpt-oss-120b".to_string()),
                available_models: vec![
                    "openai/gpt-oss-120b".to_string(),
                    "openai/gpt-oss-20b".to_string(),
                    "qwen/qwen3.8-27b".to_string(),
                ],
                rate_limit_requests: 25,
                rate_limit_window_seconds: 60,
                tier: "tier_3".to_string(),
                api_key: resolve_key("groq", "GROQ_API_KEY", &db_keys),
                base_url: Some(
                    std::env::var("GROQ_API_BASE")
                        .unwrap_or_else(|_| "https://api.groq.com/openai/v1".to_string()),
                ),
                live_keys: Some(live_keys.clone()),
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "nvidia".to_string(),
                display_name: "NVIDIA NIM".to_string(),
                supports_attachments: false,
                supports_reasoning: true,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 1_000_000,
                default_model: Some(
                    "nvidia/nemotron-3.5-super-vl-120b-a12b".to_string(),
                ),
                available_models: vec![
                    "nvidia/nemotron-3.5-super-vl-120b-a12b".to_string(),
                    "deepseek-ai/deepseek-v4-pro".to_string(),
                    "google/gemma-4-31b-it".to_string(),
                ],
                rate_limit_requests: 38,
                rate_limit_window_seconds: 60,
                tier: "tier_3".to_string(),
                api_key: resolve_key("nvidia", "NVIDIA_API_KEY", &db_keys),
                base_url: Some(
                    std::env::var("NVIDIA_API_BASE")
                        .unwrap_or_else(|_| "https://integrate.api.nvidia.com/v1".to_string()),
                ),
                live_keys: Some(live_keys.clone()),
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "openrouter".to_string(),
                display_name: "OpenRouter".to_string(),
                supports_attachments: false,
                supports_reasoning: true,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 131_072,
                default_model: Some("openai/gpt-oss-20b".to_string()),
                available_models: vec![
                    "openai/gpt-oss-20b".to_string(),
                    "google/gemma-4-31b-it:free".to_string(),
                ],
                rate_limit_requests: 17,
                rate_limit_window_seconds: 60,
                tier: "tier_3".to_string(),
                api_key: resolve_key("openrouter", "OPENROUTER_API_KEY", &db_keys),
                base_url: Some(
                    std::env::var("OPENROUTER_API_BASE")
                        .unwrap_or_else(|_| "https://openrouter.ai/api/v1".to_string()),
                ),
                live_keys: Some(live_keys.clone()),
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "gemini".to_string(),
                display_name: "Google Gemini".to_string(),
                supports_attachments: true,
                supports_reasoning: true,
                max_files: 10,
                max_size_mb: 100,
                context_window_tokens: 1_000_000,
                default_model: Some("gemini-4-hydrogen".to_string()),
                available_models: vec![
                    "gemini-4-hydrogen".to_string(),
                    "gemini-3.8-flash".to_string(),
                    "gemini-3.6-flash".to_string(),
                    "gemini-2.5-flash".to_string(),
                    "gemma-4".to_string(),
                ],
                rate_limit_requests: 60,
                rate_limit_window_seconds: 60,
                tier: "tier_3".to_string(),
                api_key: resolve_key("gemini", "GEMINI_API_KEY", &db_keys),
                base_url: Some(
                    std::env::var("GEMINI_API_BASE")
                        .unwrap_or_else(|_| "https://generativelanguage.googleapis.com/v1beta/openai/".to_string()),
                ),
                live_keys: Some(live_keys.clone()),
            },
        )));

        providers.register(Box::new(crate::providers::OpenAICompatibleProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "cloudflare-workers".to_string(),
                display_name: "Cloudflare Workers AI".to_string(),
                supports_attachments: false,
                supports_reasoning: true,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 131_072,
                default_model: Some("@cf/meta/llama-3.1-8b-instruct".to_string()),
                available_models: vec![
                    "@cf/meta/llama-3.1-8b-instruct".to_string(),
                    "@cf/meta/llama-3.2-1b-instruct".to_string(),
                    "@cf/mistral/mistral-7b-instruct-v0.1".to_string(),
                ],
                rate_limit_requests: 100,
                rate_limit_window_seconds: 86_400,
                tier: "tier_3".to_string(),
                api_key: resolve_key("cloudflare", "CLOUDFLARE_API_TOKEN", &db_keys),
                base_url: Some({
                    let base = std::env::var("CLOUDFLARE_API_BASE")
                        .unwrap_or_else(|_| "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1".to_string());
                    if let Ok(account_id) = std::env::var("CLOUDFLARE_ACCOUNT_ID") {
                        base.replace("{account_id}", &account_id).into()
                    } else {
                        base.into()
                    }
                }),
                live_keys: Some(live_keys.clone()),
            },
        )));

        // ── Tier 4: Local (Ollama) ──
        providers.register(Box::new(crate::providers::OllamaProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "ollama".to_string(),
                display_name: "Ollama (Local)".to_string(),
                supports_attachments: false,
                supports_reasoning: false,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 8192,
                default_model: Some("llama3.2:1b-instruct-q2_k".to_string()),
                available_models: vec![],
                rate_limit_requests: 0,
                rate_limit_window_seconds: 60,
                tier: "local".to_string(),
                api_key: None,
                base_url: Some(
                    std::env::var("OLLAMA_API_BASE")
                        .unwrap_or_else(|_| "http://localhost:11434".to_string()),
                ),
                live_keys: None,
            },
        )));

        Ok(Self {
            db_path,
            providers: Arc::new(providers),
            crypto,
            live_keys,
            pseudomedusa: crate::pseudomedusa::PseudoMedusaClient::from_env(),
            pseudomedusa_gateway: crate::pseudomedusa_gateway::PseudoMedusaGatewayClient::from_env(),
        })
    }

    /// Test-only constructor: builds `AppState` with an empty provider
    /// registry, registering only Ollama. Cloud providers with hardcoded
    /// base URLs are NOT registered, so they never make real network calls
    /// during `cargo test`. Tests set `OLLAMA_API_BASE` to point at a mock
    /// Ollama server before calling this constructor.
    pub fn for_tests(db_path: &str) -> Result<Self> {
        let db_path = DbPath(db_path.to_string());
        let crypto = Crypto::from_env();
        if let Err(e) = db_path.init() {
            tracing::error!("Failed to init database: {e}");
        }
        let live_keys = Arc::new(Mutex::new(HashMap::new()));
        let mut providers = ProviderRegistry::for_tests();
        providers.register(Box::new(crate::providers::OllamaProvider::new(
            crate::providers::ProviderConfig {
                provider_id: "ollama".to_string(),
                display_name: "Ollama (Local)".to_string(),
                supports_attachments: false,
                supports_reasoning: false,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 8192,
                default_model: Some("llama3.2:1b-instruct-q2_k".to_string()),
                available_models: vec![],
                rate_limit_requests: 0,
                rate_limit_window_seconds: 60,
                tier: "local".to_string(),
                api_key: None,
                base_url: Some(
                    std::env::var("OLLAMA_API_BASE")
                        .unwrap_or_else(|_| "http://localhost:11434".to_string()),
                ),
                live_keys: None,
            },
        )));
        Ok(Self {
            db_path,
            providers: Arc::new(providers),
            crypto,
            live_keys,
            pseudomedusa: crate::pseudomedusa::PseudoMedusaClient::from_env(),
            pseudomedusa_gateway: crate::pseudomedusa_gateway::PseudoMedusaGatewayClient::from_env(),
        })
    }
}

impl Clone for AppState {
    fn clone(&self) -> Self {
        Self {
            db_path: DbPath(self.db_path.0.clone()),
            providers: Arc::clone(&self.providers),
            crypto: self.crypto.clone(),
            live_keys: Arc::clone(&self.live_keys),
            pseudomedusa: self.pseudomedusa.clone(),
            pseudomedusa_gateway: self.pseudomedusa_gateway.clone(),
        }
    }
}