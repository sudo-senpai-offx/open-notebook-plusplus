//! Shared PseudoMedusa service state: bounded semaphore, capability flags,
//! and live job counters for /v1/health reporting.

use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use tokio::sync::Semaphore;

use crate::embed::Embedder;

/// Maximum concurrent heavy jobs (embedding/ingest/scrape) across ALL caller apps.
/// Kept at 1–2 on SDM439 to avoid RAM exhaustion; excess callers get 429 + Retry-After.
const MAX_CONCURRENCY: usize = 2;
/// Bounded queue depth — once all semaphore permits are taken, new jobs are rejected
/// with 429 instead of queueing unboundedly in RAM.
const MAX_QUEUE_DEPTH: usize = 8;

/// Capability flags reported by GET /v1/health.
/// Flags reflect engines actually installed on the host (probed at startup).
#[derive(Debug, Clone, Default, serde::Serialize, serde::Deserialize)]
pub struct Capabilities {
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

/// Live service state shared across all request handlers.
#[derive(Clone)]
pub struct AppState {
    /// Serializes CPU-heavy jobs so multiple companion apps can't OOM the device.
    pub semaphore: Arc<Semaphore>,
    /// Jobs currently being processed (incremented/decremented around permit hold).
    pub active_jobs: Arc<AtomicUsize>,
    /// Jobs waiting to acquire the permit (best-effort counter).
    pub queued_jobs: Arc<AtomicUsize>,
    /// Capability flags — true only for engines actually implemented/installed.
    pub capabilities: Capabilities,
    /// Optional shared secret. When set, every request must supply a matching
    /// `X-Service-Taxi` header compared in constant time.
    pub api_key: Option<String>,
    /// Dense embedding engine — lazily initialized on first /v1/embed request.
    pub embedder: Embedder,
    /// Directory for temp files (whisper-cli needs a file path).
    pub tmp_dir: PathBuf,
}

impl AppState {
    pub fn new(api_key: Option<String>) -> Self {
        let tmp_dir = std::env::var("PSEUDOMEDUSA_TMP_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(|_| std::env::temp_dir().join("pseudomedusa"));

        let _ = std::fs::create_dir_all(&tmp_dir);

        Self {
            semaphore: Arc::new(Semaphore::new(MAX_CONCURRENCY)),
            active_jobs: Arc::new(AtomicUsize::new(0)),
            queued_jobs: Arc::new(AtomicUsize::new(0)),
            capabilities: Capabilities {
                ingest_url: true,
                ingest_documents: true, // pure-Rust doc extraction always available
                embeddings: false,
                ..Default::default()
            },
            api_key,
            embedder: Embedder::from_env(),
            tmp_dir,
        }
    }

    /// Probe CLI tools (pdftotext, tesseract, whisper-cli) and report live
    /// capabilities. Called once at startup before the HTTP server binds.
    pub async fn probe_capabilities(&mut self) {
        self.capabilities.ocr = crate::extract::which("tesseract").await;
        self.capabilities.stt = crate::extract::which("whisper-cli").await;
        // pdftotext is implied by ingest_documents; probe separately for reporting.
        let _pdftotext = crate::extract::which("pdftotext").await;

        eprintln!(
            "[pseudomedusa] capabilities: ingest_url=true ingest_documents=true ocr={} stt={} embeddings=lazy pdftotext={}",
            self.capabilities.ocr, self.capabilities.stt, _pdftotext
        );
    }

    /// Acquire a bounded semaphore permit, returning None (caller should emit 429)
    /// when the queue is full. Increments active_jobs while the permit is held.
    pub async fn acquire(&self) -> Option<tokio::sync::SemaphorePermit<'_>> {
        let available = self.semaphore.available_permits();
        if available == 0 {
            self.queued_jobs.fetch_add(1, Ordering::Relaxed);
            return None;
        }

        match self.semaphore.try_acquire() {
            Ok(permit) => {
                self.active_jobs.fetch_add(1, Ordering::Relaxed);
                Some(permit)
            }
            Err(_) => {
                self.queued_jobs.fetch_add(1, Ordering::Relaxed);
                None
            }
        }
    }

    /// Called when a job finishes; decrements active_jobs.
    pub fn release(&self) {
        self.active_jobs.fetch_sub(1, Ordering::Relaxed);
    }

    pub fn health_queue(&self) -> serde_json::Value {
        serde_json::json!({
            "active_jobs": self.active_jobs.load(Ordering::Relaxed),
            "queued_jobs": self.queued_jobs.load(Ordering::Relaxed),
            "max_queue_depth": MAX_QUEUE_DEPTH,
        })
    }
}

impl Default for AppState {
    fn default() -> Self {
        Self::new(None)
    }
}
