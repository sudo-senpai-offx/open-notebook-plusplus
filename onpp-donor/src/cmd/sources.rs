//! Source commands — source CRUD and miniflux inbox.
//! Ported from Tauri cmd/sources.rs

use axum::{
    extract::{State, Path, Query, Request},
    http::HeaderMap,
    Json,
};
use axum::body::to_bytes;
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use crate::db::{box_param, execute, new_id, now_iso, query_map, query_row, Source, DbPath, MinifluxInboxItem};
use crate::pseudomedusa::PseudoMedusaClient;
use crate::state::AppState;
use crate::{AppError, AppResult};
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
pub struct CreateMinifluxInboxItemRequest {
    pub title: Option<String>,
    pub url: Option<String>,
    pub content: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateMinifluxInboxItemRequest {
    pub title: Option<String>,
    pub url: Option<String>,
    pub content: Option<String>,
}

#[derive(Serialize)]
pub struct MinifluxInboxItemResponse {
    pub id: String,
    pub title: Option<String>,
    pub url: Option<String>,
    pub content: Option<String>,
    pub created_at: String,
}

// ── Source CRUD ────────────────────────────────────────────────────────

pub async fn list_sources(
    State(state): State<AppState>,
    Query(query): Query<std::collections::HashMap<String, String>>,
) -> AppResult<Json<Vec<SourceResponse>>> {
    let notebook_id = query.get("notebook_id").cloned().unwrap_or_default();
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<SourceResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let sources: Vec<SourceResponse> = if notebook_id.is_empty() {
            query_map(
                &conn,
                "SELECT id, notebook_id, title, full_text, raw_text, artifacts, extraction_method,
                 raw_char_count, created_at, updated_at FROM sources
                 ORDER BY updated_at DESC",
                vec![],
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
            )?
        } else {
            query_map(
                &conn,
                "SELECT id, notebook_id, title, full_text, raw_text, artifacts, extraction_method,
                 raw_char_count, created_at, updated_at FROM sources WHERE notebook_id = ?1
                 ORDER BY updated_at DESC",
                vec![box_param(notebook_id.clone())],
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
            )?
        };
        Ok(sources)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn create_source(
    State(state): State<AppState>,
    headers: HeaderMap,
    req: Request,
) -> AppResult<Json<SourceResponse>> {
    let content_type = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");

    // ── Multipart mode: file upload ─────────────────────────────────────
    if content_type.starts_with("multipart/form-data") {
        return create_source_multipart(state.clone(), headers, req).await;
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
) -> AppResult<Json<SourceResponse>> {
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
                        (full_text.clone(), extraction_method, Some(title.clone()), None::<String>)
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

async fn create_source_multipart(
    state: AppState,
    headers: HeaderMap,
    req: Request,
) -> AppResult<Json<SourceResponse>> {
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

    // Neither gateway nor sidecar configured — no ingestion path available.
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
    ).await
}

// ── Multipart parsing ──────────────────────────────────────────────────

#[derive(Clone, Debug)]
pub struct MultipartField {
    pub name: Option<String>,
    pub data: Vec<u8>,
    pub filename: Option<String>,
    pub content_type: Option<String>,
}

fn parse_multipart(body: &[u8], boundary: &str) -> Result<Vec<MultipartField>, String> {
    let boundary = format!("--{}", boundary);
    let mut fields = Vec::new();
    let mut start = 0usize;

    while start < body.len() {
        let rel = body[start..]
            .windows(boundary.len())
            .position(|w| w == boundary.as_bytes());
        let Some(rel) = rel else { break };
        let abs_pos = start + rel;
        start = abs_pos + boundary.len();

        // Skip CRLF after boundary
        if start + 2 <= body.len() && &body[start..start + 2] == b"\r\n" {
            start += 2;
        }

        let end = body[start..]
            .windows(boundary.len())
            .position(|w| w == boundary.as_bytes())
            .map(|p| start + p)
            .unwrap_or(body.len());

        let part = &body[start..end];

        let header_end = part
            .windows(4)
            .position(|w| w == b"\r\n\r\n")
            .map(|p| p + 4)
            .unwrap_or(0);

        let header_str = String::from_utf8_lossy(&part[..header_end]);
        let mut body_data = &part[header_end..];
        if let Some(rest) = body_data.strip_suffix(b"\r\n") {
            body_data = rest;
        }

        let mut name = None;
        let mut filename = None;
        let mut content_type = None;

        for line in header_str.lines() {
            let lower = line.to_lowercase();
            if lower.starts_with("content-disposition:") {
                for part in line.split(';') {
                    let part = part.trim();
                    if let Some(v) = part.strip_prefix("name=") {
                        name = Some(v.trim().trim_matches('"').to_string());
                    } else if let Some(v) = part.strip_prefix("filename=") {
                        filename = Some(v.trim().trim_matches('"').to_string());
                    }
                }
            } else if lower.starts_with("content-type:") {
                content_type = Some(line[13..].trim().to_string());
            }
        }

        fields.push(MultipartField {
            name,
            data: body_data.to_vec(),
            filename,
            content_type,
        });
    }

    Ok(fields)
}

// ── URL ingestion fallback (sidecar) ───────────────────────────────────

async fn fallback_ingest(
    pseudomedusa: PseudoMedusaClient,
    url: &str,
    title: Option<String>,
    full_text: Option<String>,
) -> (Option<String>, Option<String>, Option<String>, Option<String>) {
    match pseudomedusa.ingest_url(url, 50000).await {
        Ok(ingest_result) => {
            let final_title = if title.as_deref().map_or(true, |t| t.is_empty()) {
                if !ingest_result.title.is_empty() {
                    Some(ingest_result.title.clone())
                } else {
                    Some(url.to_string())
                }
            } else {
                title
            };
            (
                Some(ingest_result.markdown),
                Some("pseudomedusa-url".to_string()),
                final_title,
                None,
            )
        }
        Err(e) => {
            eprintln!("PseudoMedusa sidecar URL ingest failed: {e}");
            (full_text, None, title, None)
        }
    }
}

// ── Source persistence ─────────────────────────────────────────────────

async fn persist_source(
    state: AppState,
    notebook_id: String,
    title: Option<String>,
    full_text: Option<String>,
    raw_text: Option<String>,
    extraction_method: Option<String>,
) -> AppResult<Json<SourceResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<SourceResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let id = new_id();
        let now = now_iso();
        let artifacts = serde_json::json!({});
        let raw_char_count = full_text.as_deref().unwrap_or("").len() as i64;

        execute(
            &conn,
            "INSERT INTO sources (id, notebook_id, title, full_text, raw_text, artifacts, extraction_method, raw_char_count, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
            vec![
                box_param(id.clone()),
                box_param(notebook_id.clone()),
                box_param(title.clone()),
                box_param(full_text.clone()),
                box_param(raw_text.clone()),
                box_param(artifacts.to_string()),
                box_param(extraction_method.clone()),
                box_param(raw_char_count),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;

        Ok(SourceResponse {
            id,
            notebook_id: Some(notebook_id),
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

// ── Source get ─────────────────────────────────────────────────────────

pub async fn get_source(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<SourceResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<SourceResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let s: Option<SourceResponse> = crate::db::query_row(
            &conn,
            "SELECT id, notebook_id, title, full_text, raw_text, artifacts, extraction_method, raw_char_count, created_at, updated_at FROM sources WHERE id = ?1",
            vec![box_param(id.clone())],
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
        )?;
        Ok(s)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Source not found".to_string()))?;

    Ok(Json(result))
}

// ── Miniflux Inbox CRUD ──────────────────────────────────────────────────

pub async fn create_miniflux_inbox_item(
    State(state): State<AppState>,
    Json(request): Json<CreateMinifluxInboxItemRequest>,
) -> AppResult<Json<MinifluxInboxItemResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<MinifluxInboxItemResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let id = new_id();
        let now = now_iso();

        execute(
            &conn,
            "INSERT INTO miniflux_inbox_items (id, title, url, content, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5)",
            vec![
                box_param(id.clone()),
                box_param(request.title.clone()),
                box_param(request.url.clone()),
                box_param(request.content.clone()),
                box_param(now.clone()),
            ],
        )?;

        Ok(MinifluxInboxItemResponse {
            id,
            title: request.title,
            url: request.url,
            content: request.content,
            created_at: now,
        })
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn get_miniflux_inbox_item(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<MinifluxInboxItemResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<MinifluxInboxItemResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let item: Option<MinifluxInboxItemResponse> = query_row(
            &conn,
            "SELECT id, title, url, content, created_at FROM miniflux_inbox_items WHERE id = ?1",
            vec![box_param(id.clone())],
            |row| {
                Ok(MinifluxInboxItemResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    title: row.get(1).map_err(|e| e.to_string())?,
                    url: row.get(2).map_err(|e| e.to_string())?,
                    content: row.get(3).map_err(|e| e.to_string())?,
                    created_at: row.get(4).map_err(|e| e.to_string())?,
                })
            },
        )?;
        Ok(item)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Miniflux inbox item not found".to_string()))?;

    Ok(Json(result))
}

pub async fn update_miniflux_inbox_item(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<UpdateMinifluxInboxItemRequest>,
) -> AppResult<Json<MinifluxInboxItemResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<MinifluxInboxItemResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

        if let Some(title) = &request.title {
            execute(
                &conn,
                "UPDATE miniflux_inbox_items SET title = ?1 WHERE id = ?2",
                vec![box_param(title.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(url) = &request.url {
            execute(
                &conn,
                "UPDATE miniflux_inbox_items SET url = ?1 WHERE id = ?2",
                vec![box_param(url.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(content) = &request.content {
            execute(
                &conn,
                "UPDATE miniflux_inbox_items SET content = ?1 WHERE id = ?2",
                vec![box_param(content.clone()), box_param(id.clone())],
            )?;
        }

        let item: Option<MinifluxInboxItemResponse> = query_row(
            &conn,
            "SELECT id, title, url, content, created_at FROM miniflux_inbox_items WHERE id = ?1",
            vec![box_param(id.clone())],
            |row| {
                Ok(MinifluxInboxItemResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    title: row.get(1).map_err(|e| e.to_string())?,
                    url: row.get(2).map_err(|e| e.to_string())?,
                    content: row.get(3).map_err(|e| e.to_string())?,
                    created_at: row.get(4).map_err(|e| e.to_string())?,
                })
            },
        )?;
        Ok(item)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Miniflux inbox item not found".to_string()))?;

    Ok(Json(result))
}

pub async fn delete_miniflux_inbox_item(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let deleted = execute(
            &conn,
            "DELETE FROM miniflux_inbox_items WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(deleted > 0)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    if !result {
        return Err(AppError::NotFound("Miniflux inbox item not found".to_string()));
    }

    Ok(Json(true))
}

// ── Miniflux inbox list ──────────────────────────────────────────────

pub async fn miniflux_inbox(
    State(state): State<AppState>,
    Query(query): Query<std::collections::HashMap<String, String>>,
) -> AppResult<Json<Vec<MinifluxInboxItemResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<MinifluxInboxItemResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let items: Vec<MinifluxInboxItemResponse> = query_map(
            &conn,
            "SELECT id, title, url, content, created_at FROM miniflux_inbox_items ORDER BY created_at DESC",
            vec![],
            |row| {
                Ok(MinifluxInboxItemResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    title: row.get(1).map_err(|e| e.to_string())?,
                    url: row.get(2).map_err(|e| e.to_string())?,
                    content: row.get(3).map_err(|e| e.to_string())?,
                    created_at: row.get(4).map_err(|e| e.to_string())?,
                })
            },
        )?;
        Ok(items)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}
