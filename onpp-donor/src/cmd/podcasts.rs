//! Podcasts and episodes CRUD.
//!
//! 2a scope: podcasts + episodes CRUD.
//! 2b scope: episode generation via LLM provider chain.
//! 2d scope: audio/TTS (gateway-blocked). Episodes are text-only.
//! Episodes belong to a podcast via podcast_id FK with ON DELETE CASCADE.

use axum::{
    extract::{Path, State, Query},
    Json,
};
use crate::db::{box_param, execute, new_id, now_iso, query_map, query_row, DbPath};
use crate::providers::ProviderRegistry;
use crate::state::AppState;
use crate::{AppError, AppResult};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::sync::Arc;

// ── Podcast request/response types ─────────────────────────────────────

#[derive(Serialize)]
pub struct PodcastResponse {
    pub id: String,
    pub notebook_id: Option<String>,
    pub title: String,
    pub description: String,
    pub created_at: String,
    pub updated_at: String,
    pub episode_count: i32,
}

#[derive(Deserialize)]
pub struct CreatePodcastRequest {
    pub title: String,
    pub description: Option<String>,
    pub notebook_id: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdatePodcastRequest {
    pub title: Option<String>,
    pub description: Option<String>,
    pub notebook_id: Option<String>,
}

#[derive(Deserialize)]
pub struct ListPodcastsQuery {
    pub notebook_id: Option<String>,
}

// ── Episode request/response types ─────────────────────────────────────

#[derive(Serialize)]
pub struct EpisodeResponse {
    pub id: String,
    pub podcast_id: String,
    pub title: String,
    pub transcript: String,
    pub episode_profile_id: Option<String>,
    pub outline: Option<String>,
    pub status: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct CreateEpisodeRequest {
    pub title: String,
    pub transcript: Option<String>,
    pub episode_profile_id: Option<String>,
    pub outline: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateEpisodeRequest {
    pub title: Option<String>,
    pub transcript: Option<String>,
    pub episode_profile_id: Option<String>,
    pub outline: Option<String>,
    pub status: Option<String>,
}

fn podcast_response_from_row(
    row: &rusqlite::Row<'_>,
) -> Result<PodcastResponse, String> {
    Ok(PodcastResponse {
        id: row.get(0).map_err(|e| e.to_string())?,
        notebook_id: row.get(1).map_err(|e| e.to_string())?,
        title: row.get(2).map_err(|e| e.to_string())?,
        description: row.get(3).map_err(|e| e.to_string())?,
        created_at: row.get(4).map_err(|e| e.to_string())?,
        updated_at: row.get(5).map_err(|e| e.to_string())?,
        episode_count: row.get(6).map_err(|e| e.to_string())?,
    })
}

fn fetch_podcast_response(
    conn: &rusqlite::Connection,
    id: &str,
) -> Result<Option<PodcastResponse>, String> {
    query_row(
        conn,
        "SELECT p.id, p.notebook_id, p.title, p.description, p.created_at, p.updated_at,
                (SELECT COUNT(*) FROM episodes e WHERE e.podcast_id = p.id)
         FROM podcasts p WHERE p.id = ?1",
        vec![box_param(id.to_string())],
        |row| podcast_response_from_row(row),
    )
}

// ── Podcast CRUD ──────────────────────────────────────────────────────

pub async fn list_podcasts(
    State(state): State<AppState>,
    Query(query): Query<ListPodcastsQuery>,
) -> AppResult<Json<Vec<PodcastResponse>>> {
    let db_path = state.db_path.0.clone();
    let notebook_filter = query.notebook_id.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<PodcastResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let (sql, params) = match &notebook_filter {
            Some(nb) => (
                "SELECT p.id, p.notebook_id, p.title, p.description, p.created_at, p.updated_at,
                        (SELECT COUNT(*) FROM episodes e WHERE e.podcast_id = p.id)
                 FROM podcasts p WHERE p.notebook_id = ?1
                 ORDER BY p.updated_at DESC",
                vec![box_param(nb.clone())],
            ),
            None => (
                "SELECT p.id, p.notebook_id, p.title, p.description, p.created_at, p.updated_at,
                        (SELECT COUNT(*) FROM episodes e WHERE e.podcast_id = p.id)
                 FROM podcasts p ORDER BY p.updated_at DESC",
                vec![],
            ),
        };
        query_map(&conn, sql, params, |row| podcast_response_from_row(row))
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;
    Ok(Json(result))
}

pub async fn get_podcast(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<PodcastResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<PodcastResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        fetch_podcast_response(&conn, &id)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Podcast not found".to_string()))?;
    Ok(Json(result))
}

pub async fn create_podcast(
    State(state): State<AppState>,
    Json(request): Json<CreatePodcastRequest>,
) -> AppResult<Json<PodcastResponse>> {
    if request.title.trim().is_empty() {
        return Err(AppError::BadRequest("title is required".to_string()));
    }
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<PodcastResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let id = new_id();
        let now = now_iso();
        execute(
            &conn,
            "INSERT INTO podcasts (id, notebook_id, title, description, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
            vec![
                box_param(id.clone()),
                box_param(request.notebook_id.clone()),
                box_param(request.title.clone()),
                box_param(request.description.clone().unwrap_or_default()),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;
        Ok(PodcastResponse {
            id,
            notebook_id: request.notebook_id,
            title: request.title,
            description: request.description.unwrap_or_default(),
            created_at: now.clone(),
            updated_at: now,
            episode_count: 0,
        })
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;
    Ok(Json(result))
}

pub async fn update_podcast(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<UpdatePodcastRequest>,
) -> AppResult<Json<PodcastResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<PodcastResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let now = now_iso();

        // Verify podcast exists first — turns a silent no-op update into a 404.
        let exists: Option<i32> = query_row(
            &conn,
            "SELECT 1 FROM podcasts WHERE id = ?1",
            vec![box_param(id.clone())],
            |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
        )?;
        if exists.is_none() {
            return Ok(None);
        }

        if let Some(title) = &request.title {
            if title.trim().is_empty() {
                return Err("title cannot be empty".to_string());
            }
            execute(
                &conn,
                "UPDATE podcasts SET title = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(title.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(description) = &request.description {
            execute(
                &conn,
                "UPDATE podcasts SET description = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(description.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(notebook_id) = &request.notebook_id {
            execute(
                &conn,
                "UPDATE podcasts SET notebook_id = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(notebook_id.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }

        fetch_podcast_response(&conn, &id)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Podcast not found".to_string()))?;
    Ok(Json(result))
}

pub async fn delete_podcast(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let deleted = execute(
            &conn,
            "DELETE FROM podcasts WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(deleted > 0)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    if !result {
        return Err(AppError::NotFound("Podcast not found".to_string()));
    }
    Ok(Json(true))
}

// ── Episode CRUD ──────────────────────────────────────────────────────

fn episode_response_from_row(
    row: &rusqlite::Row<'_>,
) -> Result<EpisodeResponse, String> {
    Ok(EpisodeResponse {
        id: row.get(0).map_err(|e| e.to_string())?,
        podcast_id: row.get(1).map_err(|e| e.to_string())?,
        title: row.get(2).map_err(|e| e.to_string())?,
        transcript: row.get(3).map_err(|e| e.to_string())?,
        episode_profile_id: row.get(4).map_err(|e| e.to_string())?,
        outline: row.get(5).map_err(|e| e.to_string())?,
        status: row.get(6).map_err(|e| e.to_string())?,
        created_at: row.get(7).map_err(|e| e.to_string())?,
        updated_at: row.get(8).map_err(|e| e.to_string())?,
    })
}

pub async fn list_episodes(
    State(state): State<AppState>,
    Path(podcast_id): Path<String>,
) -> AppResult<Json<Vec<EpisodeResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<EpisodeResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        query_map(
            &conn,
            "SELECT id, podcast_id, title, transcript, episode_profile_id, outline, status, created_at, updated_at
             FROM episodes WHERE podcast_id = ?1 ORDER BY created_at DESC",
            vec![box_param(podcast_id.clone())],
            episode_response_from_row,
        )
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;
    Ok(Json(result))
}

pub async fn get_episode(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<EpisodeResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<EpisodeResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        query_row(
            &conn,
            "SELECT id, podcast_id, title, transcript, episode_profile_id, outline, status, created_at, updated_at
             FROM episodes WHERE id = ?1",
            vec![box_param(id.clone())],
            episode_response_from_row,
        )
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Episode not found".to_string()))?;
    Ok(Json(result))
}

pub async fn create_episode(
    State(state): State<AppState>,
    Path(podcast_id): Path<String>,
    Json(request): Json<CreateEpisodeRequest>,
) -> AppResult<Json<EpisodeResponse>> {
    if request.title.trim().is_empty() {
        return Err(AppError::BadRequest("title is required".to_string()));
    }
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<EpisodeResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

        // Podcast must exist — explicit check gives 404 instead of FK error → 500.
        let podcast_exists: Option<i32> = query_row(
            &conn,
            "SELECT 1 FROM podcasts WHERE id = ?1",
            vec![box_param(podcast_id.clone())],
            |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
        )?;
        if podcast_exists.is_none() {
            return Ok(None);
        }

        let id = new_id();
        let now = now_iso();
        execute(
            &conn,
            "INSERT INTO episodes (id, podcast_id, title, transcript, episode_profile_id, outline, status, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            vec![
                box_param(id.clone()),
                box_param(podcast_id.clone()),
                box_param(request.title.clone()),
                box_param(request.transcript.clone().unwrap_or_default()),
                box_param(request.episode_profile_id.clone()),
                box_param(request.outline.clone()),
                box_param("draft".to_string()),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;
        Ok(Some(EpisodeResponse {
            id,
            podcast_id,
            title: request.title,
            transcript: request.transcript.unwrap_or_default(),
            episode_profile_id: request.episode_profile_id,
            outline: request.outline,
            status: "draft".to_string(),
            created_at: now.clone(),
            updated_at: now,
        }))
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Podcast not found".to_string()))?;
    Ok(Json(result))
}

pub async fn update_episode(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<UpdateEpisodeRequest>,
) -> AppResult<Json<EpisodeResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<EpisodeResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let now = now_iso();

        let exists: Option<i32> = query_row(
            &conn,
            "SELECT 1 FROM episodes WHERE id = ?1",
            vec![box_param(id.clone())],
            |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
        )?;
        if exists.is_none() {
            return Ok(None);
        }

        if let Some(title) = &request.title {
            if title.trim().is_empty() {
                return Err("title cannot be empty".to_string());
            }
            execute(
                &conn,
                "UPDATE episodes SET title = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(title.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(transcript) = &request.transcript {
            execute(
                &conn,
                "UPDATE episodes SET transcript = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(transcript.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(ep) = &request.episode_profile_id {
            execute(
                &conn,
                "UPDATE episodes SET episode_profile_id = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(ep.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(outline) = &request.outline {
            execute(
                &conn,
                "UPDATE episodes SET outline = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(outline.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(status) = &request.status {
            execute(
                &conn,
                "UPDATE episodes SET status = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(status.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }

        query_row(
            &conn,
            "SELECT id, podcast_id, title, transcript, episode_profile_id, outline, status, created_at, updated_at
             FROM episodes WHERE id = ?1",
            vec![box_param(id.clone())],
            episode_response_from_row,
        )
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Episode not found".to_string()))?;
    Ok(Json(result))
}

pub async fn delete_episode(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let deleted = execute(
            &conn,
            "DELETE FROM episodes WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(deleted > 0)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    if !result {
        return Err(AppError::NotFound("Episode not found".to_string()));
    }
    Ok(Json(true))
}

// ── Episode generation (2b) ───────────────────────────────────────────

#[derive(Deserialize)]
pub struct GenerateOutlineRequest {
    /// Optional model override: "provider:model" or just "provider".
    /// If omitted, uses the episode profile's outline_llm.
    pub model_override: Option<String>,
}

#[derive(Serialize)]
pub struct GenerateOutlineResponse {
    pub id: String,
    pub podcast_id: String,
    pub title: String,
    pub transcript: String,
    pub episode_profile_id: Option<String>,
    pub outline: Option<String>,
    pub status: String,
    pub created_at: String,
    pub updated_at: String,
}

fn resolve_outline_model(
    profile_outline_llm: &Option<String>,
    model_override: &Option<String>,
) -> (Option<String>, Option<String>) {
    // model_override takes priority; otherwise fall back to profile's outline_llm.
    // Format: "provider:model" or just "provider".
    let val = model_override.as_ref().or(profile_outline_llm.as_ref());
    match val {
        Some(v) => {
            if let Some((provider, model)) = v.split_once(':') {
                (Some(provider.to_string()), Some(model.to_string()))
            } else {
                (Some(v.clone()), None)
            }
        }
        None => (None, None),
    }
}

fn build_outline_prompt(
    episode_title: &str,
    num_segments: i32,
    default_briefing: &str,
    language: &str,
) -> String {
    format!(
        "You are planning an educational podcast episode for a student.\n\n\
         Topic: {title}\n\
         Number of segments: {segments}\n\
         Briefing: {briefing}\n\
         Language: {lang}\n\n\
         Return a JSON object with a \"segments\" array. Each segment has \"title\" (short) and \"content\" (2-3 sentences describing what this segment covers).\n\
         Return ONLY valid JSON. No prose, no markdown fences.\n",
        title = episode_title,
        segments = num_segments,
        briefing = default_briefing,
        lang = language,
    )
}

fn validate_outline_json(response: &str) -> Result<Value, String> {
    let parsed: Value = serde_json::from_str(response)
        .map_err(|e| format!("Provider returned invalid JSON: {e}"))?;
    let segments = parsed
        .get("segments")
        .and_then(|v| v.as_array())
        .ok_or_else(|| "Outline JSON missing 'segments' array".to_string())?;
    for seg in segments {
        if seg.get("title").and_then(|v| v.as_str()).is_none()
            || seg.get("content").and_then(|v| v.as_str()).is_none()
        {
            return Err("Outline segment missing 'title' or 'content'".to_string());
        }
    }
    Ok(parsed)
}

pub async fn generate_outline(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<GenerateOutlineRequest>,
) -> AppResult<Json<GenerateOutlineResponse>> {
    let db_path = state.db_path.0.clone();
    let providers = Arc::clone(&state.providers);
    let episode_id = id.clone();

    // ── Phase 1: Fetch episode + profile, resolve provider, build prompt (DB, sync) ──
    let (prompt, profile_id, requested_provider, requested_model) = {
        let result = tokio::task::spawn_blocking(move || -> Result<(String, String, Option<String>, Option<String>), String> {
            let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

            // Fetch episode
            let episode: Option<(String, String, Option<String>)> = query_row(
                &conn,
                "SELECT id, title, episode_profile_id FROM episodes WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok((
                        row.get::<_, String>(0).map_err(|e| e.to_string())?,
                        row.get::<_, String>(1).map_err(|e| e.to_string())?,
                        row.get::<_, Option<String>>(2).map_err(|e| e.to_string())?,
                    ))
                },
            )?;
            let (_ep_id, ep_title, ep_profile_id) = match episode {
                Some(e) => e,
                None => return Err("NOT_FOUND: Episode not found".to_string()),
            };

            // Episode must have a profile set
            let profile_id = ep_profile_id
                .ok_or_else(|| "BAD_REQUEST: episode must have an episode_profile_id set before generating an outline".to_string())?;

            // Fetch episode profile
            let profile: Option<(Option<String>, String, i32, String)> = query_row(
                &conn,
                "SELECT outline_llm, default_briefing, num_segments, language FROM episode_profiles WHERE id = ?1",
                vec![box_param(profile_id.clone())],
                |row| {
                    Ok((
                        row.get::<_, Option<String>>(0).map_err(|e| e.to_string())?,
                        row.get::<_, String>(1).map_err(|e| e.to_string())?,
                        row.get::<_, i32>(2).map_err(|e| e.to_string())?,
                        row.get::<_, String>(3).map_err(|e| e.to_string())?,
                    ))
                },
            )?;
            let (outline_llm, default_briefing, num_segments, language) = match profile {
                Some(p) => p,
                None => return Err(format!("NOT_FOUND: Episode profile '{profile_id}' not found")),
            };

            // Resolve provider/model from profile's outline_llm or request override
            let (requested_provider, requested_model) = resolve_outline_model(&outline_llm, &request.model_override);

            // Build prompt
            let prompt = build_outline_prompt(&ep_title, num_segments, &default_briefing, &language);

            Ok((prompt, profile_id, requested_provider, requested_model))
        }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?;

        match result {
            Ok(v) => v,
            Err(e) => {
                if let Some(msg) = e.strip_prefix("BAD_REQUEST:") {
                    return Err(AppError::BadRequest(msg.to_string()));
                } else if let Some(msg) = e.strip_prefix("NOT_FOUND:") {
                    return Err(AppError::NotFound(msg.to_string()));
                } else {
                    return Err(AppError::Internal(e));
                }
            }
        }
    };

    // ── Phase 2: Call providers (async) ──
    let send_result = {
        // Build provider chain: requested provider first, then fallback chain
        let mut provider_chain: Vec<String> = Vec::new();
        if let Some(p) = &requested_provider {
            provider_chain.push(p.clone());
        }
        for p in providers.fallback_chain() {
            if !provider_chain.contains(p) {
                provider_chain.push(p.clone());
            }
        }

        let mut send_result: Option<crate::providers::ProviderSendResult> = None;
        for provider_id in &provider_chain {
            let provider = match providers.get(provider_id) {
                Some(p) => p,
                None => continue,
            };
            if !provider.is_available().await {
                continue;
            }
            let result = provider.send_message(&prompt, requested_model.as_deref()).await;
            if result.ok {
                send_result = Some(result);
                break;
            }
        }

        send_result.ok_or_else(|| {
            AppError::ProviderUnavailable("All providers unavailable for outline generation".to_string())
        })?
    };

    if !send_result.ok {
        return Err(AppError::ProviderUnavailable(format!(
            "Provider error: {}",
            send_result.error.unwrap_or_default()
        )));
    }

    let response_text = send_result.response.unwrap_or_default();
    let outline_value = validate_outline_json(&response_text)
        .map_err(|e| AppError::BadRequest(e))?;
    let outline_json = serde_json::to_string(&outline_value)
        .map_err(|e| AppError::Internal(e.to_string()))?;

    // ── Phase 3: Save outline + re-read episode (DB, sync) ──
    let result = tokio::task::spawn_blocking(move || -> Result<GenerateOutlineResponse, String> {
        let conn = DbPath(state.db_path.0.clone()).open().map_err(|e| e.to_string())?;
        let now = now_iso();

        execute(
            &conn,
            "UPDATE episodes SET outline = ?1, updated_at = ?2 WHERE id = ?3",
            vec![box_param(outline_json.clone()), box_param(now.clone()), box_param(episode_id.clone())],
        )?;

        let row: Option<GenerateOutlineResponse> = query_row(
            &conn,
            "SELECT id, podcast_id, title, transcript, episode_profile_id, outline, status, created_at, updated_at
             FROM episodes WHERE id = ?1",
            vec![box_param(episode_id)],
            |row| {
                Ok(GenerateOutlineResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    podcast_id: row.get(1).map_err(|e| e.to_string())?,
                    title: row.get(2).map_err(|e| e.to_string())?,
                    transcript: row.get(3).map_err(|e| e.to_string())?,
                    episode_profile_id: row.get(4).map_err(|e| e.to_string())?,
                    outline: row.get(5).map_err(|e| e.to_string())?,
                    status: row.get(6).map_err(|e| e.to_string())?,
                    created_at: row.get(7).map_err(|e| e.to_string())?,
                    updated_at: row.get(8).map_err(|e| e.to_string())?,
                })
            },
        )?;
        row.ok_or_else(|| "Episode not found after outline save".to_string())
    }).await
    .map_err(|e| AppError::Internal(format!("{e:?}")))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

// ── Transcript generation (2b-2) ──────────────────────────────────────

#[derive(Deserialize)]
pub struct GenerateTranscriptRequest {
    /// Optional model override: "provider:model" or just "provider".
    /// If omitted, uses the episode profile's transcript_llm.
    pub model_override: Option<String>,
}

fn resolve_transcript_model(
    profile_transcript_llm: &Option<String>,
    model_override: &Option<String>,
) -> (Option<String>, Option<String>) {
    // model_override takes priority; otherwise fall back to profile's transcript_llm.
    // Format: "provider:model" or just "provider".
    let val = model_override.as_ref().or(profile_transcript_llm.as_ref());
    match val {
        Some(v) => {
            if let Some((provider, model)) = v.split_once(':') {
                (Some(provider.to_string()), Some(model.to_string()))
            } else {
                (Some(v.clone()), None)
            }
        }
        None => (None, None),
    }
}

fn build_transcript_prompt(
    episode_title: &str,
    outline_text: &str,
    speaker_desc: &str,
    language: &str,
    target_words: i32,
) -> String {
    format!(
        "You are writing the full transcript of an educational podcast episode.\n\n\
         Episode: {title}\n\n\
         Outline (from planning step):\n{outline}\n\n\
         Speaker configuration: {speaker}\n\
         Language: {lang}\n\n\
         For each segment in the outline above, write the full spoken content.\n\
         Aim for approximately {words} words total.\n\
         Return plain text only — no JSON, no markdown fences, no preamble.\n",
        title = episode_title,
        outline = outline_text,
        speaker = speaker_desc,
        lang = language,
        words = target_words,
    )
}

pub async fn generate_transcript(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<GenerateTranscriptRequest>,
) -> AppResult<Json<GenerateOutlineResponse>> {
    let db_path = state.db_path.0.clone();
    let providers = Arc::clone(&state.providers);
    let episode_id = id.clone();

    // ── Phase 1: Fetch episode + profile, check outline, build prompt (DB, sync) ──
    let (prompt, profile_id, requested_provider, requested_model) = {
        let result = tokio::task::spawn_blocking(move || -> Result<(String, String, Option<String>, Option<String>), String> {
            let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

            // Fetch episode (including outline)
            let episode: Option<(String, String, Option<String>, Option<String>)> = query_row(
                &conn,
                "SELECT id, title, episode_profile_id, outline FROM episodes WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok((
                        row.get::<_, String>(0).map_err(|e| e.to_string())?,
                        row.get::<_, String>(1).map_err(|e| e.to_string())?,
                        row.get::<_, Option<String>>(2).map_err(|e| e.to_string())?,
                        row.get::<_, Option<String>>(3).map_err(|e| e.to_string())?,
                    ))
                },
            )?;
            let (_ep_id, ep_title, ep_profile_id, outline) = match episode {
                Some(e) => e,
                None => return Err("NOT_FOUND: Episode not found".to_string()),
            };

            // Outline must exist before generating transcript
            let outline_text = outline
                .and_then(|o| if o.trim().is_empty() { None } else { Some(o) })
                .ok_or_else(|| "BAD_REQUEST: Episode has no outline — generate one first".to_string())?;

            // Episode must have a profile set
            let profile_id = ep_profile_id
                .ok_or_else(|| "BAD_REQUEST: episode must have an episode_profile_id set before generating a transcript".to_string())?;

            // Fetch episode profile
            let profile: Option<(Option<String>, Option<String>, i32, String)> = query_row(
                &conn,
                "SELECT transcript_llm, speaker_config, num_segments, language FROM episode_profiles WHERE id = ?1",
                vec![box_param(profile_id.clone())],
                |row| {
                    Ok((
                        row.get::<_, Option<String>>(0).map_err(|e| e.to_string())?,
                        row.get::<_, Option<String>>(1).map_err(|e| e.to_string())?,
                        row.get::<_, i32>(2).map_err(|e| e.to_string())?,
                        row.get::<_, String>(3).map_err(|e| e.to_string())?,
                    ))
                },
            )?;
            let (transcript_llm, speaker_config, num_segments, language) = match profile {
                Some(p) => p,
                None => return Err(format!("NOT_FOUND: Episode profile '{profile_id}' not found")),
            };

            // Resolve provider/model from profile's transcript_llm or request override
            let (requested_provider, requested_model) = resolve_transcript_model(&transcript_llm, &request.model_override);

            // Build prompt
            let target_words = num_segments * 150;
            let speaker_desc = speaker_config
                .as_deref()
                .filter(|s| !s.trim().is_empty())
                .unwrap_or("single host, conversational");
            let prompt = build_transcript_prompt(&ep_title, &outline_text, speaker_desc, &language, target_words);

            Ok((prompt, profile_id, requested_provider, requested_model))
        }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?;

        match result {
            Ok(v) => v,
            Err(e) => {
                if let Some(msg) = e.strip_prefix("BAD_REQUEST:") {
                    return Err(AppError::BadRequest(msg.to_string()));
                } else if let Some(msg) = e.strip_prefix("NOT_FOUND:") {
                    return Err(AppError::NotFound(msg.to_string()));
                } else {
                    return Err(AppError::Internal(e));
                }
            }
        }
    };

    // ── Phase 2: Call providers (async) ──
    let send_result = {
        // Build provider chain: requested provider first, then fallback chain
        let mut provider_chain: Vec<String> = Vec::new();
        if let Some(p) = &requested_provider {
            provider_chain.push(p.clone());
        }
        for p in providers.fallback_chain() {
            if !provider_chain.contains(p) {
                provider_chain.push(p.clone());
            }
        }

        let mut send_result: Option<crate::providers::ProviderSendResult> = None;
        for provider_id in &provider_chain {
            let provider = match providers.get(provider_id) {
                Some(p) => p,
                None => continue,
            };
            if !provider.is_available().await {
                continue;
            }
            let result = provider.send_message(&prompt, requested_model.as_deref()).await;
            if result.ok {
                send_result = Some(result);
                break;
            }
        }

        send_result.ok_or_else(|| {
            AppError::ProviderUnavailable("All providers unavailable for transcript generation".to_string())
        })?
    };

    if !send_result.ok {
        return Err(AppError::ProviderUnavailable(format!(
            "Provider error: {}",
            send_result.error.unwrap_or_default()
        )));
    }

    let transcript = send_result.response.unwrap_or_default();

    // Empty/whitespace-only response → treat as provider failure (503), not success
    if transcript.trim().is_empty() {
        return Err(AppError::ProviderUnavailable(
            "Provider returned empty transcript".to_string(),
        ));
    }

    // ── Phase 3: Save transcript + re-read episode (DB, sync) ──
    let result = tokio::task::spawn_blocking(move || -> Result<GenerateOutlineResponse, String> {
        let conn = DbPath(state.db_path.0.clone()).open().map_err(|e| e.to_string())?;
        let now = now_iso();

        execute(
            &conn,
            "UPDATE episodes SET transcript = ?1, updated_at = ?2 WHERE id = ?3",
            vec![box_param(transcript.clone()), box_param(now.clone()), box_param(episode_id.clone())],
        )?;

        let row: Option<GenerateOutlineResponse> = query_row(
            &conn,
            "SELECT id, podcast_id, title, transcript, episode_profile_id, outline, status, created_at, updated_at
             FROM episodes WHERE id = ?1",
            vec![box_param(episode_id)],
            |row| {
                Ok(GenerateOutlineResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    podcast_id: row.get(1).map_err(|e| e.to_string())?,
                    title: row.get(2).map_err(|e| e.to_string())?,
                    transcript: row.get(3).map_err(|e| e.to_string())?,
                    episode_profile_id: row.get(4).map_err(|e| e.to_string())?,
                    outline: row.get(5).map_err(|e| e.to_string())?,
                    status: row.get(6).map_err(|e| e.to_string())?,
                    created_at: row.get(7).map_err(|e| e.to_string())?,
                    updated_at: row.get(8).map_err(|e| e.to_string())?,
                })
            },
        )?;
        row.ok_or_else(|| "Episode not found after transcript save".to_string())
    }).await
    .map_err(|e| AppError::Internal(format!("{e:?}")))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}
