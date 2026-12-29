//! Source commands — list sources, get source, create source.
//! Ported from Tauri cmd/sources.rs

use axum::{
    extract::{State, Path, Query, Request},
    http::HeaderMap,
    Json,
};
use axum::body::to_bytes;
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use crate::db::{box_param, execute, new_id, now_iso, query_map, query_row, Source, DbPath, MinifluxInboxItem};
use crate::state::AppState;
use crate::AppError;
use serde::{Deserialize, Serialize};

#[derive(Deserialize)]
pub struct CreateSourceRequest {
    pub notebook_id: String,
    pub title: String,
    pub full_text: Option<String>,
    pub raw_text: Option<String>,
    pub url: Option<String>,
    pub extraction_method: Option<String>,
}

pub async fn miniflux_inbox(
    State(state): State<AppState>,
    Query(query): Query<std::collections::HashMap<String, String>>,
) -> crate::AppResult<Json<Vec<MinifluxInboxItem>>> {
    let limit: i32 = query.get("limit")
        .and_then(|v| v.parse::<i32>().ok())
        .unwrap_or(10);

    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<MinifluxInboxItem>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        crate::db::query_map(
            &conn,
            "SELECT id, title, url, content, created_at FROM miniflux_inbox_items
             ORDER BY created_at DESC LIMIT ?1",
            vec![box_param(limit)],
            |row| {
                Ok(MinifluxInboxItem {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    title: row.get(1).map_err(|e| e.to_string())?,
                    url: row.get(2).map_err(|e| e.to_string())?,
                    content: row.get(3).map_err(|e| e.to_string())?,
                    created_at: row.get(4).map_err(|e| e.to_string())?,
                })
            },
        )
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

#[derive(Serialize)]
pub struct SourceResponse {
    pub id: String,
    pub notebook_id: Option<String>,
    pub title: Option<String>,
    pub full_text: Option<String>,
    pub raw_text: Option<String>,
    pub artifacts: serde_json::Value,
    pub extraction_method: Option<String>,
    pub raw_char_count: i64,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct GetSourcesQuery {
    pub notebook_id: String,
}

pub async fn list_sources(
    State(state): State<AppState>,
    Query(query): Query<GetSourcesQuery>,
) -> crate::AppResult<Json<Vec<SourceResponse>>> {
    let notebook_id_clone = query.notebook_id.clone();
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<SourceResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        crate::db::query_map(
            &conn,
            "SELECT id, notebook_id, title, full_text, raw_text, artifacts, extraction_method,
             raw_char_count, created_at, updated_at FROM sources WHERE notebook_id = ?1
             ORDER BY updated_at DESC",
            vec![box_param(notebook_id_clone)],
            |row| {
                Ok(SourceResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    notebook_id: row.get(1).map_err(|e| e.to_string())?,
                    title: row.get(2).map_err(|e| e.to_string())?,
                    full_text: row.get(3).map_err(|e| e.to_string())?,
                    raw_text: row.get(4).map_err(|e| e.to_string())?,
                    artifacts: serde_json::from_str(
                        &row.get::<_, String>(5).map_err(|e| e.to_string())?,
                    )
                    .unwrap_or_default(),
                    extraction_method: row.get(6).map_err(|e| e.to_string())?,
                    raw_char_count: row.get(7).map_err(|e| e.to_string())?,
                    created_at: row.get(8).map_err(|e| e.to_string())?,
                    updated_at: row.get(9).map_err(|e| e.to_string())?,
                })
            },
        )
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn get_source(
    State(state): State<AppState>,
    Path(source_id): Path<String>,
) -> crate::AppResult<Json<SourceResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<SourceResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let source: Source = match crate::db::query_row(
            &conn,
            "SELECT id, notebook_id, title, full_text, raw_text, artifacts, extraction_method,
             raw_char_count, created_at, updated_at FROM sources WHERE id = ?1",
            vec![box_param(source_id)],
            |row| {
                Ok(Source {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    notebook_id: row.get(1).map_err(|e| e.to_string())?,
                    title: row.get(2).map_err(|e| e.to_string())?,
                    full_text: row.get(3).map_err(|e| e.to_string())?,
                    raw_text: row.get(4).map_err(|e| e.to_string())?,
                    artifacts: serde_json::from_str(
                        &row.get::<_, String>(5).map_err(|e| e.to_string())?,
                    )
                    .unwrap_or_default(),
                    extraction_method: row.get(6).map_err(|e| e.to_string())?,
                    raw_char_count: row.get(7).map_err(|e| e.to_string())?,
                    created_at: row.get(8).map_err(|e| e.to_string())?,
                    updated_at: row.get(9).map_err(|e| e.to_string())?,
                })
            },
        ) {
            Ok(Some(s)) => s,
            Ok(None) => return Err("Source not found".to_string()),
            Err(e) => return Err(e.to_string()),
        };

        Ok(SourceResponse {
            id: source.id,
            notebook_id: source.notebook_id,
            title: source.title,
            full_text: source.full_text,
            raw_text: source.raw_text,
            artifacts: source.artifacts,
            extraction_method: source.extraction_method,
            raw_char_count: source.raw_char_count,
            created_at: source.created_at,
            updated_at: source.updated_at,
        })
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn create_source(
    State(state): State<AppState>,
    headers: HeaderMap,
    req: Request,
) -> crate::AppResult<Json<SourceResponse>> {
    let content_type = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");

    // ── Multipart mode: file upload ─────────────────────────────────────
    if content_type.starts_with("multipart/form-data") {
        return create_source_multipart(state.clone(), headers.clone(), req).await;
    }

    // ── JSON mode: text paste or URL ingestion ──────────────────────────
    let body_bytes = to_bytes(req.into_body(), usize::MAX)
        .await
        .map_err(|e| AppError::Internal(e.to_string()))?;
    let request: CreateSourceRequest = serde_json::from_slice(&body_bytes)
        .map_err(|e| AppError::BadRequest(format!("invalid JSON: {e}")))?;

    create_source_inner(state.clone(), request).await
}

async fn create_source_inner(
    state: AppState,
    request: CreateSourceRequest,
) -> crate::AppResult<Json<SourceResponse>> {
    let notebook_id = request.notebook_id.clone();
    let title = request.title.clone();
    let full_text = request.full_text.clone();
    let raw_text = request.raw_text.clone();
    let extraction_method = request.extraction_method.clone();
    let url = request.url.clone();
    let db_path = state.db_path.0.clone();
    let pseudomedusa = state.pseudomedusa.clone();
    let pseudomedusa_gateway = state.pseudomedusa_gateway.clone();

    // If URL ingestion requested and no full_text provided, fetch via PseudoMedusa
    // Gateway first (full provider surface), sidecar as fallback.
    let (full_text, extraction_method, title, raw_text) =
        if url.as_deref().map(|u| !u.is_empty()).unwrap_or(false) && full_text.is_none() {
            // Neither gateway nor sidecar configured -> URL ingestion impossible
            if !pseudomedusa_gateway.is_configured() && !pseudomedusa.is_configured() {
                return Err(AppError::BadRequest(
                    "URL ingestion requires PseudoMedusa (PSEUDOMEDUSA_GATEWAY_URL or PSEUDOMEDUSA_URL)".into(),
                ));
            }
            // Try gateway first
            if pseudomedusa_gateway.is_configured() {
                let body = serde_json::json!({"url": &url.as_deref().unwrap()});
                if let Some(value) = pseudomedusa_gateway.run_capability("web2md", &body).await {
                    let markdown = value
                        .get("markdown")
                        .and_then(|md_val| md_val.as_str())
                        .or_else(|| value.get("text").and_then(|txt_val| txt_val.as_str()))
                        .or_else(|| value.get("content").and_then(|cnt_val| cnt_val.as_str()))
                        .unwrap_or("")
                        .to_string();
                    let gateway_title = value
                        .get("title")
                        .and_then(|t_val| t_val.as_str())
                        .filter(|t| !t.is_empty())
                        .map(|t| t.to_string());
                    let final_title = if title.is_empty() {
                        gateway_title.or_else(|| Some(url.as_deref().unwrap().to_string()))
                    } else {
                        Some(title.clone())
                    };
                    if !markdown.is_empty() {
                        (
                            Some(markdown),
                            Some("pseudomedusa-gateway-web2md".to_string()),
                            final_title,
                            None::<String>,
                        )
                    } else {
                        (full_text.clone(), extraction_method, Some(title.clone()), raw_text)
                    }
                } else {
                    // Gateway failed, fall through to sidecar
                    fallback_ingest(
                        pseudomedusa,
                        &url.as_deref().unwrap(),
                        Some(title.clone()),
                        full_text.clone(),
                    )
                    .await
                }
            } else {
                // Gateway not configured, fall through to sidecar
                fallback_ingest(
                    pseudomedusa,
                    &url.as_deref().unwrap(),
                    Some(title.clone()),
                    full_text.clone(),
                )
                .await
            }
        } else {
            (full_text.clone(), extraction_method, Some(title.clone()), raw_text.clone())
        };

    persist_source(state, notebook_id, title, full_text, raw_text, extraction_method).await
}

/// Fallback: sidecar URL ingestion when gateway is unavailable.
async fn fallback_ingest(
    pseudomedusa: crate::pseudomedusa::PseudoMedusaClient,
    target_url: &str,
    title: Option<String>,
    full_text: Option<String>,
) -> (Option<String>, Option<String>, Option<String>, Option<String>) {
    if !pseudomedusa.is_configured() {
        return (
            full_text.clone(),
            extraction_method_from_opt(&full_text),
            title.clone(),
            full_text.clone(),
        );
    }
    match pseudomedusa.ingest_url(target_url, 100_000).await {
        Ok(ingested) => (
            Some(ingested.markdown),
            Some("pseudomedusa-url".to_string()),
            if title.as_deref().map(|t| t.is_empty()).unwrap_or(true) {
                Some(ingested.title)
            } else {
                title
            },
            None,
        ),
        Err(_) => (
            full_text.clone(),
            extraction_method_from_opt(&full_text),
            title.clone(),
            full_text.clone(),
        ),
    }
}

fn extraction_method_from_opt(opt: &Option<String>) -> Option<String> {
    opt.clone()
}

/// Multipart file upload: extract file, notebook_id, title from form fields,
/// route by MIME type to the appropriate PseudoMedusa extractor, persist.
async fn create_source_multipart(
    state: AppState,
    headers: HeaderMap,
    req: Request,
) -> crate::AppResult<Json<SourceResponse>> {
    // Read the entire body as bytes
    let body_bytes = to_bytes(req.into_body(), usize::MAX)
        .await
        .map_err(|e| AppError::Internal(e.to_string()))?;

    // Extract boundary from Content-Type header
    let content_type = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    let boundary = content_type
        .split("boundary=")
        .nth(1)
        .and_then(|b| b.split(';').next())
        .map(|b| b.trim().to_string())
        .ok_or_else(|| AppError::BadRequest("missing multipart boundary".to_string()))?;

    // Parse multipart body manually
    let fields = parse_multipart(&body_bytes, &boundary)
        .map_err(|e| AppError::BadRequest(format!("multipart parse error: {e}")))?;

    let mut file_bytes: Option<Vec<u8>> = None;
    let mut filename: Option<String> = None;
    let mut mime_type: Option<String> = None;
    let mut notebook_id: Option<String> = None;
    let mut title: Option<String> = None;

    for field in fields {
        match field.name.as_deref() {
            Some("file") => {
                file_bytes = Some(field.data);
                filename = field.filename;
                mime_type = field.content_type;
            }
            Some("notebook_id") => {
                notebook_id = Some(String::from_utf8_lossy(&field.data).to_string());
            }
            Some("title") => {
                title = Some(String::from_utf8_lossy(&field.data).to_string());
            }
            _ => {}
        }
    }

    let notebook_id = notebook_id.ok_or_else(|| {
        AppError::BadRequest("missing notebook_id field".to_string())
    })?;
    let bytes = file_bytes.ok_or_else(|| {
        AppError::BadRequest("missing file field".to_string())
    })?;
    let fname = filename.as_deref().unwrap_or("upload");
    let mime = mime_type.as_deref().unwrap_or("application/octet-stream");

    let pseudomedusa = state.pseudomedusa.clone();
    let pseudomedusa_gateway = state.pseudomedusa_gateway.clone();

    // Neither gateway nor sidecar configured → no ingestion path available.
    if !pseudomedusa_gateway.is_configured() && !pseudomedusa.is_configured() {
        return Err(AppError::BadRequest(
            "File ingestion requires PseudoMedusa (PSEUDOMEDUSA_GATEWAY_URL or PSEUDOMEDUSA_URL)".into(),
        ));
    }

    // Route by MIME type / extension
    let is_pdf = mime == "application/pdf" || fname.to_lowercase().ends_with(".pdf");
    let is_office = mime.starts_with("application/vnd")
        || fname.to_lowercase().ends_with(".docx")
        || fname.to_lowercase().ends_with(".pptx")
        || fname.to_lowercase().ends_with(".epub");
    let is_image = mime.starts_with("image/");
    let is_audio = mime.starts_with("audio/") || mime.starts_with("video/");

    let (full_text, extraction_method) = if is_pdf || is_office {
        let ingested = pseudomedusa
            .ingest_file(bytes, fname, mime)
            .await
            .map_err(AppError::BadRequest)?;
        (Some(ingested.markdown), Some("pseudomedusa-doc".to_string()))
    } else if is_image {
        // Try gateway OCR first, fall back to sidecar
        let ocr_text = if pseudomedusa_gateway.is_configured() {
            let body = serde_json::json!({
                "filename": fname,
                "mime_type": mime,
                "data": B64.encode(bytes.clone()),
            });
            pseudomedusa_gateway.run_capability("ocr", &body).await
                .and_then(|value| value.get("text")
                    .and_then(|t| t.as_str())
                    .or_else(|| value.get("content").and_then(|c| c.as_str()))
                    .map(|s| s.to_string()))
                .filter(|s| !s.is_empty())
        } else {
            None
        };
        match ocr_text {
            Some(text) => (Some(text), Some("pseudomedusa-gateway-ocr".to_string())),
            None => {
                let ocr_result = pseudomedusa
                    .ocr_image(bytes, fname, mime)
                    .await
                    .map_err(AppError::BadRequest)?;
                (Some(ocr_result.text), Some("pseudomedusa-ocr".to_string()))
            }
        }
    } else if is_audio {
        // Try gateway STT first, fall back to sidecar
        let stt_text = if pseudomedusa_gateway.is_configured() {
            let body = serde_json::json!({
                "filename": fname,
                "mime_type": mime,
                "data": B64.encode(bytes.clone()),
            });
            pseudomedusa_gateway.run_capability("stt", &body).await
                .and_then(|value| value.get("transcript")
                    .and_then(|t| t.as_str())
                    .or_else(|| value.get("text").and_then(|t| t.as_str()))
                    .or_else(|| value.get("content").and_then(|c| c.as_str()))
                    .map(|s| s.to_string()))
                .filter(|s| !s.is_empty())
        } else {
            None
        };
        match stt_text {
            Some(text) => (Some(text), Some("pseudomedusa-gateway-stt".to_string())),
            None => {
                let stt_result = pseudomedusa
                    .stt_audio(bytes, fname, mime)
                    .await
                    .map_err(AppError::BadRequest)?;
                (Some(stt_result.transcript), Some("pseudomedusa-stt".to_string()))
            }
        }
    } else {
        return Err(AppError::BadRequest(format!(
            "unsupported file type: {mime} ({fname})"
        )));
    };

    let title = title.or_else(|| Some(fname.to_string()));
    let db_path = state.db_path.0.clone();

    persist_source(
        state,
        notebook_id,
        title,
        full_text,
        None,
        extraction_method,
    )
    .await
}

/// A parsed multipart form field.
#[derive(Debug)]
struct MultipartField {
    name: Option<String>,
    filename: Option<String>,
    content_type: Option<String>,
    data: Vec<u8>,
}

/// Find a byte pattern in a haystack, returning the byte offset.
/// Returns None if needle is empty or longer than haystack.
fn find_bytes(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() || haystack.len() < needle.len() {
        return None;
    }
    haystack.windows(needle.len()).position(|w| w == needle)
}

/// Strip trailing CRLF pairs from a byte slice.
fn strip_trailing_crlf(data: &[u8]) -> &[u8] {
    let mut end = data.len();
    while end >= 2 && &data[end - 2..end] == b"\r\n" {
        end -= 2;
    }
    &data[..end]
}

/// Parse a multipart/form-data body into fields.
/// Simple parser — handles the common case of form fields and file uploads.
/// Byte-safe: works on &[u8] directly instead of String::from_utf8_lossy,
/// so PNG/PDF/WAV binary payloads are not corrupted by UTF-8 replacement.
fn parse_multipart(body: &[u8], boundary: &str) -> Result<Vec<MultipartField>, String> {
    let boundary_str = format!("--{boundary}");
    let boundary = boundary_str.clone().into_bytes();
    let closing_boundary = format!("{boundary_str}--").into_bytes();
    let mut fields = Vec::new();
    let mut start = 0;

    while start < body.len() {
        let remaining = &body[start..];

        // Check for closing boundary --boundary--
        if remaining.starts_with(&closing_boundary) {
            break;
        }

        let pos = match find_bytes(remaining, &boundary) {
            Some(p) => p,
            None => break,
        };

        let block_start = start + pos;
        let block_end = find_bytes(&body[block_start..], b"\r\n\r\n")
            .map(|e| block_start + e + 4)
            .unwrap_or(block_start);

        // Parse headers (ASCII text — safe to lossy-convert)
        let header_section = &body[block_start..block_end];
        let header_str = String::from_utf8_lossy(header_section);
        let mut name: Option<String> = None;
        let mut filename: Option<String> = None;
        let mut content_type: Option<String> = None;

        for line in header_str.lines().skip(1) {
            // skip the boundary line itself
            if line.starts_with("Content-Disposition:") {
                for part in line.split(';') {
                    let part = part.trim();
                    if let Some(val) = part.strip_prefix("name=\"") {
                        name = Some(val.trim_end_matches('"').to_string());
                    } else if let Some(val) = part.strip_prefix("filename=\"") {
                        filename = Some(val.trim_end_matches('"').to_string());
                    }
                }
            } else if line.starts_with("Content-Type:") {
                content_type = Some(line.strip_prefix("Content-Type:").unwrap_or(line).trim().to_string());
            }
        }

        // Find the end of this part (next boundary or end of body)
        let data_start = block_end;
        let next_boundary = find_bytes(&body[data_start..], &boundary);
        let data_end = next_boundary.map(|o| data_start + o).unwrap_or(body.len());

        let data_raw = &body[data_start..data_end];
        // Strip trailing \r\n (byte-safe)
        let data = strip_trailing_crlf(data_raw).to_vec();

        fields.push(MultipartField {
            name,
            filename,
            content_type,
            data,
        });

        start = data_end;
    }

    Ok(fields)
}

/// Persist a source to SQLite with the given fields.
async fn persist_source(
    state: AppState,
    notebook_id: String,
    title: Option<String>,
    full_text: Option<String>,
    raw_text: Option<String>,
    extraction_method: Option<String>,
) -> crate::AppResult<Json<SourceResponse>> {
    let db_path = state.db_path.0.clone();
    let notebook_id_for_response = notebook_id.clone();

    let result = tokio::task::spawn_blocking(move || -> Result<SourceResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let id = new_id();
        let now = now_iso();
        let raw_char_count = raw_text.as_ref().map(|t| t.len() as i64).unwrap_or(0);
        let artifacts = serde_json::json!({
            "raw": raw_text.clone().unwrap_or_default(),
            "dense_facts": "",
            "hierarchical_summary": "",
            "canonical": ""
        });

        crate::db::execute(
            &conn,
            "INSERT INTO sources (id, notebook_id, title, full_text, raw_text, artifacts,
             extraction_method, raw_char_count, created_at, updated_at)
               VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
            vec![
                box_param(id.clone()),
                box_param(notebook_id),
                box_param(title.clone()),
                box_param(full_text.clone()),
                box_param(raw_text.clone()),
                box_param(serde_json::to_string(&artifacts).unwrap()),
                box_param(extraction_method.clone()),
                box_param(raw_char_count),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;

        Ok(SourceResponse {
            id,
            notebook_id: Some(notebook_id_for_response),
            title,
            full_text,
            raw_text,
            artifacts,
            extraction_method,
            raw_char_count,
            created_at: now.clone(),
            updated_at: now,
        })
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_multipart_boundary_at_end() {
        // Bug: when the body ends exactly at the closing boundary (no trailing
        // data after "--boundary--"), the old code looped forever because
        // start never advanced past the closing boundary.
        let boundary = "TestBoundary12345";
        let body = format!(
            "--{boundary}\r\nContent-Disposition: form-data; name=\"notebook_id\"\r\n\r\nnb-123\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.txt\"\r\nContent-Type: text/plain\r\n\r\nhello world\r\n--{boundary}--"
        );

        let result = parse_multipart(body.as_bytes(), boundary);
        assert!(result.is_ok(), "parse_multipart should not loop on trailing boundary");
        let fields = result.unwrap();
        assert_eq!(fields.len(), 2);
        assert_eq!(fields[0].name.as_deref(), Some("notebook_id"));
        assert_eq!(fields[0].data, b"nb-123");
        assert_eq!(fields[1].name.as_deref(), Some("file"));
        assert_eq!(fields[1].filename.as_deref(), Some("test.txt"));
        assert_eq!(fields[1].data, b"hello world");
    }
}
