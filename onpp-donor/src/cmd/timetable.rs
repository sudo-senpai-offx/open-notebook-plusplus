//! Timetable blocks CRUD (6a).
//!
//! Data model:
//! - timetable_blocks: scheduled study/flashcard/assessment/break blocks
//!
//! Auth required — not in is_public, matching /api/podcasts and /api/storytelling.

use axum::{
    extract::{Path, State, Query},
    Json,
};
use crate::db::{box_param, execute, new_id, now_iso, query_map, query_row, DbPath};
use crate::state::AppState;
use crate::{AppError, AppResult};
use serde::{Deserialize, Serialize};
use std::sync::Arc;

// ── Timetable block request/response types ──────────────────────────────

#[derive(Serialize)]
pub struct TimetableBlockResponse {
    pub id: String,
    pub notebook_id: Option<String>,
    pub title: String,
    pub activity_type: String,
    pub field: Option<String>,
    pub start_time: String,
    pub end_time: String,
    pub is_high_intensity: bool,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct CreateTimetableBlockRequest {
    pub notebook_id: Option<String>,
    pub title: String,
    pub activity_type: Option<String>,
    pub field: Option<String>,
    pub start_time: String,
    pub end_time: String,
    pub is_high_intensity: Option<bool>,
}

#[derive(Deserialize)]
pub struct UpdateTimetableBlockRequest {
    pub title: Option<String>,
    pub activity_type: Option<String>,
    pub field: Option<String>,
    pub start_time: Option<String>,
    pub end_time: Option<String>,
    pub is_high_intensity: Option<Option<bool>>,
}

#[derive(Deserialize)]
pub struct ListTimetableBlocksQuery {
    pub date: Option<String>,
    pub notebook_id: Option<String>,
}

// ── Burnout check ───────────────────────────────────────────────────────

#[derive(Deserialize)]
pub struct BurnoutCheckQuery {
    pub date: String,
}

#[derive(Serialize)]
pub struct BurnoutCheckResponse {
    pub date: String,
    pub high_intensity_minutes: i32,
    pub over_limit: bool,
}

// ── Helpers ─────────────────────────────────────────────────────────────

fn row_to_block(row: &rusqlite::Row) -> Result<TimetableBlockResponse, String> {
    Ok(TimetableBlockResponse {
        id: row.get(0).map_err(|e| e.to_string())?,
        notebook_id: row.get::<_, Option<String>>(1).unwrap_or(None),
        title: row.get(2).map_err(|e| e.to_string())?,
        activity_type: row.get(3).map_err(|e| e.to_string())?,
        field: row.get::<_, Option<String>>(4).unwrap_or(None),
        start_time: row.get(5).map_err(|e| e.to_string())?,
        end_time: row.get(6).map_err(|e| e.to_string())?,
        is_high_intensity: row.get::<_, i32>(7).map_err(|e| e.to_string())? != 0,
        created_at: row.get(8).map_err(|e| e.to_string())?,
        updated_at: row.get(9).map_err(|e| e.to_string())?,
    })
}

// ── Handlers ────────────────────────────────────────────────────────────

pub async fn list_timetable_blocks(
    State(state): State<AppState>,
    Query(query): Query<ListTimetableBlocksQuery>,
) -> AppResult<Json<Vec<TimetableBlockResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Vec<TimetableBlockResponse>, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            let mut sql = String::from(
                "SELECT id, notebook_id, title, activity_type, field, start_time, end_time,
                 is_high_intensity, created_at, updated_at
                 FROM timetable_blocks",
            );
            let mut params: Vec<Box<dyn rusqlite::ToSql + Send>> = Vec::new();
            let mut conditions: Vec<String> = Vec::new();

            if let Some(ref date) = query.date {
                let idx = params.len() + 1;
                conditions.push(format!("date(start_time) = date(?{idx})"));
                params.push(box_param(date.clone()));
            }
            if let Some(ref notebook_id) = query.notebook_id {
                let idx = params.len() + 1;
                conditions.push(format!("notebook_id = ?{idx}"));
                params.push(box_param(notebook_id.clone()));
            }

            if !conditions.is_empty() {
                sql.push_str(" WHERE ");
                sql.push_str(&conditions.join(" AND "));
            }
            sql.push_str(" ORDER BY start_time ASC");

