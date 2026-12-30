//! Provider module — LLM provider abstraction.
//! Ported from open_notebook/ai/providers.py
//!
//! Defines the ProviderRegistry. BaseProvider trait and ProviderConfig/ProviderSendResult
//! are defined in base.rs and re-exported here.

pub mod base;
pub mod ollama;

pub use base::{BaseProvider, ProviderConfig, ProviderSendResult, OpenAICompatibleProvider};
pub use ollama::OllamaProvider;

use std::collections::HashMap;

// ── Provider registry ─────────────────────────────────────────────────

pub struct ProviderRegistry {
    providers: HashMap<String, Box<dyn BaseProvider>>,
    fallback_chain: Vec<String>,
}

impl ProviderRegistry {
    pub fn new() -> Self {
        Self {
            providers: HashMap::new(),
            fallback_chain: vec![
                // Tier 1: Accountless/apiless (zero-config)
                "ai-horde".to_string(),
                "pollinations".to_string(),
                "ovhcloud".to_string(),
                "kilo".to_string(),
                "blockrun".to_string(),
                "meganova".to_string(),
                // Tier 2: Account-dependent but apiless (session cookies)
                "deepseek-web".to_string(),
                "duck-ai".to_string(),
                "google-ai-mode".to_string(),
                // Tier 3: API-dependent (requires API key)
                "openrouter".to_string(),
                "groq".to_string(),
                "cloudflare-workers".to_string(),
                "nvidia".to_string(),
                "gemini".to_string(),
                // Tier 4: Local lightweight fallback
                "ollama".to_string(),
            ],
        }
    }

    /// Creates an empty registry with no providers — for tests that register
    /// only the providers they need (mocks). Prevents real network calls to
    /// cloud providers with hardcoded base URLs during `cargo test`.
    pub fn for_tests() -> Self {
        Self {
            providers: HashMap::new(),
            fallback_chain: Vec::new(),
        }
    }

    pub fn register(&mut self, provider: Box<dyn BaseProvider>) {
        let pid = provider.provider_id().to_string();
        self.providers.insert(pid, provider);
    }

    pub fn get(&self, provider_id: &str) -> Option<&dyn BaseProvider> {
        self.providers.get(provider_id).map(|p| p.as_ref())
    }

    pub fn get_all(&self) -> Vec<&dyn BaseProvider> {
        self.providers.values().map(|p| p.as_ref()).collect()
    }

    pub fn fallback_chain(&self) -> &[String] {
        &self.fallback_chain
    }

    pub async fn is_available(&self, provider_id: &str) -> bool {
        match self.providers.get(provider_id) {
            Some(p) => p.is_available().await,
            None => false,
        }
    }

    pub async fn send_through_chain(
        &self,
        message: &str,
        model: Option<&str>,
    ) -> ProviderSendResult {
        for provider_id in &self.fallback_chain {
            if let Some(provider) = self.get(provider_id) {
                if provider.is_available().await {
                    let result = provider.send_message(message, model).await;
                    if result.ok {
                        return result;
                    }
                }
            }
        }
        ProviderSendResult {
            ok: false,
            response: None,
            error: Some("All providers unavailable".to_string()),
            ..Default::default()
        }
    }
}

impl Default for ProviderRegistry {
    fn default() -> Self {
        Self::new()
    }
}
