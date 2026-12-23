//! Base provider implementations — OpenAI-compatible HTTP client.
//! Used by Groq, NVIDIA, OpenRouter, Gemini, Cloudflare, AI Horde, Pollinations,
//! OVHcloud, Kilo, Blockrun, Meganova.
//! Ported from open_notebook/services/openai_compatible_provider.py

use crate::providers::ProviderRegistry;
use async_trait::async_trait;
use reqwest::Client;
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::HashMap;
use std::sync::Arc;
use tokio::sync::Mutex;

// ── BaseProvider trait ────────────────────────────────────────────────

#[async_trait]
pub trait BaseProvider: Send + Sync {
    fn provider_id(&self) -> &str;
    fn config(&self) -> &ProviderConfig;
    /// Update the API key at runtime (e.g., after a settings PUT). Default no-op.
    fn set_api_key(&mut self, _key: Option<String>) {}
    async fn is_available(&self) -> bool;
    async fn send_message(&self, message: &str, model: Option<&str>) -> ProviderSendResult;
    async fn upload_attachment(&self, file_path: &str) -> Result<Option<String>, String>;
    async fn delete_session(&self, session_id: &str) -> Result<bool, String>;
}

// ── Result types ──────────────────────────────────────────────────────

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct ProviderSendResult {
    pub ok: bool,
    pub response: Option<String>,
    pub thinking: Option<String>,
    pub error: Option<String>,
    pub used_provider: Option<String>,
    pub model: Option<String>,
}

// ── Provider config ───────────────────────────────────────────────────

#[derive(Debug, Clone)]
pub struct ProviderConfig {
    pub provider_id: String,
    pub display_name: String,
    pub supports_attachments: bool,
    pub supports_reasoning: bool,
    pub max_files: i32,
    pub max_size_mb: i32,
    pub context_window_tokens: i32,
    pub default_model: Option<String>,
    pub available_models: Vec<String>,
    pub rate_limit_requests: i32,
    pub rate_limit_window_seconds: i32,
    pub tier: String,
    pub api_key: Option<String>,
    pub base_url: Option<String>,
    /// Live key overrides (updated via PUT /api/settings/processing-flags without restart).
    /// Checked first in chat_completion before falling back to api_key.
    pub live_keys: Option<Arc<Mutex<HashMap<String, Option<String>>>>>,
}

pub struct OpenAICompatibleProvider {
    config: ProviderConfig,
    client: Client,
}

impl OpenAICompatibleProvider {
    pub fn new(config: ProviderConfig) -> Self {
        Self {
            client: Client::builder()
                .timeout(std::time::Duration::from_secs(30))
                .pool_idle_timeout(std::time::Duration::from_secs(30))
                .tcp_nodelay(true)
                .build()
                .expect("Failed to create HTTP client"),
            config,
        }
    }

    async fn chat_completion(
        &self,
        message: &str,
        model: Option<&str>,
    ) -> ProviderSendResult {
        let model = model.unwrap_or_else(|| self.config.default_model.as_deref().unwrap_or(""));
        let base_url = self.config.base_url.as_deref().unwrap_or("https://api.openai.com/v1");
        let url = format!("{base_url}/chat/completions");

        let payload = json!({
            "model": model,
            "messages": [{"role": "user", "content": message}],
            "temperature": 0.7,
            "max_tokens": 4000,
        });

        // Resolve API key: live override (from PUT /api/settings) first, then startup key
        let api_key = self.config.live_keys.as_ref().and_then(|lk| {
            let guard = lk.try_lock();
            guard.ok().and_then(|g| g.get(&self.config.provider_id).cloned().flatten())
        }).or_else(|| self.config.api_key.clone());

        let mut req = self.client.post(url).json(&payload);
        if let Some(key) = &api_key {
            req = req.bearer_auth(key);
        }

        match req.send().await {
            Ok(resp) => {
                if resp.status().is_success() {
                    let data: serde_json::Value = match resp.json().await {
                        Ok(d) => d,
                        Err(e) => return ProviderSendResult {
                            ok: false,
                            error: Some(format!("Parse error: {e}")),
                            used_provider: Some(self.config.provider_id.clone()),
                            ..Default::default()
                        },
                    };
                    let response = data.get("choices")
                        .and_then(|c| c.get(0))
                        .and_then(|c| c.get("message"))
                        .and_then(|m| m.get("content"))
                        .and_then(|c| c.as_str())
                        .map(|s| s.to_string());
                    ProviderSendResult {
                        ok: true,
                        response,
                        used_provider: Some(self.config.provider_id.clone()),
                        model: Some(model.to_string()),
                        ..Default::default()
                    }
                } else {
                    let status = resp.status().as_u16();
                    let text = resp.text().await.unwrap_or_default();
                    ProviderSendResult {
                        ok: false,
                        error: Some(format!("HTTP {status}: {text}")),
                        used_provider: Some(self.config.provider_id.clone()),
                        ..Default::default()
                    }
                }
            }
            Err(e) => ProviderSendResult {
                ok: false,
                error: Some(format!("Request error: {e}")),
                used_provider: Some(self.config.provider_id.clone()),
                ..Default::default()
            },
        }
    }
}

#[async_trait]
impl BaseProvider for OpenAICompatibleProvider {
    fn provider_id(&self) -> &str {
        &self.config.provider_id
    }

    fn config(&self) -> &ProviderConfig {
        &self.config
    }

    fn set_api_key(&mut self, key: Option<String>) {
        self.config.api_key = key;
    }

    async fn is_available(&self) -> bool {
        // Providers without a base_url use browser/CDP automation
        // (deepseek-web, google-ai-mode, duck-ai). They can't be checked
        // via OpenAI-compatible HTTP, so skip them in the availability check.
        if self.config.base_url.is_none() {
            return false;
        }
        // Use a short timeout for availability checks so unreachable
        // providers don't block the fallback chain.
        match tokio::time::timeout(
            std::time::Duration::from_secs(5),
            self.chat_completion("ping", None),
        ).await {
            Ok(ProviderSendResult { ok, .. }) => ok,
            _ => false,
        }
    }

    async fn send_message(&self, message: &str, model: Option<&str>) -> ProviderSendResult {
        self.chat_completion(message, model).await
    }

    async fn upload_attachment(&self, _file_path: &str) -> Result<Option<String>, String> {
        Ok(None)
    }

    async fn delete_session(&self, _session_id: &str) -> Result<bool, String> {
        Ok(false)
    }
}
