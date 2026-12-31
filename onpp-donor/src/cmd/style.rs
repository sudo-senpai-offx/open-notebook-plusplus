//! Style scorer CRUD (4a).
//!
//! Data model:
//! - style_profiles: named target style (e.g. "Academic", "Hemingway")
//!   - name is required; description + sample_text optional
//! - style_scores: a scored draft against a profile
//!   - combined_score stored in [0, 1] (matches style_scorer_llm_weight setting)
//!   - breakdown: JSON string of per-metric values (avgSentenceLength, etc.)
//!   - scoring itself (POST /api/style/score) is 4b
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

// ── Profile request/response types ─────────────────────────────────────

#[derive(Serialize)]
pub struct StyleProfileResponse {
    pub id: String,
    pub name: String,
    pub description: String,
    pub sample_text: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct CreateStyleProfileRequest {
    pub name: String,
    pub description: Option<String>,
    pub sample_text: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateStyleProfileRequest {
    pub name: Option<String>,
    pub description: Option<String>,
    pub sample_text: Option<String>,
}

// ── Score request/response types ───────────────────────────────────────

#[derive(Serialize)]
pub struct StyleScoreResponse {
    pub id: String,
    pub profile_id: String,
    pub content: String,
    pub heuristic_score: f64,
    pub llm_score: f64,
    pub combined_score: f64,
    pub breakdown: String,
    pub reasoning: String,
    pub created_at: String,
}

#[derive(Deserialize)]
pub struct ListStyleScoresQuery {
    pub profile_id: String,
}

// ── Helpers ────────────────────────────────────────────────────────────

fn profile_response_from_row(row: &rusqlite::Row<'_>) -> Result<StyleProfileResponse, String> {
    Ok(StyleProfileResponse {
        id: row.get(0).map_err(|e| e.to_string())?,
        name: row.get(1).map_err(|e| e.to_string())?,
        description: row.get(2).map_err(|e| e.to_string())?,
        sample_text: row.get(3).map_err(|e| e.to_string())?,
        created_at: row.get(4).map_err(|e| e.to_string())?,
        updated_at: row.get(5).map_err(|e| e.to_string())?,
    })
}

fn score_response_from_row(row: &rusqlite::Row<'_>) -> Result<StyleScoreResponse, String> {
    Ok(StyleScoreResponse {
        id: row.get(0).map_err(|e| e.to_string())?,
        profile_id: row.get(1).map_err(|e| e.to_string())?,
        content: row.get(2).map_err(|e| e.to_string())?,
        heuristic_score: row.get(3).map_err(|e| e.to_string())?,
        llm_score: row.get(4).map_err(|e| e.to_string())?,
        combined_score: row.get(5).map_err(|e| e.to_string())?,
        breakdown: row.get(6).map_err(|e| e.to_string())?,
        reasoning: row.get(7).map_err(|e| e.to_string())?,
        created_at: row.get(8).map_err(|e| e.to_string())?,
    })
}

fn validate_name(name: &str) -> Result<(), String> {
    let trimmed = name.trim();
    if trimmed.is_empty() {
        return Err("profile name must not be empty".to_string());
    }
    Ok(())
}

// ── Handlers ───────────────────────────────────────────────────────────

/// GET /api/style/profiles — list all style profiles
pub async fn list_profiles(
    State(state): State<AppState>,
) -> AppResult<Json<Vec<StyleProfileResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<StyleProfileResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        query_map(
            &conn,
            "SELECT id, name, description, sample_text, created_at, updated_at
             FROM style_profiles ORDER BY created_at DESC",
            Vec::new(),
            profile_response_from_row,
        )
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// GET /api/style/profiles/{id} — get a single style profile
pub async fn get_profile(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<StyleProfileResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<StyleProfileResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        query_row(
            &conn,
            "SELECT id, name, description, sample_text, created_at, updated_at
             FROM style_profiles WHERE id = ?1",
            vec![box_param(id.clone())],
            profile_response_from_row,
        )
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        Some(p) => Ok(Json(p)),
        None => Err(AppError::NotFound("Profile not found".to_string())),
    }
}

/// POST /api/style/profiles — create a style profile
pub async fn create_profile(
    State(state): State<AppState>,
    Json(request): Json<CreateStyleProfileRequest>,
) -> AppResult<Json<StyleProfileResponse>> {
    validate_name(&request.name).map_err(|e| AppError::BadRequest(e))?;
    let db_path = state.db_path.0.clone();
    let id = new_id();
    let now = now_iso();
    let description = request.description.unwrap_or_default();
    let sample_text = request.sample_text.unwrap_or_default();

    let result = tokio::task::spawn_blocking(move || -> Result<StyleProfileResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        execute(
            &conn,
            "INSERT INTO style_profiles (id, name, description, sample_text, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
            vec![
                box_param(id.clone()),
                box_param(request.name.clone()),
                box_param(description.clone()),
                box_param(sample_text.clone()),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;
        Ok(StyleProfileResponse {
            id,
            name: request.name,
            description,
            sample_text,
            created_at: now.clone(),
            updated_at: now,
        })
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// PUT /api/style/profiles/{id} — update a style profile
pub async fn update_profile(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<UpdateStyleProfileRequest>,
) -> AppResult<Json<StyleProfileResponse>> {
    if let Some(ref name) = request.name {
        validate_name(name).map_err(|e| AppError::BadRequest(e))?;
    }
    let db_path = state.db_path.0.clone();
    let now = now_iso();

    let result = tokio::task::spawn_blocking(move || -> Result<StyleProfileResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

        // Fetch existing profile
        let existing: Option<(String, String, String, String)> = query_row(
            &conn,
            "SELECT id, name, description, sample_text FROM style_profiles WHERE id = ?1",
            vec![box_param(id.clone())],
            |row| {
                Ok((
                    row.get::<_, String>(0).map_err(|e| e.to_string())?,
                    row.get::<_, String>(1).map_err(|e| e.to_string())?,
                    row.get::<_, String>(2).map_err(|e| e.to_string())?,
                    row.get::<_, String>(3).map_err(|e| e.to_string())?,
                ))
            },
        )?;
        let (_old_id, old_name, old_description, old_sample_text) =
            existing.ok_or_else(|| "Profile not found".to_string())?;

        let new_name = request.name.unwrap_or(old_name);
        let new_description = request.description.unwrap_or(old_description);
        let new_sample_text = request.sample_text.unwrap_or(old_sample_text);

        execute(
            &conn,
            "UPDATE style_profiles
             SET name = ?1, description = ?2, sample_text = ?3, updated_at = ?4
             WHERE id = ?5",
            vec![
                box_param(new_name.clone()),
                box_param(new_description.clone()),
                box_param(new_sample_text.clone()),
                box_param(now.clone()),
                box_param(id.clone()),
            ],
        )?;

        Ok(StyleProfileResponse {
            id,
            name: new_name,
            description: new_description,
            sample_text: new_sample_text,
            created_at: now.clone(),
            updated_at: now,
        })
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// DELETE /api/style/profiles/{id} — delete a style profile (cascades to scores)
pub async fn delete_profile(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let rows = execute(
            &conn,
            "DELETE FROM style_profiles WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(rows > 0)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        true => Ok(Json(true)),
        false => Err(AppError::NotFound("Profile not found".to_string())),
    }
}

/// GET /api/style/scores?profile_id={id} — list scores for a profile
pub async fn list_scores(
    State(state): State<AppState>,
    Query(query): Query<ListStyleScoresQuery>,
) -> AppResult<Json<Vec<StyleScoreResponse>>> {
    let db_path = state.db_path.0.clone();
    let profile_id = query.profile_id;
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<StyleScoreResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        query_map(
            &conn,
            "SELECT id, profile_id, content, heuristic_score, llm_score, combined_score,
                    breakdown, reasoning, created_at
             FROM style_scores WHERE profile_id = ?1 ORDER BY created_at DESC",
            vec![box_param(profile_id.clone())],
            score_response_from_row,
        )
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// DELETE /api/style/scores/{id} — delete a score
pub async fn delete_score(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let rows = execute(
            &conn,
            "DELETE FROM style_scores WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(rows > 0)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        true => Ok(Json(true)),
        false => Err(AppError::NotFound("Score not found".to_string())),
    }
}