            let blocks: Vec<TimetableBlockResponse> = query_map(
                &conn,
                &sql,
                params,
                |row| row_to_block(row),
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            Ok(blocks)
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

pub async fn create_timetable_block(
    State(state): State<AppState>,
    Json(payload): Json<CreateTimetableBlockRequest>,
) -> AppResult<Json<TimetableBlockResponse>> {
    let db_path = state.db_path.0.clone();
    let id = new_id();
    let now = now_iso();
    let activity_type = payload.activity_type.clone().unwrap_or_else(|| "study".to_string());
    let is_high_intensity = payload.is_high_intensity.unwrap_or(false);
    let result = tokio::task::spawn_blocking(
        move || -> Result<TimetableBlockResponse, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            execute(
                &conn,
                "INSERT INTO timetable_blocks (id, notebook_id, title, activity_type, field, start_time, end_time, is_high_intensity, created_at, updated_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
                vec![
                    box_param(id.clone()),
                    box_param(payload.notebook_id.clone()),
                    box_param(payload.title.clone()),
                    box_param(activity_type.clone()),
                    box_param(payload.field.clone()),
                    box_param(payload.start_time.clone()),
                    box_param(payload.end_time.clone()),
                    box_param(is_high_intensity as i32),
                    box_param(now.clone()),
                    box_param(now.clone()),
                ],
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            Ok(TimetableBlockResponse {
                id,
                notebook_id: payload.notebook_id,
                title: payload.title,
                activity_type,
                field: payload.field,
                start_time: payload.start_time,
                end_time: payload.end_time,
                is_high_intensity,
                created_at: now.clone(),
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

pub async fn get_timetable_block(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<TimetableBlockResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<TimetableBlockResponse, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            let block: TimetableBlockResponse = query_row(
                &conn,
                "SELECT id, notebook_id, title, activity_type, field, start_time, end_time,
                 is_high_intensity, created_at, updated_at
                 FROM timetable_blocks WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| row_to_block(row),
            )
            .map_err(|e| AppError::Internal(e.to_string()))?
            .ok_or_else(|| AppError::NotFound(format!("timetable block {id} not found")))?;

            Ok(block)
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

pub async fn update_timetable_block(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(payload): Json<UpdateTimetableBlockRequest>,
) -> AppResult<Json<TimetableBlockResponse>> {
    let db_path = state.db_path.0.clone();
    let now = now_iso();
    let result = tokio::task::spawn_blocking(
        move || -> Result<TimetableBlockResponse, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            // Fetch existing block
            let existing: TimetableBlockResponse = query_row(
                &conn,
                "SELECT id, notebook_id, title, activity_type, field, start_time, end_time,
                 is_high_intensity, created_at, updated_at
                 FROM timetable_blocks WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| row_to_block(row),
            )
            .map_err(|e| AppError::Internal(e.to_string()))?
            .ok_or_else(|| AppError::NotFound(format!("timetable block {id} not found")))?;

            let title = payload.title.unwrap_or(existing.title);
            let activity_type = payload.activity_type.unwrap_or(existing.activity_type);
            let field = payload.field.or(existing.field);
            let start_time = payload.start_time.unwrap_or(existing.start_time);
            let end_time = payload.end_time.unwrap_or(existing.end_time);
            let is_high_intensity = payload
                .is_high_intensity
                .flatten()
                .unwrap_or(existing.is_high_intensity);

            execute(
                &conn,
                "UPDATE timetable_blocks
                 SET title = ?1, activity_type = ?2, field = ?3, start_time = ?4, end_time = ?5,
                     is_high_intensity = ?6, updated_at = ?7
                 WHERE id = ?8",
                vec![
                    box_param(title.clone()),
                    box_param(activity_type.clone()),
                    box_param(field.clone()),
                    box_param(start_time.clone()),
                    box_param(end_time.clone()),
                    box_param(is_high_intensity as i32),
                    box_param(now.clone()),
                    box_param(id.clone()),
                ],
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            Ok(TimetableBlockResponse {
                id,
                notebook_id: existing.notebook_id,
                title,
                activity_type,
                field,
                start_time,
                end_time,
                is_high_intensity,
                created_at: existing.created_at,
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

pub async fn delete_timetable_block(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<serde_json::Value>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<serde_json::Value, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            let rows = execute(
                &conn,
                "DELETE FROM timetable_blocks WHERE id = ?1",
                vec![box_param(id.clone())],
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            if rows == 0 {
                return Err(AppError::NotFound(format!("timetable block {id} not found")));
            }

            Ok(serde_json::json!({"deleted": true}))
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

pub async fn burnout_check(
    State(state): State<AppState>,
    Query(query): Query<BurnoutCheckQuery>,
) -> AppResult<Json<BurnoutCheckResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<BurnoutCheckResponse, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            let high_intensity_minutes: i32 = query_row(
                &conn,
                "SELECT COALESCE(SUM(
                    (julianday(end_time) - julianday(start_time)) * 24 * 60
                ), 0)
                 FROM timetable_blocks
                 WHERE date(start_time) = date(?1)
                 AND is_high_intensity = 1",
                vec![box_param(query.date.clone())],
                |row| row.get(0).map_err(|e| e.to_string()),
            )
            .map_err(|e| AppError::Internal(e.to_string()))?
            .unwrap_or(0);

            // Burnout guardrail: warn when high-intensity focus exceeds 6 hours (360 minutes) per day
            let over_limit = high_intensity_minutes > 360;

            Ok(BurnoutCheckResponse {
                date: query.date,
                high_intensity_minutes,
                over_limit,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}
