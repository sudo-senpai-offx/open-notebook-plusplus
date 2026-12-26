//! PseudoMedusa gateway client — routes URL ingest, embeddings, OCR, STT,
//! and future capabilities through the PseudoMedusa gateway (127.0.0.1:8080)
//! instead of the narrow `services/pseudomedusa/` sidecar.
//!
//! Design constraints (mirrors `pseudomedusa.rs` sidecar client):
//!   - Zero new heavy crates: reuses existing reqwest::Client + tokio::sync::RwLock
//!   - Strict timeouts so a slow/unreachable gateway never blocks UI loads
//!   - 45s TTL cache on /health and /manifests probes
//!   - Every method returns Option<T> — callers fall back gracefully
//!   - Never propagates errors; returns None on any failure

use serde::{Deserialize, Serialize};
use serde_json::json;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::RwLock;

/// Capability discovery cache TTL — health/manifests probes are cheap but we
/// don't want to hit the gateway on every request.
const CACHE_TTL: Duration = Duration::from_secs(45);
/// Health/manifests probe must complete fast or we skip it entirely.
const PROBE_TIMEOUT: Duration = Duration::from_millis(500);
/// Single capability run — capped at 8s.
const RUN_TIMEOUT: Duration = Duration::from_secs(8);
/// Multi-step pipeline — capped at 30s.
const PIPELINE_TIMEOUT: Duration = Duration::from_secs(30);

// ── Response / Request types ──────────────────────────────────────────

/// Capabilities advertised by the gateway (mirrors the shape the gateway
/// will report on /health; fields default to false when absent).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct PseudoMedusaGatewayCapabilities {
    pub web2md: bool,
    pub search_web: bool,
    pub ocr: bool,
    pub stt: bool,
    pub translate: bool,
    pub embeddings: bool,
    #[serde(default)]
    pub other: Vec<String>,
}

/// One provider advertised by GET /manifests.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct GatewayProviderManifest {
    pub id: String,
    pub capability: String,
    pub driver: String,
}

/// One step of a POST /pipeline request.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PipelineStep {
    pub capability: String,
    pub input: serde_json::Value,
}

#[derive(Debug, Deserialize)]
struct HealthResponse {
    status: String,
    #[serde(default)]
    capabilities: PseudoMedusaGatewayCapabilities,
}

#[derive(Debug, Deserialize)]
struct ManifestsResponse {
    providers: Vec<GatewayProviderManifest>,
}

// ── Client ────────────────────────────────────────────────────────────

#[derive(Clone)]
pub struct PseudoMedusaGatewayClient {
    base_url: Option<String>,
    api_key: Option<String>,
    http: reqwest::Client,
    /// Cached (instant, capabilities) — refreshed every CACHE_TTL.
    health_cache: Arc<RwLock<Option<(Instant, PseudoMedusaGatewayCapabilities)>>>,
    /// Cached (instant, manifests) — refreshed every CACHE_TTL.
    manifests_cache: Arc<RwLock<Option<(Instant, Vec<GatewayProviderManifest>)>>>,
}

impl PseudoMedusaGatewayClient {
    /// Reads `PSEUDOMEDUSA_GATEWAY_URL` and `PSEUDOMEDUSA_GATEWAY_API_KEY` from env.
    /// Returns a no-op client (is_configured() == false) when URL is unset.
    pub fn from_env() -> Self {
        let base_url = std::env::var("PSEUDOMEDUSA_GATEWAY_URL")
            .ok()
            .map(|s| s.trim().trim_end_matches('/').to_string())
            .filter(|s| !s.is_empty());

        let api_key = std::env::var("PSEUDOMEDUSA_GATEWAY_API_KEY")
            .ok()
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty());

