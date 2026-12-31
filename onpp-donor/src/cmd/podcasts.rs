//! Podcasts and episodes CRUD.
//!
//! 2a scope: podcasts + episodes CRUD only. No generation (2b),
//! no audio/TTS (2d — gateway-blocked). Episodes are text-only.
//! Episodes belong to a podcast via podcast_id FK with ON DELETE CASCADE.

use axum::{
    extract::{Path, State, Query},
    Json,
};
use crate::db::{box_param, execute, new_id, now_iso, query_map, query_row, DbPath};
use crate::state::AppState;
use crate::{AppError, AppResult};
use serde::{Deserialize, Serialize};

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
    conn: &rusqlite::Connection,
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
        |row| podcast_response_from_row(conn, row),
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
        query_map(&conn, sql, params, |row| podcast_response_from_row(&conn, row))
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
