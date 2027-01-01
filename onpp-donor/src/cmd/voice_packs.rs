//! Voice packs CRUD (voice-packs page).
//!
//! Data model:
//! - voice_packs: TTS voice pack metadata (name, voice_id, language, gender, sample_text)
//!
//! NOTE: Actual TTS synthesis requires the PseudoMedusa gateway binary which
//! is not built in this environment. This endpoint only manages voice pack
//! metadata — synthesis itself is gateway-blocked and not available.
//!
//! Auth required — matches /api/podcasts and /api/storytelling.

use axum::{
    extract::{Path, State, Query},
    Json,
};
use crate::db::{box_param, execute, new_id, now_iso, query_map, query_row, DbPath};
use crate::state::AppState;
use crate::{AppError, AppResult};
use serde::{Deserialize, Serialize};
use std::sync::Arc;

// ── Request / response types ────────────────────────────────────────────

#[derive(Serialize)]
pub struct VoicePackResponse {
    pub id: String,
    pub name: String,
    pub description: String,
    pub voice_id: String,
    pub language: String,
    pub gender: String,
    pub sample_text: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct CreateVoicePackRequest {
    pub name: String,
    pub description: Option<String>,
    pub voice_id: String,
    pub language: Option<String>,
    pub gender: Option<String>,
    pub sample_text: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateVoicePackRequest {
    pub name: Option<String>,
    pub description: Option<String>,
    pub voice_id: Option<String>,
    pub language: Option<String>,
    pub gender: Option<String>,
    pub sample_text: Option<String>,
}

#[derive(Deserialize)]
pub struct ListVoicePacksQuery {
    pub language: Option<String>,
    pub gender: Option<String>,
}

// ── Handlers ────────────────────────────────────────────────────────────

/// GET /api/voice-packs — list voice packs
pub async fn list_voice_packs(
    State(state): State<AppState>,
    Query(query): Query<ListVoicePacksQuery>,
) -> AppResult<Json<Vec<VoicePackResponse>>> {
    let db_path = state.db_path.0.clone();
    let language = query.language.clone();
    let gender = query.gender.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Vec<VoicePackResponse>, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            let mut sql = String::from(
                "SELECT id, name, description, voice_id, language, gender, sample_text, created_at, updated_at
                 FROM voice_packs",
            );
            let mut params: Vec<Box<dyn rusqlite::ToSql + Send>> = Vec::new();
            let mut conditions: Vec<String> = Vec::new();

            if let Some(ref lang) = language {
                let idx = params.len() + 1;
                conditions.push(format!("language = ?{idx}"));
                params.push(box_param(lang.clone()));
            }
            if let Some(ref gender_val) = gender {
                let idx = params.len() + 1;
                conditions.push(format!("gender = ?{idx}"));
                params.push(box_param(gender_val.clone()));
            }

            if !conditions.is_empty() {
                sql.push_str(" WHERE ");
                sql.push_str(&conditions.join(" AND "));
            }
            sql.push_str(" ORDER BY name ASC");

            let packs: Vec<VoicePackResponse> = query_map(
                &conn,
                &sql,
                params,
                |row| {
                    Ok(VoicePackResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        name: row.get(1).map_err(|e| e.to_string())?,
                        description: row.get(2).map_err(|e| e.to_string())?,
                        voice_id: row.get(3).map_err(|e| e.to_string())?,
                        language: row.get(4).map_err(|e| e.to_string())?,
                        gender: row.get(5).map_err(|e| e.to_string())?,
                        sample_text: row.get(6).map_err(|e| e.to_string())?,
                        created_at: row.get(7).map_err(|e| e.to_string())?,
                        updated_at: row.get(8).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            Ok(packs)
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// POST /api/voice-packs — create a voice pack
pub async fn create_voice_pack(
    State(state): State<AppState>,
    Json(payload): Json<CreateVoicePackRequest>,
) -> AppResult<Json<VoicePackResponse>> {
    let db_path = state.db_path.0.clone();
    let id = new_id();
    let now = now_iso();
    let name = payload.name.clone();
    let description = payload.description.clone();
    let voice_id = payload.voice_id.clone();
    let language = payload.language.clone().unwrap_or_else(|| "en".to_string());
    let gender = payload.gender.clone().unwrap_or_else(|| "neutral".to_string());
    let sample_text = payload.sample_text.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<VoicePackResponse, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            execute(
                &conn,
                "INSERT INTO voice_packs (id, name, description, voice_id, language, gender, sample_text, created_at, updated_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
                vec![
                    box_param(id.clone()),
                    box_param(name.clone()),
                    box_param(description.clone().unwrap_or_default()),
                    box_param(voice_id.clone()),
                    box_param(language.clone()),
                    box_param(gender.clone()),
                    box_param(sample_text.clone().unwrap_or_default()),
                    box_param(now.clone()),
                    box_param(now.clone()),
                ],
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            Ok(VoicePackResponse {
                id,
                name,
                description: description.unwrap_or_default(),
                voice_id,
                language,
                gender,
                sample_text: sample_text.unwrap_or_default(),
                created_at: now.clone(),
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// GET /api/voice-packs/{id} — get a voice pack
pub async fn get_voice_pack(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<VoicePackResponse>> {
    let db_path = state.db_path.0.clone();
    let id_for_error = id.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Option<VoicePackResponse>, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;
            query_row(
                &conn,
                "SELECT id, name, description, voice_id, language, gender, sample_text, created_at, updated_at
                 FROM voice_packs WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok(VoicePackResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        name: row.get(1).map_err(|e| e.to_string())?,
                        description: row.get(2).map_err(|e| e.to_string())?,
                        voice_id: row.get(3).map_err(|e| e.to_string())?,
                        language: row.get(4).map_err(|e| e.to_string())?,
                        gender: row.get(5).map_err(|e| e.to_string())?,
                        sample_text: row.get(6).map_err(|e| e.to_string())?,
                        created_at: row.get(7).map_err(|e| e.to_string())?,
                        updated_at: row.get(8).map_err(|e| e.to_string())?,
                    })
                },
            )
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        Some(p) => Ok(Json(p)),
        None => Err(AppError::NotFound(format!("voice pack {id_for_error} not found"))),
    }
}

/// PUT /api/voice-packs/{id} — update a voice pack
pub async fn update_voice_pack(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(payload): Json<UpdateVoicePackRequest>,
) -> AppResult<Json<VoicePackResponse>> {
    let db_path = state.db_path.0.clone();
    let now = now_iso();
    let name = payload.name.clone();
    let description = payload.description.clone();
    let voice_id = payload.voice_id.clone();
    let language = payload.language.clone();
    let gender = payload.gender.clone();
    let sample_text = payload.sample_text.clone();
    let id_for_error = id.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<VoicePackResponse, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            let existing = query_row(
                &conn,
                "SELECT id, name, description, voice_id, language, gender, sample_text, created_at, updated_at
                 FROM voice_packs WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok(VoicePackResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        name: row.get(1).map_err(|e| e.to_string())?,
                        description: row.get(2).map_err(|e| e.to_string())?,
                        voice_id: row.get(3).map_err(|e| e.to_string())?,
                        language: row.get(4).map_err(|e| e.to_string())?,
                        gender: row.get(5).map_err(|e| e.to_string())?,
                        sample_text: row.get(6).map_err(|e| e.to_string())?,
                        created_at: row.get(7).map_err(|e| e.to_string())?,
                        updated_at: row.get(8).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| e.to_string())?
            .ok_or_else(|| format!("voice pack {id_for_error} not found"))?;

            let name_val = name.unwrap_or(existing.name);
            let description_val = description.unwrap_or(existing.description);
            let voice_id_val = voice_id.unwrap_or(existing.voice_id);
            let language_val = language.unwrap_or(existing.language);
            let gender_val = gender.unwrap_or(existing.gender);
            let sample_text_val = sample_text.unwrap_or(existing.sample_text);

            execute(
                &conn,
                "UPDATE voice_packs
                 SET name = ?1, description = ?2, voice_id = ?3, language = ?4, gender = ?5,
                     sample_text = ?6, updated_at = ?7
                 WHERE id = ?8",
                vec![
                    box_param(name_val.clone()),
                    box_param(description_val.clone()),
                    box_param(voice_id_val.clone()),
                    box_param(language_val.clone()),
                    box_param(gender_val.clone()),
                    box_param(sample_text_val.clone()),
                    box_param(now.clone()),
                    box_param(id.clone()),
                ],
            )
            .map_err(|e| e.to_string())?;

            Ok(VoicePackResponse {
                id,
                name: name_val,
                description: description_val,
                voice_id: voice_id_val,
                language: language_val,
                gender: gender_val,
                sample_text: sample_text_val,
                created_at: existing.created_at,
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// DELETE /api/voice-packs/{id} — delete a voice pack
pub async fn delete_voice_pack(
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
                "DELETE FROM voice_packs WHERE id = ?1",
                vec![box_param(id.clone())],
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            if rows == 0 {
                return Err(AppError::NotFound(format!("voice pack {id} not found")));
            }

            Ok(serde_json::json!({"deleted": true}))
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}