        let http = reqwest::Client::builder()
            .pool_max_idle_per_host(2)
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());

        Self {
            base_url,
            api_key,
            http,
            health_cache: Arc::new(RwLock::new(None)),
            manifests_cache: Arc::new(RwLock::new(None)),
        }
    }

    /// True when `PSEUDOMEDUSA_GATEWAY_URL` is set — gateway may be reachable.
    pub fn is_configured(&self) -> bool {
        self.base_url.is_some()
    }

    fn apply_headers(&self, req: reqwest::RequestBuilder) -> reqwest::RequestBuilder {
        let req = req
            .header("X-Caller-App", "onpp-donor")
            .header("X-Request-Id", uuid::Uuid::new_v4().to_string());

        if let Some(ref key) = self.api_key {
            req.header("Authorization", format!("Bearer {key}"))
        } else {
            req
        }
    }

    /// Returns cached capabilities (45s TTL) or probes GET /health within
    /// 500ms. Never fails — returns None when unconfigured, unreachable,
    /// or degraded.
    pub async fn capabilities(&self) -> Option<PseudoMedusaGatewayCapabilities> {
        let base = self.base_url.as_ref()?;

        // Fast path: cache hit within TTL.
        {
            let guard = self.health_cache.read().await;
            if let Some((fetched_at, caps)) = guard.as_ref() {
                if fetched_at.elapsed() < CACHE_TTL {
                    return Some(caps.clone());
                }
            }
        }

        let url = format!("{base}/health");
        let req = self.apply_headers(self.http.get(&url).timeout(PROBE_TIMEOUT));

        let fetched = match req.send().await {
            Ok(resp) if resp.status().is_success() => match resp.json::<HealthResponse>().await {
                Ok(body) if body.status == "ok" => Some(body.capabilities),
                _ => None,
            },
            _ => None,
        };

        // Update cache (write lock held only briefly).
        let mut guard = self.health_cache.write().await;
        if let Some(ref caps) = fetched {
            *guard = Some((Instant::now(), caps.clone()));
        } else {
            *guard = None;
        }

        fetched
    }

    /// Returns cached provider manifests (45s TTL) or probes GET /manifests
    /// within 500ms. Never fails — returns None on any failure.
    pub async fn manifests(&self) -> Option<Vec<GatewayProviderManifest>> {
        let base = self.base_url.as_ref()?;

        // Fast path: cache hit within TTL.
        {
            let guard = self.manifests_cache.read().await;
            if let Some((fetched_at, manifests)) = guard.as_ref() {
                if fetched_at.elapsed() < CACHE_TTL {
                    return Some(manifests.clone());
                }
            }
        }

        let url = format!("{base}/manifests");
        let req = self.apply_headers(self.http.get(&url).timeout(PROBE_TIMEOUT));

        let fetched = match req.send().await {
            Ok(resp) if resp.status().is_success() => resp.json::<ManifestsResponse>().await.ok(),
            _ => None,
        };

        let manifests = fetched.and_then(|r| {
            if r.providers.is_empty() {
                None
            } else {
                Some(r.providers)
            }
        });

        // Update cache (write lock held only briefly).
        let mut guard = self.manifests_cache.write().await;
        if let Some(ref m) = manifests {
            *guard = Some((Instant::now(), m.clone()));
        } else {
            *guard = None;
        }

        manifests
    }

    /// Execute a single capability via POST /run/{capability} (8s timeout).
    /// Forwards `body` as the JSON request body. Returns None on any failure.
    /// HTTP drivers may return plain text (e.g. web2md markdown); CLI drivers
    /// return JSON. Both are accepted — non-JSON responses are wrapped as
    /// `{"type": "text", "content": "<body>"}`.
    pub async fn run_capability(
        &self,
        capability: &str,
        body: &serde_json::Value,
    ) -> Option<serde_json::Value> {
        let base = self.base_url.as_ref()?;
        let url = format!("{base}/run/{capability}");

        let req = self
            .apply_headers(self.http.post(&url).timeout(RUN_TIMEOUT).json(body));

        match req.send().await {
            Ok(resp) if resp.status().is_success() => {
                // Get bytes first, then try JSON (CLI drivers); fall back to
                // text wrapper (HTTP drivers like web2md returning plain text).
                let bytes = resp.bytes().await.ok()?;
                let text = String::from_utf8_lossy(&bytes);
                serde_json::from_str(&text).ok().or_else(|| {
                    Some(json!({"type": "text", "content": text.trim()}))
                })
            }
            _ => None,
        }
    }

    /// Execute a multi-step pipeline via POST /pipeline (30s timeout).
    /// Forwards `steps` as the JSON request body. Returns None on any failure.
    pub async fn run_pipeline(
        &self,
        steps: &[PipelineStep],
    ) -> Option<serde_json::Value> {
        let base = self.base_url.as_ref()?;
        let url = format!("{base}/pipeline");

        let req = self
            .apply_headers(self.http.post(&url).timeout(PIPELINE_TIMEOUT).json(steps));

        match req.send().await {
            Ok(resp) if resp.status().is_success() => resp.json::<serde_json::Value>().await.ok(),
            _ => None,
        }
    }
}

impl Default for PseudoMedusaGatewayClient {
    fn default() -> Self {
        Self::from_env()
    }
}
