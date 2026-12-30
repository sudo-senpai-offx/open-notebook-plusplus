//! PseudoMedusa sidecar client — pluripotent media-processing & ML microservice.
//!
//! Provides bounded-concurrency HTTP access to:
//!   GET  /v1/health    — capability discovery + queue depth
//!   POST /v1/embed     — dense embeddings for hybrid retrieval
//!   POST /v1/ingest    — URL ingestion (JSON) + file ingestion (multipart)
//!   POST /v1/ocr       — image OCR (multipart)
//!   POST /v1/stt       — audio transcription (multipart)
//!
//! Design constraints for SDM439 (3GB RAM):
//!   - Zero new heavy crates: reuses existing reqwest::Client + tokio::sync::RwLock
//!   - Strict timeouts so a slow/unreachable sidecar never blocks UI loads
//!   - 45s TTL cache on /v1/health so GET /api/config is instant on cache hit
//!   - Every method returns Option/Result failures gracefully — callers fall back
//!     to keyword retrieval / text-paste ingest with zero user-visible errors

use serde::{Deserialize, Serialize};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::RwLock;

/// Capability discovery cache TTL — health probe is cheap but we don't want
/// to hit PseudoMedusa on every /api/config call.
const CACHE_TTL: Duration = Duration::from_secs(45);
/// Health probe must complete fast or we skip it entirely.
const HEALTH_TIMEOUT: Duration = Duration::from_millis(500);
/// Embeddings batch — capped at 3s.
const EMBED_TIMEOUT: Duration = Duration::from_secs(3);
/// URL ingestion — larger timeout for PDF parsing / web fetch.
const INGEST_URL_TIMEOUT: Duration = Duration::from_secs(30);
// Max chunks sent to /v1/embed in one batch — keeps embedding latency
// under ~150ms on SDM439 CPU.
pub const MAX_EMBED_CHUNKS: usize = 16;

// ── Response / Request types ──────────────────────────────────────────

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct PseudoMedusaCapabilities {
    #[serde(default)]
    pub ingest_documents: bool,
    #[serde(default)]
    pub ingest_url: bool,
    #[serde(default)]
    pub ocr: bool,
    #[serde(default)]
    pub stt: bool,
    #[serde(default)]
    pub tts: bool,
    #[serde(default)]
    pub embeddings: bool,
}

#[derive(Debug, Deserialize)]
struct HealthResponse {
    status: String,
    #[serde(default)]
    capabilities: PseudoMedusaCapabilities,
}

#[derive(Debug, Serialize)]
struct EmbedRequest<'a> {
    texts: &'a [String],
    normalize: bool,
}

#[derive(Debug, Deserialize)]
pub struct EmbedResponse {
    pub embeddings: Vec<Vec<f32>>,
    pub dim: usize,
    pub model: String,
}

