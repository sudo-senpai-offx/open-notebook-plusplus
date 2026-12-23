//! Source commands — list sources, get source, create source.
//! Ported from Tauri cmd/sources.rs

use axum::{extract::{State, Path, Query}, Json};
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
    Json(request): Json<CreateSourceRequest>,
) -> crate::AppResult<Json<SourceResponse>> {
    let notebook_id = request.notebook_id.clone();
    let title = request.title.clone();
    let full_text = request.full_text.clone();
    let raw_text = request.raw_text.clone();
    let extraction_method = request.extraction_method.clone();
    let url = request.url.clone();
    let db_path = state.db_path.0.clone();
    let pseudomedusa = state.pseudomedusa.clone();

    // If URL ingestion requested and no full_text provided, fetch via PseudoMedusa
    let (full_text, extraction_method, title) =
        if url.as_deref().map(|u| !u.is_empty()).unwrap_or(false) && full_text.is_none() {
            if !pseudomedusa.is_configured() {
                return Err(AppError::BadRequest(
                    "URL ingestion requires PseudoMedusa sidecar (PSEUDOMEDUSA_URL)".into(),
                ));
            }
            let ingested = pseudomedusa
                .ingest_url(&url.as_deref().unwrap(), 100_000)
                .await
                .map_err(AppError::BadRequest)?;
            (
                Some(ingested.markdown),
                Some("pseudomedusa-url".to_string()),
                if title.is_empty() {
                    Some(ingested.title)
                } else {
                    Some(title)
                },
            )
        } else {
            (full_text, extraction_method, Some(title))
        };

    let result = tokio::task::spawn_blocking(move || -> Result<SourceResponse, String> {
        let notebook_id_for_response = notebook_id.clone();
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
