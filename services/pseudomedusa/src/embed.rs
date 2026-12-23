//! Dense text embeddings for PseudoMedusa v0.1.0 Increment B.
//!
//! Engine strategy (SDM439 / 3GB RAM safe):
//!   1. Ollama /api/embed proxy (default model: nomic-embed-text, 768-dim).
//!      Zero extra RSS in PseudoMedusa — leverages Ollama already loaded in RAM.
//!   2. fastembed (BAAI/bge-small-en-v1.5 INT8 ONNX) — NOT available in v0.1.0:
//!      the `ort` dependency is yanked on crates.io (all 1.x versions), so
//!      native ONNX embedding cannot be compiled today. Can be added later when
//!      the crate ecosystem stabilizes.
//!
//! Concurrency: a dedicated Semaphore::new(1) serializes Ollama embed calls so
//! concurrent callers (ON++ + companion apps) never hammer Ollama simultaneously.
//! The outer HTTP queue semaphore (max 2) handles lightweight URL scraping
//! independently.

use reqwest::Client;
use serde::{Deserialize, Serialize};
use std::sync::Arc;
use tokio::sync::{OnceCell, Semaphore};

/// Max texts per /v1/embed batch — protects RAM on 3GB devices.
const MAX_EMBED_TEXTS: usize = 64;

/// Embedding dimension reported to ON++ (nomic-embed-text = 768).
/// ON++'s cosine_similarity() compares query vs chunk vectors of equal length,
/// so the exact dim doesn't matter as long as it's consistent per request.
pub const EMBED_DIM: usize = 768;

/// Default Ollama base URL.
const DEFAULT_OLLAMA_URL: &str = "http://localhost:11434";

/// Default embedding model.
const DEFAULT_EMBED_MODEL: &str = "nomic-embed-text";

/// Request body for POST /v1/embed.
#[derive(Debug, Deserialize)]
pub struct EmbedRequest {
    pub texts: Vec<String>,
    #[serde(default = "default_true")]
    pub normalize: bool,
}

fn default_true() -> bool {
    true
}

/// Response body for POST /v1/embed.
#[derive(Debug, Serialize)]
pub struct EmbedResponse {
    pub embeddings: Vec<Vec<f32>>,
    pub dim: usize,
    pub model: String,
}

/// Ollama /api/embed request.
#[derive(Debug, Serialize)]
struct OllamaEmbedRequest {
    model: String,
    input: Vec<String>,
}

/// Ollama /api/embed response.
#[derive(Debug, Deserialize)]
struct OllamaEmbedResponse {
    embeddings: Vec<Vec<f32>>,
}

/// Dense embedding engine — proxies to Ollama /api/embed.
#[derive(Clone)]
pub struct Embedder {
    client: Client,
    ollama_url: String,
    model: String,
    /// Serializes Ollama embed calls (1 at a time).
    permit: Arc<Semaphore>,
    /// OnceCell tracks whether we've confirmed Ollama is reachable.
    ready: Arc<OnceCell<bool>>,
}

impl Embedder {
    /// Reads `OLLAMA_URL` (default http://localhost:11434) and
    /// `EMBED_MODEL` (default nomic-embed-text). When `ENABLE_EMBEDDINGS=0`,
    /// embeddings are disabled and /v1/embed returns 501.
    pub fn from_env() -> Self {
        let enabled = std::env::var("ENABLE_EMBEDDINGS")
            .map(|v| v != "0" && !v.eq_ignore_ascii_case("false"))
            .unwrap_or(true);

        let ollama_url = if enabled {
            std::env::var("OLLAMA_URL")
                .unwrap_or_else(|_| DEFAULT_OLLAMA_URL.to_string())
        } else {
            DEFAULT_OLLAMA_URL.to_string()
        };

        let model = std::env::var("EMBED_MODEL")
            .unwrap_or_else(|_| DEFAULT_EMBED_MODEL.to_string());

        let client = Client::builder()
            .timeout(std::time::Duration::from_secs(30))
            .build()
            .unwrap_or_default();

        Self {
            client,
            ollama_url,
            model,
            permit: Arc::new(Semaphore::new(1)),
            ready: Arc::new(OnceCell::new()),
        }
    }

    /// Check if Ollama is reachable by hitting /api/embed with a single probe
    /// text. Cached in OnceCell so we only probe once.
    async fn is_ollama_ready(&self) -> bool {
        self.ready
            .get_or_init(|| async {
                if !self.enabled_flag() {
                    return false;
                }
                let probe = OllamaEmbedRequest {
                    model: self.model.clone(),
                    input: vec!["warmup".to_string()],
                };
                match self
                    .client
                    .post(format!("{}/api/embed", self.ollama_url))
                    .json(&probe)
                    .send()
                    .await
                {
                    Ok(resp) => resp.status().is_success(),
                    Err(_) => false,
                }
            })
            .await
            .clone()
    }

    fn enabled_flag(&self) -> bool {
        // ENABLE_EMBEDDINGS default true; only false if explicitly set to 0/false.
        std::env::var("ENABLE_EMBEDDINGS")
            .map(|v| v != "0" && !v.eq_ignore_ascii_case("false"))
            .unwrap_or(true)
    }

    /// True when Ollama /api/embed has been confirmed reachable.
    pub async fn is_ready(&self) -> bool {
        self.is_ollama_ready().await
    }

    /// Embed a batch of texts via Ollama /api/embed.
    /// Returns Err(501) when embeddings disabled/Ollama unreachable,
    /// Err(400) when batch too large, Err(503) when semaphore contended,
    /// Err(500) on inference/proxy failure.
    pub async fn embed_texts(
        &self,
        texts: Vec<String>,
        normalize: bool,
    ) -> Result<Vec<Vec<f32>>, u16> {
        if texts.is_empty() {
            return Ok(Vec::new());
        }
        if texts.len() > MAX_EMBED_TEXTS {
            return Err(400u16);
        }

        // Confirm Ollama is reachable (probes once, cached).
        if !self.is_ollama_ready().await {
            return Err(501u16);
        }

        let _permit = self.permit.acquire().await.map_err(|_| 503u16)?;

        let payload = OllamaEmbedRequest {
            model: self.model.clone(),
            input: texts,
        };

        let resp = self
            .client
            .post(format!("{}/api/embed", self.ollama_url))
            .json(&payload)
            .send()
            .await
            .map_err(|_| 500u16)?;

        if !resp.status().is_success() {
            return Err(500u16);
        }

        let ollama_resp: OllamaEmbedResponse = resp.json().await.map_err(|_| 500u16)?;

        let mut vecs = ollama_resp.embeddings;
        if normalize {
            for v in &mut vecs {
                let norm: f32 = v.iter().map(|x| x * x).sum::<f32>().sqrt();
                if norm > 0.0 {
                    for x in v.iter_mut() {
                        *x /= norm;
                    }
                }
            }
        }

        Ok(vecs)
    }
}

impl Default for Embedder {
    fn default() -> Self {
        Self::from_env()
    }
}