#[derive(Debug, Serialize)]
struct IngestUrlRequest<'a> {
    url: &'a str,
    max_chars: usize,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct IngestChunk {
    pub index: usize,
    pub text: String,
    #[serde(default)]
    pub page: Option<usize>,
    #[serde(default)]
    pub token_estimate: Option<usize>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct IngestResult {
    pub title: String,
    pub markdown: String,
    #[serde(default)]
    pub chunks: Vec<IngestChunk>,
}

#[derive(Debug, Deserialize, Serialize)]
pub struct OcrResult {
    pub text: String,
    #[serde(default)]
    pub confidence: f32,
    #[serde(default)]
    pub engine: String,
}

#[derive(Debug, Deserialize, Serialize)]
pub struct SttResult {
    pub transcript: String,
    #[serde(default)]
    pub language: String,
    #[serde(default)]
    pub duration_sec: f64,
    #[serde(default)]
    pub engine: String,
}

// ── Client ────────────────────────────────────────────────────────────

#[derive(Clone)]
pub struct PseudoMedusaClient {
    base_url: Option<String>,
    api_key: Option<String>,
    http: reqwest::Client,
    /// Cached (instant, capabilities) — refreshed every CACHE_TTL.
    health_cache: Arc<RwLock<Option<(Instant, PseudoMedusaCapabilities)>>>,
}

impl PseudoMedusaClient {
    /// Reads `PSEUDOMEDUSA_URL` and `PSEUDOMEDUSA_API_KEY` from env.
    /// Returns a no-op client (is_configured() == false) when unset.
    pub fn from_env() -> Self {
        let base_url = std::env::var("PSEUDOMEDUSA_URL")
            .ok()
            .map(|s| s.trim().trim_end_matches('/').to_string())
            .filter(|s| !s.is_empty());

        let api_key = std::env::var("PSEUDOMEDUSA_API_KEY")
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
        }
    }

    /// True when `PSEUDOMEDUSA_URL` is set — sidecar may be reachable.
    pub fn is_configured(&self) -> bool {
        self.base_url.is_some()
    }

    fn apply_headers(&self, req: reqwest::RequestBuilder) -> reqwest::RequestBuilder {
        let req = req
            .header("X-Caller-App", "onpp-donor")
            .header("X-Request-Id", uuid::Uuid::new_v4().to_string());

        if let Some(ref key) = self.api_key {
            req.header("X-Service-Token", key)
        } else {
            req
        }
    }

    /// Returns cached capabilities (45s TTL) or probes GET /v1/health within
    /// 500ms. Never fails — returns None when unconfigured, unreachable,
    /// or degraded.
    pub async fn capabilities(&self) -> Option<PseudoMedusaCapabilities> {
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

        let url = format!("{base}/v1/health");
        let req = self.apply_headers(self.http.get(&url).timeout(HEALTH_TIMEOUT));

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

    /// Computes dense embeddings via POST /v1/embed (3s timeout).
    /// Returns None on 429/501/timeout so callers fall back to keyword retrieval.
    pub async fn embed(&self, texts: &[String]) -> Option<Vec<Vec<f32>>> {
        if texts.is_empty() {
            return Some(Vec::new());
        }
        let base = self.base_url.as_ref()?;
        let url = format!("{base}/v1/embed");
        let payload = EmbedRequest {
            texts,
            normalize: true,
        };

        let req = self
            .apply_headers(self.http.post(&url).timeout(EMBED_TIMEOUT).json(&payload));

        match req.send().await {
            Ok(resp) if resp.status().is_success() => {
                resp.json::<EmbedResponse>().await.ok().map(|r| r.embeddings)
            }
            _ => None,
        }
    }

    /// Extracts clean markdown from a URL via POST /v1/ingest (30s timeout).
    /// Returns Err on 429 (queue full, with Retry-After hint), 501
    /// (capability disabled), or non-2xx status.
    pub async fn ingest_url(&self, target_url: &str, max_chars: usize) -> Result<IngestResult, String> {
        let base = self
            .base_url
            .as_ref()
            .ok_or_else(|| "PSEUDOMEDUSA_URL is not configured".to_string())?;

        let endpoint = format!("{base}/v1/ingest");
        let payload = IngestUrlRequest {
            url: target_url,
            max_chars,
        };

        let req = self
            .apply_headers(self.http.post(&endpoint).timeout(INGEST_URL_TIMEOUT).json(&payload));

        let resp = req
            .send()
            .await
            .map_err(|e| format!("PseudoMedusa unreachable: {e}"))?;

        let status = resp.status();
        if status == reqwest::StatusCode::TOO_MANY_REQUESTS {
            let retry_after = resp
                .headers()
                .get("Retry-After")
                .and_then(|v| v.to_str().ok())
                .unwrap_or("5");
            return Err(format!(
                "PseudoMedusa queue full (429); retry after {retry_after}s"
            ));
        }
        if status == reqwest::StatusCode::NOT_IMPLEMENTED {
            return Err("URL ingestion capability disabled in PseudoMedusa (501)".to_string());
        }
        if !status.is_success() {
            return Err(format!("PseudoMedusa ingest failed with HTTP {status}"));
        }

        resp.json::<IngestResult>()
            .await
            .map_err(|e| format!("Invalid PseudoMedusa ingest payload: {e}"))
    }

    /// Upload a file for document/PDF ingestion via POST /v1/ingest (multipart).
    /// Routes to the correct extractor based on MIME type on the server side.
    pub async fn ingest_file(
        &self,
        bytes: Vec<u8>,
        filename: &str,
        mime_type: &str,
    ) -> Result<IngestResult, String> {
        let base = self
            .base_url
            .as_ref()
            .ok_or_else(|| "PSEUDOMEDUSA_URL is not configured".to_string())?;

        let part = reqwest::multipart::Part::bytes(bytes)
            .file_name(filename.to_string())
            .mime_str(mime_type)
            .map_err(|e| format!("invalid mime type: {e}"))?;
        let form = reqwest::multipart::Form::new().part("file", part);

        let endpoint = format!("{base}/v1/ingest");
        let req = self
            .apply_headers(self.http.post(&endpoint).timeout(INGEST_URL_TIMEOUT).multipart(form));

        let resp = req.send().await.map_err(|e| format!("PseudoMedusa unreachable: {e}"))?;
        let status = resp.status();
        if status == reqwest::StatusCode::TOO_MANY_REQUESTS {
            return Err("PseudoMedusa queue full (429)".to_string());
        }
        if status == reqwest::StatusCode::NOT_IMPLEMENTED {
            return Err("Document ingestion capability disabled in PseudoMedusa (501)".to_string());
        }
        if !status.is_success() {
            return Err(format!("PseudoMedusa ingest failed with HTTP {status}"));
        }
        resp.json::<IngestResult>()
            .await
            .map_err(|e| format!("Invalid PseudoMedusa ingest payload: {e}"))
    }

    /// Upload an image for OCR via POST /v1/ocr (multipart).
    pub async fn ocr_image(
        &self,
        bytes: Vec<u8>,
        filename: &str,
        mime_type: &str,
    ) -> Result<OcrResult, String> {
        let base = self
            .base_url
            .as_ref()
            .ok_or_else(|| "PSEUDOMEDUSA_URL is not configured".to_string())?;

        let part = reqwest::multipart::Part::bytes(bytes)
            .file_name(filename.to_string())
            .mime_str(mime_type)
            .map_err(|e| format!("invalid mime type: {e}"))?;
        let form = reqwest::multipart::Form::new().part("file", part);

        let endpoint = format!("{base}/v1/ocr");
        let resp = self
            .apply_headers(self.http.post(&endpoint).timeout(INGEST_URL_TIMEOUT).multipart(form))
            .send()
            .await
            .map_err(|e| format!("PseudoMedusa unreachable: {e}"))?;

        let status = resp.status();
        if status == reqwest::StatusCode::NOT_IMPLEMENTED {
            return Err("OCR capability disabled in PseudoMedusa (501)".to_string());
        }
        if !status.is_success() {
            return Err(format!("PseudoMedusa OCR failed with HTTP {status}"));
        }
        resp.json::<OcrResult>()
            .await
            .map_err(|e| format!("Invalid PseudoMedusa OCR payload: {e}"))
    }

    /// Upload audio for speech-to-text via POST /v1/stt (multipart).
    pub async fn stt_audio(
        &self,
        bytes: Vec<u8>,
        filename: &str,
        mime_type: &str,
    ) -> Result<SttResult, String> {
        let base = self
            .base_url
            .as_ref()
            .ok_or_else(|| "PSEUDOMEDUSA_URL is not configured".to_string())?;

        let part = reqwest::multipart::Part::bytes(bytes)
            .file_name(filename.to_string())
            .mime_str(mime_type)
            .map_err(|e| format!("invalid mime type: {e}"))?;
        let form = reqwest::multipart::Form::new().part("file", part);

        let endpoint = format!("{base}/v1/stt");
        let resp = self
            .apply_headers(self.http.post(&endpoint).timeout(INGEST_URL_TIMEOUT).multipart(form))
            .send()
            .await
            .map_err(|e| format!("PseudoMedusa unreachable: {e}"))?;

        let status = resp.status();
        if status == reqwest::StatusCode::NOT_IMPLEMENTED {
            return Err("STT capability disabled in PseudoMedusa (501)".to_string());
        }
        if !status.is_success() {
            return Err(format!("PseudoMedusa STT failed with HTTP {status}"));
        }
        resp.json::<SttResult>()
            .await
            .map_err(|e| format!("Invalid PseudoMedusa STT payload: {e}"))
    }
}

impl Default for PseudoMedusaClient {
    fn default() -> Self {
        Self::from_env()
    }
}

// ── Cosine similarity helper ─────────────────────────────────────────

/// Cosine similarity between two vectors (caller guarantees equal length,
/// non-zero norm). Used to rank chunks against the query embedding.
pub fn cosine_similarity(a: &[f32], b: &[f32]) -> f32 {
    debug_assert_eq!(a.len(), b.len());
    let mut dot: f32 = 0.0;
    let mut na: f32 = 0.0;
    let mut nb: f32 = 0.0;
    for (&x, &y) in a.iter().zip(b.iter()) {
        dot += x * y;
        na += x * x;
        nb += y * y;
    }
    if na == 0.0 || nb == 0.0 {
        return 0.0;
    }
    dot / (na.sqrt() * nb.sqrt())
}

// ── Unit tests ──────────────────────────────────────────────────────────

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn ocr_result_missing_optional_fields_deserializes() {
        // Sidecar response without confidence/engine should not fail.
        let ocr: OcrResult = serde_json::from_value(json!({"text": "OCR text"})).unwrap();
        assert_eq!(ocr.text, "OCR text");
        assert_eq!(ocr.confidence, 0.0);
        assert_eq!(ocr.engine, "");
    }

    #[test]
    fn ocr_result_full_fields_deserializes() {
        let ocr: OcrResult = serde_json::from_value(json!({
            "text": "OCR text",
            "confidence": 0.95,
            "engine": "tesseract"
        }))
        .unwrap();
        assert_eq!(ocr.text, "OCR text");
        assert_eq!(ocr.confidence, 0.95);
        assert_eq!(ocr.engine, "tesseract");
    }

    #[test]
    fn stt_result_missing_optional_fields_deserializes() {
        // Sidecar response without language/duration_sec/engine should not fail.
        let stt: SttResult = serde_json::from_value(json!({"transcript": "hello world"})).unwrap();
        assert_eq!(stt.transcript, "hello world");
        assert_eq!(stt.language, "");
        assert_eq!(stt.duration_sec, 0.0);
        assert_eq!(stt.engine, "");
    }

    #[test]
    fn stt_result_full_fields_deserializes() {
        let stt: SttResult = serde_json::from_value(json!({
            "transcript": "hello world",
            "language": "en",
            "duration_sec": 5.0,
            "engine": "whisper"
        }))
        .unwrap();
        assert_eq!(stt.transcript, "hello world");
        assert_eq!(stt.language, "en");
        assert_eq!(stt.duration_sec, 5.0);
        assert_eq!(stt.engine, "whisper");
    }
}
