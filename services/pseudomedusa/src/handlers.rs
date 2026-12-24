//! HTTP handlers: GET /v1/health, POST /v1/ingest (URL + multipart file),
//! POST /v1/ocr, POST /v1/stt, POST /v1/embed.

use axum::extract::{FromRequest, Json, Multipart, Request, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::Json as ResponseJson;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::doc::chunk_text;
use crate::embed::{EmbedRequest, EmbedResponse, EMBED_DIM};
use crate::extract::{pdftotext, tesseract_ocr, whisper_stt};
use crate::state::AppState;

const VERSION: &str = env!("CARGO_PKG_VERSION");
/// URL fetch timeout — must be well under ON++'s 30s /v1/ingest timeout.
const FETCH_TIMEOUT_SECS: u64 = 15;
/// Approx chars per chunk (~400 tokens for English prose).
const CHUNK_CHARS: usize = 400;
// Max upload body size is enforced at the router layer (DefaultBodyLimit).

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

#[derive(Debug, Deserialize)]
pub struct OcrRequest {
    #[serde(default = "default_ocr_lang")]
    pub lang: String,
}

fn default_ocr_lang() -> String {
    "eng".to_string()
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

#[derive(Debug, Serialize)]
pub struct OcrResult {
    pub text: String,
    pub confidence: f32,
    pub engine: &'static str,
}

#[derive(Debug, Serialize)]
pub struct SttResult {
    pub transcript: String,
    pub language: String,
    pub duration_sec: f64,
    pub engine: &'static str,
}

// ── GET /v1/health ────────────────────────────────────────────────────
pub async fn health(State(state): State<AppState>) -> ResponseJson<HealthResponse> {
    let mut capabilities = state.capabilities.clone();
    capabilities.embeddings = state.embedder.is_ready().await;

    ResponseJson(HealthResponse {
        status: "ok",
        version: VERSION,
        capabilities,
        queue: state.health_queue(),
    })
}

// ── POST /v1/ingest (dual-mode: JSON URL or multipart file) ───────────
pub async fn ingest(
    State(state): State<AppState>,
    headers: HeaderMap,
    req: Request,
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

    let content_type = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");

    // JSON mode: { "url": "...", "max_chars": 100000 }
    if content_type.starts_with("application/json") {
        return ingest_url_json(state.clone(), caller, request_id, req).await;
    }

    // Multipart mode: file upload
    if content_type.starts_with("multipart/form-data") {
        return ingest_file_multipart(state.clone(), caller, request_id, req).await;
    }

    Err(StatusCode::UNSUPPORTED_MEDIA_TYPE)
}

async fn ingest_url_json(
    state: AppState,
    caller: String,
    request_id: String,
    req: Request,
) -> Result<ResponseJson<IngestResult>, StatusCode> {
    let body_bytes = axum::body::to_bytes(req.into_body(), usize::MAX)
        .await
        .map_err(|_| StatusCode::BAD_REQUEST)?;

    let req: IngestUrlRequest = serde_json::from_slice(&body_bytes)
        .map_err(|_| StatusCode::BAD_REQUEST)?;

    eprintln!(
        "[pseudomedusa] caller={caller} request_id={request_id} ingest_url url={} max_chars={}",
        req.url, req.max_chars
    );

    let _permit = match state.acquire().await {
        Some(p) => p,
        None => {
            eprintln!(
                "[pseudomedusa] caller={caller} request_id={request_id} ingest_url queue full, 429"
            );
            return Err(StatusCode::TOO_MANY_REQUESTS);
        }
    };
    let _guard = JobGuard { state: state.clone() };

    let url = req.url.trim();
    if url.is_empty() {
        return Err(StatusCode::BAD_REQUEST);
    }

    let html = fetch_html(url, FETCH_TIMEOUT_SECS)
        .await
        .map_err(|_| StatusCode::BAD_GATEWAY)?;

    let text = html_to_text(&html);
    let markdown = truncate_chars(&text, req.max_chars);

    let title = extract_title(&html)
        .unwrap_or_else(|| hostname(url).unwrap_or_else(|| "Untitled".into()));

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

async fn ingest_file_multipart(
    state: AppState,
    caller: String,
    request_id: String,
    req: Request,
) -> Result<ResponseJson<IngestResult>, StatusCode> {
    let mut multipart = Multipart::from_request(req, &state)
        .await
        .map_err(|_| StatusCode::BAD_REQUEST)?;

    let mut file_bytes: Option<Vec<u8>> = None;
    let mut filename: Option<String> = None;
    let mut mime_type: Option<String> = None;
    let mut max_chars: usize = 100_000;

    while let Some(field) = multipart.next_field().await.map_err(|_| StatusCode::BAD_REQUEST)? {
        let name = field.name().unwrap_or("").to_string();
        match name.as_str() {
            "file" => {
                filename = field.file_name().map(|s| s.to_string());
                mime_type = field.content_type().map(|s| s.to_string());
                file_bytes = Some(
                    field.bytes().await.map_err(|_| StatusCode::BAD_REQUEST)?.to_vec(),
                );
            }
            "max_chars" => {
                if let Ok(s) = field.text().await {
                    if let Ok(n) = s.parse::<usize>() {
                        max_chars = n;
                    }
                }
            }
            _ => {}
        }
    }

    let bytes = file_bytes.ok_or(StatusCode::BAD_REQUEST)?;
    let fname = filename.as_deref().unwrap_or("upload");
    let mime = mime_type.as_deref().unwrap_or("application/octet-stream");

    eprintln!(
        "[pseudomedusa] caller={caller} request_id={request_id} ingest_file file={} mime={} size={}",
        fname, mime, bytes.len()
    );

    // Route by MIME type / extension.
    let (title, markdown) = if mime == "application/pdf"
        || fname.to_lowercase().ends_with(".pdf")
    {
        let text = crate::extract::pdftotext(&bytes).await.map_err(|_| {
            eprintln!("[pseudomedusa] caller={caller} request_id={request_id} pdftotext failed");
            StatusCode::BAD_GATEWAY
        })?;
        let md = truncate_chars(&text, max_chars);
        (fname.to_string(), md)
    } else if mime.starts_with("application/vnd")
        || fname.to_lowercase().ends_with(".docx")
        || fname.to_lowercase().ends_with(".pptx")
        || fname.to_lowercase().ends_with(".epub")
    {
        let (text, doc_title) =
            crate::doc::extract_office_text(&bytes, fname).map_err(|_| StatusCode::BAD_GATEWAY)?;
        let md = truncate_chars(&text, max_chars);
        (doc_title, md)
    } else {
        return Err(StatusCode::UNSUPPORTED_MEDIA_TYPE);
    };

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

    let extractor = if mime == "application/pdf" || fname.to_lowercase().ends_with(".pdf") {
        "pseudomedusa-pdf"
    } else {
        "pseudomedusa-doc"
    };

    let meta = serde_json::json!({
        "extractor": extractor,
        "fetched_chars": markdown.len(),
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

// ── POST /v1/ocr ──────────────────────────────────────────────────────
pub async fn ocr(
    State(state): State<AppState>,
    headers: HeaderMap,
    req: axum::extract::Request,
) -> Result<ResponseJson<OcrResult>, StatusCode> {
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

    if !state.capabilities.ocr {
        eprintln!(
            "[pseudomedusa] caller={caller} request_id={request_id} ocr disabled (501)"
        );
        return Err(StatusCode::NOT_IMPLEMENTED);
    }

    let mut multipart = Multipart::from_request(req, &state)
        .await
        .map_err(|_| StatusCode::BAD_REQUEST)?;

    let mut image_bytes: Option<Vec<u8>> = None;
    let mut lang = "eng".to_string();

    while let Some(field) = multipart.next_field().await.map_err(|_| StatusCode::BAD_REQUEST)? {
        let name = field.name().unwrap_or("").to_string();
        match name.as_str() {
            "file" => {
                image_bytes = Some(
                    field.bytes().await.map_err(|_| StatusCode::BAD_REQUEST)?.to_vec(),
                );
            }
            "lang" => {
                if let Ok(s) = field.text().await {
                    lang = s;
                }
            }
            _ => {}
        }
    }

    let bytes = image_bytes.ok_or(StatusCode::BAD_REQUEST)?;

    eprintln!(
        "[pseudomedusa] caller={caller} request_id={request_id} ocr lang={} size={}",
        lang, bytes.len()
    );

    let _permit = match state.acquire().await {
        Some(p) => p,
        None => return Err(StatusCode::TOO_MANY_REQUESTS),
    };
    let _guard = JobGuard { state: state.clone() };

    let (text, confidence) =
        crate::extract::tesseract_ocr(&bytes, &lang).await.map_err(|_| StatusCode::BAD_GATEWAY)?;

    Ok(ResponseJson(OcrResult {
        text,
        confidence,
        engine: "tesseract",
    }))
}

// ── POST /v1/stt ──────────────────────────────────────────────────────
pub async fn stt(
    State(state): State<AppState>,
    headers: HeaderMap,
    req: axum::extract::Request,
) -> Result<ResponseJson<SttResult>, StatusCode> {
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

    if !state.capabilities.stt {
        eprintln!(
            "[pseudomedusa] caller={caller} request_id={request_id} stt disabled (501)"
        );
        return Err(StatusCode::NOT_IMPLEMENTED);
    }

    let mut multipart = Multipart::from_request(req, &state)
        .await
        .map_err(|_| StatusCode::BAD_REQUEST)?;

    let mut audio_bytes: Option<Vec<u8>> = None;
    let mut model = "tiny.en".to_string();
    let mut language = "en".to_string();

    while let Some(field) = multipart.next_field().await.map_err(|_| StatusCode::BAD_REQUEST)? {
        let name = field.name().unwrap_or("").to_string();
        match name.as_str() {
            "file" => {
                audio_bytes = Some(
                    field.bytes().await.map_err(|_| StatusCode::BAD_REQUEST)?.to_vec(),
                );
            }
            "model" => {
                if let Ok(s) = field.text().await {
                    model = s;
                }
            }
            "language" => {
                if let Ok(s) = field.text().await {
                    language = s;
                }
            }
            _ => {}
        }
    }

    let bytes = audio_bytes.ok_or(StatusCode::BAD_REQUEST)?;

    eprintln!(
        "[pseudomedusa] caller={caller} request_id={request_id} stt model={} lang={} size={}",
        model, language, bytes.len()
    );

    let _permit = match state.acquire().await {
        Some(p) => p,
        None => return Err(StatusCode::TOO_MANY_REQUESTS),
    };
    let _guard = JobGuard { state: state.clone() };

    let (transcript, lang_out, duration_sec) =
        crate::extract::whisper_stt(&bytes, &model, &language, &state.tmp_dir)
            .await
            .map_err(|_| StatusCode::BAD_GATEWAY)?;

    Ok(ResponseJson(SttResult {
        transcript,
        language: lang_out,
        duration_sec,
        engine: "whisper-cli",
    }))
}

// ── POST /v1/embed ────────────────────────────────────────────────────
pub async fn embed(
    State(state): State<AppState>,
    Json(req): Json<EmbedRequest>,
) -> Result<ResponseJson<EmbedResponse>, StatusCode> {
    match state.embedder.embed_texts(req.texts, req.normalize).await {
        Ok(embeddings) => Ok(ResponseJson(EmbedResponse {
            embeddings,
            dim: EMBED_DIM,
            model: "nomic-embed-text".to_string(),
        })),
        Err(501) => Err(StatusCode::NOT_IMPLEMENTED),
        Err(400) => Err(StatusCode::BAD_REQUEST),
        Err(503) => Err(StatusCode::SERVICE_UNAVAILABLE),
        _ => Err(StatusCode::INTERNAL_SERVER_ERROR),
    }
}

// ── Helpers (moved here from the old handlers.rs) ─────────────────────

async fn fetch_html(url: &str, timeout_secs: u64) -> Result<String, reqwest::Error> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(timeout_secs))
        .user_agent(
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) \
             Chrome/120.0 Safari/537.36 PseudoMedusa/0.2.0",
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
    let lower = s.to_lowercase();
    for tag in ["script", "style", "nav", "header", "footer"] {
        s = strip_block(&s, &lower, tag);
    }

    for tag in ["<p", "<div", "<br", "<tr", "<li", "<h1", "<h2", "<h3", "<h4", "<h5", "<h6"] {
        s = s.replace(tag, "\n");
    }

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

    let out = out.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
        .replace("&nbsp;", " ").replace("&quot;", "\"").replace("&#39;", "'");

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

fn strip_block(s: &str, lower: &str, tag: &str) -> String {
    let open = format!("<{tag}");
    let close = format!("</{tag}>");
    let mut out = String::with_capacity(s.len());
    let mut i = 0;
    let bytes = s.as_bytes();
    let lower_bytes = lower.as_bytes();
    while i < bytes.len() {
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
        let after_lt = ts + 1;
        let tag_len = open.len();
        if after_lt + tag_len <= bytes.len()
            && &lower_bytes[after_lt..after_lt + tag_len] == open.as_bytes()
        {
            let search_from = after_lt + tag_len;
            let close_pos = lower[search_from..].find(&close).map(|p| search_from + p);
            if let Some(cp) = close_pos {
                let end = cp + close.len();
                i = end;
                continue;
            }
        }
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

struct JobGuard {
    state: AppState,
}

impl Drop for JobGuard {
    fn drop(&mut self) {
        self.state.release();
    }
}
