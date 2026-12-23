//! HTTP handlers: GET /v1/health, POST /v1/ingest (URL mode), POST /v1/embed (501 stub).

use axum::extract::{State, Json};
use axum::http::{HeaderMap, StatusCode};
use axum::response::Json as ResponseJson;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::embed::{EmbedRequest, EmbedResponse, EMBED_DIM};
use crate::state::AppState;

const VERSION: &str = env!("CARGO_PKG_VERSION");
/// URL fetch timeout — must be well under ON++'s 30s /v1/ingest timeout.
const FETCH_TIMEOUT_SECS: u64 = 15;
/// Approx chars per chunk (~400 tokens for English prose).
const CHUNK_CHARS: usize = 400;

// ── Request / Response types ──────────────────────────────────────────

#[derive(Debug, Deserialize)]
pub struct IngestUrlRequest {
    pub url: String,
    #[serde(default = "default_max_chars")]
    pub max_chars: usize,
}

fn default_max_chars() -> usize {
    100_000
}

#[derive(Debug, Serialize)]
pub struct HealthResponse {
    pub status: &'static str,
    pub version: &'static str,
    pub capabilities: crate::state::Capabilities,
    pub queue: Value,
}

#[derive(Debug, Serialize)]
pub struct IngestChunk {
    pub index: usize,
    pub text: String,
    pub page: Option<usize>,
    pub token_estimate: Option<usize>,
}

#[derive(Debug, Serialize)]
pub struct IngestResult {
    pub title: String,
    pub markdown: String,
    pub chunks: Vec<IngestChunk>,
    pub meta: Value,
}

// ── GET /v1/health ────────────────────────────────────────────────────
pub async fn health(State(state): State<AppState>) -> ResponseJson<HealthResponse> {
    // Reflect live embedding readiness (lazy-loaded on first /v1/embed).
    let mut capabilities = state.capabilities.clone();
    capabilities.embeddings = state.embedder.is_ready().await;

    ResponseJson(HealthResponse {
        status: "ok",
        version: VERSION,
        capabilities,
        queue: state.health_queue(),
    })
}

// ── POST /v1/ingest (URL mode) ────────────────────────────────────────

pub async fn ingest_url(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(req): Json<IngestUrlRequest>,
) -> Result<ResponseJson<IngestResult>, StatusCode> {
    let caller = headers
        .get("x-caller-app")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("unknown")
        .to_string();
    let request_id = headers
        .get("x-request-id")
        .and_then(|v| v.to_str().ok())
        .unwrap_or_default()
        .to_string();

    eprintln!(
        "[pseudomedusa] caller={caller} request_id={request_id} ingest_url url={} max_chars={}",
        req.url, req.max_chars
    );

    // Bounded concurrency — reject with 429 + Retry-After when queue is full.
    let _permit = match state.acquire().await {
        Some(p) => p,
        None => {
            eprintln!(
                "[pseudomedusa] caller={caller} request_id={request_id} ingest_url queue full, 429"
            );
            return Err(StatusCode::TOO_MANY_REQUESTS);
        }
    };
    // Ensure the job counter is released even on early return.
    let _guard = JobGuard { state: state.clone() };

    let url = req.url.trim();
    if url.is_empty() {
        return Err(StatusCode::BAD_REQUEST);
    }

    // Fetch HTML with a browser UA and a hard timeout.
    let html = match fetch_html(url, FETCH_TIMEOUT_SECS).await {
        Ok(h) => h,
        Err(_) => return Err(StatusCode::BAD_GATEWAY),
    };

    // Strip script/style/nav/header/footer, then convert to plain text.
    let text = html_to_text(&html);
    let markdown = truncate_chars(&text, req.max_chars);

    // Title: prefer <title>, else hostname.
    let title = extract_title(&html).unwrap_or_else(|| hostname(url).unwrap_or_else(|| "Untitled".into()));

    // Chunk into ~400-token pieces.
    let chunks: Vec<IngestChunk> = chunk_text(&markdown, CHUNK_CHARS)
        .into_iter()
        .enumerate()
        .map(|(i, t)| {
            let len = t.chars().count();
            IngestChunk {
                index: i,
                text: t,
                page: None,
                token_estimate: Some(len),
            }
        })
        .collect();

    let meta = serde_json::json!({
        "extractor": "pseudomedusa-url",
        "fetched_chars": html.len(),
        "markdown_chars": markdown.len(),
        "chunk_count": chunks.len(),
    });

    Ok(ResponseJson(IngestResult {
        title,
        markdown,
        chunks,
        meta,
    }))
}

// ── POST /v1/embed ─────────────────────────────────────────────────────

pub async fn embed(
    State(state): State<AppState>,
    Json(req): Json<EmbedRequest>,
) -> Result<ResponseJson<EmbedResponse>, StatusCode> {
    match state.embedder.embed_texts(req.texts, req.normalize).await {
        Ok(embeddings) => Ok(ResponseJson(EmbedResponse {
            embeddings,
            dim: EMBED_DIM,
            model: "BAAI/bge-small-en-v1.5-q".to_string(),
        })),
        Err(501) => Err(StatusCode::NOT_IMPLEMENTED),
        Err(400) => Err(StatusCode::BAD_REQUEST),
        Err(503) => Err(StatusCode::SERVICE_UNAVAILABLE),
        _ => Err(StatusCode::INTERNAL_SERVER_ERROR),
    }
}

// ── Helpers ───────────────────────────────────────────────────────────

async fn fetch_html(url: &str, timeout_secs: u64) -> Result<String, reqwest::Error> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(timeout_secs))
        .user_agent(
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) \
             Chrome/120.0 Safari/537.36 PseudoMedusa/0.1.0",
        )
        .build()?;
    let resp = client.get(url).send().await?;
    let text = resp.error_for_status()?.text().await?;
    Ok(text)
}

/// Strip <script>, <style>, <nav>, <header>, <footer> blocks, then strip
/// remaining tags and collapse whitespace into readable text.
fn html_to_text(html: &str) -> String {
    let mut s = html.to_string();

    // Remove entire blocks (case-insensitive tag names via lowercase copy).
    let lower = s.to_lowercase();
    for tag in ["script", "style", "nav", "header", "footer"] {
        s = strip_block(&s, &lower, tag);
    }

    // Replace block-level boundaries with newlines.
    for tag in ["<p", "<div", "<br", "<tr", "<li", "<h1", "<h2", "<h3", "<h4", "<h5", "<h6"] {
        s = s.replace(tag, "\n");
    }

    // Strip remaining HTML tags.
    let mut out = String::with_capacity(s.len());
    let mut in_tag = false;
    for ch in s.chars() {
        if ch == '<' {
            in_tag = true;
        } else if ch == '>' {
            in_tag = false;
        } else if !in_tag {
            out.push(ch);
        }
    }

    // Unescape a few common entities.
    let out = out.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
        .replace("&nbsp;", " ").replace("&quot;", "\"").replace("&#39;", "'");

    // Collapse whitespace: one space between words, keep newlines as paragraph breaks.
    let mut result = String::with_capacity(out.len());
    let mut pending_space = false;
    for ch in out.chars() {
        if ch.is_whitespace() {
            if ch == '\n' {
                if !result.ends_with('\n') {
                    result.push('\n');
                }
                pending_space = false;
            } else if !pending_space && !result.is_empty() && !result.ends_with('\n') {
                pending_space = true;
            }
        } else {
            if pending_space {
                result.push(' ');
                pending_space = false;
            }
            result.push(ch);
        }
    }
    result.trim().to_string()
}

/// Remove `<tag>...</tag>` blocks (case-insensitive via parallel lowercase string).
fn strip_block(s: &str, lower: &str, tag: &str) -> String {
    let open = format!("<{tag}");
    let close = format!("</{tag}>");
    let mut out = String::with_capacity(s.len());
    let mut i = 0;
    let bytes = s.as_bytes();
    let lower_bytes = lower.as_bytes();
    while i < bytes.len() {
        // Find next '<' at or after i.
        let mut tag_start = None;
        for j in i..bytes.len() {
            if bytes[j] == b'<' {
                tag_start = Some(j);
                break;
            }
        }
        let Some(ts) = tag_start else {
            out.push_str(&s[i..]);
            break;
        };
        out.push_str(&s[i..ts]);
        // Check if this is an opening tag for `tag`.
        let after_lt = ts + 1;
        let tag_len = open.len();
        if after_lt + tag_len <= bytes.len()
            && &lower_bytes[after_lt..after_lt + tag_len] == open.as_bytes()
        {
            // Find matching close tag.
            let search_from = after_lt + tag_len;
            let close_pos = lower[search_from..].find(&close).map(|p| search_from + p);
            if let Some(cp) = close_pos {
                let end = cp + close.len();
                i = end;
                continue;
            }
        }
        // Not a matching block opener; keep the '<' and move on.
        out.push('<');
        i = ts + 1;
    }
    out
}

fn extract_title(html: &str) -> Option<String> {
    let lower = html.to_lowercase();
    let open = "<title>";
    let close = "</title>";
    let lo = lower.as_bytes();
    let start = lo.windows(open.len()).position(|w| w == open.as_bytes())?;
    let after = start + open.len();
    let end = lo[after..].windows(close.len()).position(|w| w == close.as_bytes())?;
    let raw = &html[after..after + end];
    Some(raw.trim().to_string())
}

fn hostname(url: &str) -> Option<String> {
    let (_, rest) = url.split_once("://")?;
    let (host, _) = rest.split_once('/').unwrap_or((rest, ""));
    let (host, _) = host.split_once(':').unwrap_or((host, ""));
    Some(host.to_string())
}

fn truncate_chars(s: &str, max: usize) -> String {
    let mut len = 0;
    for (i, c) in s.char_indices() {
        if len >= max {
            return s[..i].to_string();
        }
        len += c.len_utf8();
    }
    s.to_string()
}

fn chunk_text(text: &str, chunk_chars: usize) -> Vec<String> {
    if text.is_empty() {
        return Vec::new();
    }
    let mut chunks = Vec::new();
    let mut start = 0;
    while start < text.len() {
        // Try to break at a sentence boundary near the chunk limit.
        let mut end = start + chunk_chars.min(text.len() - start);
        if end < text.len() {
            // Backtrack to nearest '.', '!', or '?' within last 80 chars.
            let backtrack_start = end.saturating_sub(80).max(start);
            if let Some(bp) = text[backtrack_start..end]
                .rfind(|c| c == '.' || c == '!' || c == '?')
            {
                end = backtrack_start + bp + 1;
            }
        }
        let chunk = text[start..end].trim().to_string();
        if !chunk.is_empty() {
            chunks.push(chunk);
        }
        if end >= text.len() {
            break;
        }
        start = end;
        // Skip leading whitespace.
        while start < text.len() && text[start..].starts_with(char::is_whitespace) {
            start += 1;
        }
    }
    chunks
}

/// RAII guard ensuring active_jobs is decremented when a job completes.
struct JobGuard {
    state: AppState,
}

impl Drop for JobGuard {
    fn drop(&mut self) {
        self.state.release();
    }
}
