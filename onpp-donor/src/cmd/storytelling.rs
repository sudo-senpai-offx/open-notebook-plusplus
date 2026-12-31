//! Storytelling CRUD (3a).
//!
//! Data model (see proposal in this commit):
//! - storytelling_sessions: top-level story (session IS the story)
//! - storytelling_beats: branching tree, self-FK via parent_beat_id
//!   - root beat: parent_beat_id IS NULL (exactly one per session)
//!   - child beat: parent_beat_id points to another beat
//! Tree endpoint returns a flat list; frontend builds the tree from parent_beat_id.
//! No generation in 3a — that's 3b (diversion budget, LLM calls).
//! Auth required — not in is_public, matching /api/podcasts.

use axum::{
    extract::{Path, State, Query},
    Json,
};
use crate::db::{box_param, execute, new_id, now_iso, query_map, query_row, DbPath};
use crate::state::AppState;
use crate::{AppError, AppResult};
use serde::{Deserialize, Serialize};
use std::sync::Arc;

// ── Session request/response types ─────────────────────────────────────

#[derive(Serialize)]
pub struct StorytellingSessionResponse {
    pub id: String,
    pub title: String,
    pub seed_prompt: String,
    pub notebook_id: Option<String>,
    pub created_at: String,
    pub updated_at: String,
    pub beat_count: i32,
}

#[derive(Deserialize)]
pub struct CreateStorytellingSessionRequest {
    pub title: String,
    pub seed_prompt: String,
    pub notebook_id: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateStorytellingSessionRequest {
    pub title: Option<String>,
    pub seed_prompt: Option<String>,
    pub notebook_id: Option<String>,
}

#[derive(Deserialize)]
pub struct ListStorytellingSessionsQuery {
    pub notebook_id: Option<String>,
}

// ── Beat request/response types ────────────────────────────────────────

#[derive(Serialize)]
pub struct StorytellingBeatResponse {
    pub id: String,
    pub session_id: String,
    pub parent_beat_id: Option<String>,
    pub ordinal: i32,
    pub content: String,
    pub choice_text: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct CreateStorytellingBeatRequest {
    pub parent_beat_id: Option<String>,
    pub ordinal: Option<i32>,
    pub content: String,
    pub choice_text: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateStorytellingBeatRequest {
    pub parent_beat_id: Option<Option<String>>,
    pub ordinal: Option<i32>,
    pub content: Option<String>,
    pub choice_text: Option<Option<String>>,
}

// ── Tree response ──────────────────────────────────────────────────────

#[derive(Serialize)]
pub struct StorytellingTreeResponse {
    pub session: StorytellingSessionResponse,
    pub beats: Vec<StorytellingBeatResponse>,
}

// ── Helpers ────────────────────────────────────────────────────────────

fn session_response_from_row(
    conn: &rusqlite::Connection,
    row: &rusqlite::Row<'_>,
) -> Result<StorytellingSessionResponse, String> {
    Ok(StorytellingSessionResponse {
        id: row.get(0).map_err(|e| e.to_string())?,
        title: row.get(1).map_err(|e| e.to_string())?,
        seed_prompt: row.get(2).map_err(|e| e.to_string())?,
        notebook_id: row.get(3).map_err(|e| e.to_string())?,
        created_at: row.get(4).map_err(|e| e.to_string())?,
        updated_at: row.get(5).map_err(|e| e.to_string())?,
        beat_count: row.get(6).map_err(|e| e.to_string())?,
    })
}

fn fetch_session_response(
    conn: &rusqlite::Connection,
    id: &str,
) -> Result<Option<StorytellingSessionResponse>, String> {
    query_row(
        conn,
        "SELECT s.id, s.title, s.seed_prompt, s.notebook_id, s.created_at, s.updated_at,
                (SELECT COUNT(*) FROM storytelling_beats b WHERE b.session_id = s.id)
         FROM storytelling_sessions s WHERE s.id = ?1",
        vec![box_param(id.to_string())],
        |row| session_response_from_row(conn, row),
    )
}

fn beat_response_from_row(
    row: &rusqlite::Row<'_>,
) -> Result<StorytellingBeatResponse, String> {
    Ok(StorytellingBeatResponse {
        id: row.get(0).map_err(|e| e.to_string())?,
        session_id: row.get(1).map_err(|e| e.to_string())?,
        parent_beat_id: row.get(2).map_err(|e| e.to_string())?,
        ordinal: row.get(3).map_err(|e| e.to_string())?,
        content: row.get(4).map_err(|e| e.to_string())?,
        choice_text: row.get(5).map_err(|e| e.to_string())?,
        created_at: row.get(6).map_err(|e| e.to_string())?,
        updated_at: row.get(7).map_err(|e| e.to_string())?,
    })
}

// ── Session CRUD ──────────────────────────────────────────────────────

pub async fn list_storytelling_sessions(
    State(state): State<AppState>,
    Query(query): Query<ListStorytellingSessionsQuery>,
) -> AppResult<Json<Vec<StorytellingSessionResponse>>> {
    let db_path = state.db_path.0.clone();
    let notebook_filter = query.notebook_id.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<StorytellingSessionResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let (sql, params) = match &notebook_filter {
            Some(nb) => (
                "SELECT s.id, s.title, s.seed_prompt, s.notebook_id, s.created_at, s.updated_at,
                        (SELECT COUNT(*) FROM storytelling_beats b WHERE b.session_id = s.id)
                 FROM storytelling_sessions s WHERE s.notebook_id = ?1
                 ORDER BY s.updated_at DESC",
                vec![box_param(nb.clone())],
            ),
            None => (
                "SELECT s.id, s.title, s.seed_prompt, s.notebook_id, s.created_at, s.updated_at,
                        (SELECT COUNT(*) FROM storytelling_beats b WHERE b.session_id = s.id)
                 FROM storytelling_sessions s ORDER BY s.updated_at DESC",
                vec![],
            ),
        };
        query_map(&conn, sql, params, |row| session_response_from_row(&conn, row))
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;
    Ok(Json(result))
}

pub async fn get_storytelling_session(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<StorytellingSessionResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<StorytellingSessionResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        fetch_session_response(&conn, &id)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Storytelling session not found".to_string()))?;
    Ok(Json(result))
}

pub async fn create_storytelling_session(
    State(state): State<AppState>,
    Json(request): Json<CreateStorytellingSessionRequest>,
) -> AppResult<Json<StorytellingSessionResponse>> {
    if request.title.trim().is_empty() {
        return Err(AppError::BadRequest("title is required".to_string()));
    }
    if request.seed_prompt.trim().is_empty() {
        return Err(AppError::BadRequest("seed_prompt is required".to_string()));
    }
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<StorytellingSessionResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let id = new_id();
        let now = now_iso();
        execute(
            &conn,
            "INSERT INTO storytelling_sessions (id, title, seed_prompt, notebook_id, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
            vec![
                box_param(id.clone()),
                box_param(request.title.clone()),
                box_param(request.seed_prompt.clone()),
                box_param(request.notebook_id.clone()),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;
        Ok(StorytellingSessionResponse {
            id,
            title: request.title,
            seed_prompt: request.seed_prompt,
            notebook_id: request.notebook_id,
            created_at: now.clone(),
            updated_at: now,
            beat_count: 0,
        })
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;
    Ok(Json(result))
}

pub async fn update_storytelling_session(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<UpdateStorytellingSessionRequest>,
) -> AppResult<Json<StorytellingSessionResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<StorytellingSessionResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let now = now_iso();

        let exists: Option<i32> = query_row(
            &conn,
            "SELECT 1 FROM storytelling_sessions WHERE id = ?1",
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
                "UPDATE storytelling_sessions SET title = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(title.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(seed_prompt) = &request.seed_prompt {
            if seed_prompt.trim().is_empty() {
                return Err("seed_prompt cannot be empty".to_string());
            }
            execute(
                &conn,
                "UPDATE storytelling_sessions SET seed_prompt = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(seed_prompt.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(notebook_id) = &request.notebook_id {
            execute(
                &conn,
                "UPDATE storytelling_sessions SET notebook_id = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(notebook_id.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }

        fetch_session_response(&conn, &id)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Storytelling session not found".to_string()))?;
    Ok(Json(result))
}

pub async fn delete_storytelling_session(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let deleted = execute(
            &conn,
            "DELETE FROM storytelling_sessions WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(deleted > 0)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    if !result {
        return Err(AppError::NotFound("Storytelling session not found".to_string()));
    }
    Ok(Json(true))
}

// ── Beat CRUD ────────────────────────────────────────────────────────

pub async fn list_storytelling_beats(
    State(state): State<AppState>,
    Path(session_id): Path<String>,
) -> AppResult<Json<Vec<StorytellingBeatResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<StorytellingBeatResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        query_map(
            &conn,
            "SELECT id, session_id, parent_beat_id, ordinal, content, choice_text, created_at, updated_at
             FROM storytelling_beats WHERE session_id = ?1 ORDER BY ordinal ASC, created_at ASC",
            vec![box_param(session_id.clone())],
            beat_response_from_row,
        )
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;
    Ok(Json(result))
}

pub async fn get_storytelling_beat(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<StorytellingBeatResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<StorytellingBeatResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        query_row(
            &conn,
            "SELECT id, session_id, parent_beat_id, ordinal, content, choice_text, created_at, updated_at
             FROM storytelling_beats WHERE id = ?1",
            vec![box_param(id.clone())],
            beat_response_from_row,
        )
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Storytelling beat not found".to_string()))?;
    Ok(Json(result))
}

pub async fn create_storytelling_beat(
    State(state): State<AppState>,
    Path(session_id): Path<String>,
    Json(request): Json<CreateStorytellingBeatRequest>,
) -> AppResult<Json<StorytellingBeatResponse>> {
    if request.content.trim().is_empty() {
        return Err(AppError::BadRequest("content is required".to_string()));
    }
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<StorytellingBeatResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

        // Session must exist
        let session_exists: Option<i32> = query_row(
            &conn,
            "SELECT 1 FROM storytelling_sessions WHERE id = ?1",
            vec![box_param(session_id.clone())],
            |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
        )?;
        if session_exists.is_none() {
            return Ok(None);
        }

        // Root beat rule: at most one parent_beat_id IS NULL per session
        if request.parent_beat_id.is_none() {
            let existing_roots: Option<i32> = query_row(
                &conn,
                "SELECT COUNT(*) FROM storytelling_beats WHERE session_id = ?1 AND parent_beat_id IS NULL",
                vec![box_param(session_id.clone())],
                |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
            )?;
            if existing_roots.unwrap_or(0) > 0 {
                return Err("BAD_REQUEST: session already has a root beat".to_string());
            }
        } else {
            // Parent beat must exist in this session
            let parent_exists: Option<i32> = query_row(
                &conn,
                "SELECT 1 FROM storytelling_beats WHERE id = ?1 AND session_id = ?2",
                vec![box_param(request.parent_beat_id.clone().unwrap()), box_param(session_id.clone())],
                |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
            )?;
            if parent_exists.is_none() {
                return Err("BAD_REQUEST: parent beat not found in this session".to_string());
            }
        }

        let id = new_id();
        let now = now_iso();
        let ordinal = request.ordinal.unwrap_or(0);
        execute(
            &conn,
            "INSERT INTO storytelling_beats (id, session_id, parent_beat_id, ordinal, content, choice_text, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
            vec![
                box_param(id.clone()),
                box_param(session_id.clone()),
                box_param(request.parent_beat_id.clone()),
                box_param(ordinal),
                box_param(request.content.clone()),
                box_param(request.choice_text.clone()),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;
        Ok(Some(StorytellingBeatResponse {
            id,
            session_id,
            parent_beat_id: request.parent_beat_id,
            ordinal,
            content: request.content,
            choice_text: request.choice_text,
            created_at: now.clone(),
            updated_at: now,
        }))
    })
    .await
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
    .ok_or_else(|| AppError::NotFound("Storytelling session not found".to_string()))
    .map(Json)
}

pub async fn update_storytelling_beat(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<UpdateStorytellingBeatRequest>,
) -> AppResult<Json<StorytellingBeatResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<StorytellingBeatResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let now = now_iso();

        let exists: Option<i32> = query_row(
            &conn,
            "SELECT 1 FROM storytelling_beats WHERE id = ?1",
            vec![box_param(id.clone())],
            |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
        )?;
        if exists.is_none() {
            return Ok(None);
        }

        // Root beat rule: at most one parent_beat_id IS NULL per session
        if let Some(Some(parent_beat_id)) = &request.parent_beat_id {
            if parent_beat_id.is_empty() {
                return Err("parent_beat_id cannot be empty".to_string());
            }
        }
        if request.parent_beat_id.as_ref() == Some(&None) {
            // Setting parent_beat_id to null means making this a root beat
            let existing_roots: Option<i32> = query_row(
                &conn,
                "SELECT COUNT(*) FROM storytelling_beats WHERE session_id = (SELECT session_id FROM storytelling_beats WHERE id = ?1) AND parent_beat_id IS NULL AND id != ?2",
                vec![box_param(id.clone()), box_param(id.clone())],
                |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
            )?;
            if existing_roots.unwrap_or(0) > 0 {
                return Err("session already has a root beat".to_string());
            }
        }

        if let Some(title) = &request.content {
            if title.trim().is_empty() {
                return Err("content cannot be empty".to_string());
            }
            execute(
                &conn,
                "UPDATE storytelling_beats SET content = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(title.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(ordinal) = request.ordinal {
            execute(
                &conn,
                "UPDATE storytelling_beats SET ordinal = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(ordinal), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(choice_text) = &request.choice_text {
            execute(
                &conn,
                "UPDATE storytelling_beats SET choice_text = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(choice_text.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(parent_beat_id) = &request.parent_beat_id {
            execute(
                &conn,
                "UPDATE storytelling_beats SET parent_beat_id = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(parent_beat_id.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }

        query_row(
            &conn,
            "SELECT id, session_id, parent_beat_id, ordinal, content, choice_text, created_at, updated_at
             FROM storytelling_beats WHERE id = ?1",
            vec![box_param(id.clone())],
            beat_response_from_row,
        )
    })
    .await
    .map_err(|e| AppError::Internal(format!("{e:?}")))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Storytelling beat not found".to_string()))?;
    Ok(Json(result))
}

pub async fn delete_storytelling_beat(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let deleted = execute(
            &conn,
            "DELETE FROM storytelling_beats WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(deleted > 0)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    if !result {
        return Err(AppError::NotFound("Storytelling beat not found".to_string()));
    }
    Ok(Json(true))
}

// ── Tree endpoint ─────────────────────────────────────────────────────

pub async fn get_storytelling_tree(
    State(state): State<AppState>,
    Path(session_id): Path<String>,
) -> AppResult<Json<StorytellingTreeResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<StorytellingTreeResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

        let session = match fetch_session_response(&conn, &session_id)? {
            Some(s) => s,
            None => return Ok(None),
        };

        let beats = query_map(
            &conn,
            "SELECT id, session_id, parent_beat_id, ordinal, content, choice_text, created_at, updated_at
             FROM storytelling_beats WHERE session_id = ?1 ORDER BY ordinal ASC, created_at ASC",
            vec![box_param(session_id.clone())],
            beat_response_from_row,
        )?;

        Ok(Some(StorytellingTreeResponse {
            session,
            beats,
        }))
    })
    .await
    .map_err(|e| AppError::Internal(format!("{e:?}")))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Storytelling session not found".to_string()))?;
    Ok(Json(result))
}

// ── Root generation (3b-1) ──────────────────────────────────────────────

#[derive(Deserialize)]
pub struct GenerateRootRequest {
    /// Optional model override: "provider:model" or just "provider".
    /// If omitted, uses the fallback chain.
    pub model_override: Option<String>,
}

#[derive(Serialize)]
pub struct GenerateRootResponse {
    pub id: String,
    pub session_id: String,
    pub parent_beat_id: Option<String>,
    pub ordinal: i32,
    pub content: String,
    pub choice_text: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

fn resolve_root_model(
    model_override: &Option<String>,
) -> (Option<String>, Option<String>) {
    // Format: "provider:model" or just "provider".
    match model_override {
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

fn build_root_prompt(seed_prompt: &str) -> String {
    format!(
        "You are the opening scene writer of a branching story.\n\n\
         Premise:\n{seed_prompt}\n\n\
         Write the opening scene. 150–300 words of prose. Return ONLY the prose —\
         no preamble, no headings, no meta-commentary.\n",
        seed_prompt = seed_prompt,
    )
}

pub async fn generate_root(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<GenerateRootRequest>,
) -> AppResult<Json<GenerateRootResponse>> {
    let db_path = state.db_path.0.clone();
    let providers = Arc::clone(&state.providers);
    let session_id = id.clone();

    // ── Phase 1: Fetch session, check root doesn't exist, build prompt (DB, sync) ──
    let (prompt,) = {
        let result = tokio::task::spawn_blocking(move || -> Result<(String,), String> {
            let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

            // Session must exist
            let session: Option<(String, String)> = query_row(
                &conn,
                "SELECT id, seed_prompt FROM storytelling_sessions WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok((
                        row.get::<_, String>(0).map_err(|e| e.to_string())?,
                        row.get::<_, String>(1).map_err(|e| e.to_string())?,
                    ))
                },
            )?;
            let (_sid, seed_prompt) = match session {
                Some(s) => s,
                None => return Err("NOT_FOUND: Session not found".to_string()),
            };

            // Root beat rule: session cannot already have a root beat
            let existing_roots: Option<i32> = query_row(
                &conn,
                "SELECT COUNT(*) FROM storytelling_beats WHERE session_id = ?1 AND parent_beat_id IS NULL",
                vec![box_param(id.clone())],
                |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
            )?;
            if existing_roots.unwrap_or(0) > 0 {
                return Err("BAD_REQUEST: Session already has a root beat".to_string());
            }

            // Build prompt
            let prompt = build_root_prompt(&seed_prompt);

            Ok((prompt,))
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
        let (requested_provider, requested_model) =
            resolve_root_model(&request.model_override);
        if let Some(p) = &requested_provider {
            provider_chain.push(p.clone());
        } else {
            // No specific provider requested: try all registered providers
            for p in providers.get_all() {
                provider_chain.push(p.provider_id().to_string());
            }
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
            AppError::ProviderUnavailable("All providers unavailable for root generation".to_string())
        })?
    };

    if !send_result.ok {
        return Err(AppError::ProviderUnavailable(format!(
            "Provider error: {}",
            send_result.error.unwrap_or_default()
        )));
    }

    let content = send_result.response.unwrap_or_default();

    // Empty/whitespace-only response → treat as provider failure (503)
    if content.trim().is_empty() {
        return Err(AppError::ProviderUnavailable(
            "Provider returned empty root beat".to_string(),
        ));
    }

    // ── Phase 3: Save beat + return (DB, sync) ──
    let result = tokio::task::spawn_blocking(move || -> Result<GenerateRootResponse, String> {
        let conn = DbPath(state.db_path.0.clone()).open().map_err(|e| e.to_string())?;
        let now = now_iso();

        let beat_id = new_id();
        execute(
            &conn,
            "INSERT INTO storytelling_beats (id, session_id, parent_beat_id, ordinal, content, choice_text, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
            vec![
                box_param(beat_id.clone()),
                box_param(session_id.clone()),
                box_param(None::<String>),
                box_param(0i32),
                box_param(content.clone()),
                box_param(None::<String>),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;

        Ok(GenerateRootResponse {
            id: beat_id,
            session_id,
            parent_beat_id: None,
            ordinal: 0,
            content,
            choice_text: None,
            created_at: now.clone(),
            updated_at: now,
        })
    })
    .await
    .map_err(|e| AppError::Internal(format!("{e:?}")))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

// ── Child generation (3b-2) ────────────────────────────────────────────

#[derive(Deserialize)]
pub struct GenerateChildrenRequest {
    pub model_override: Option<String>,
}

#[derive(Deserialize, Clone)]
struct ChildChoice {
    choice_text: String,
    content: String,
}

fn build_children_prompt(
    beat: &StorytellingBeatResponse,
    session: &StorytellingSessionResponse,
    ancestors: &[StorytellingBeatResponse],
) -> String {
    let mut path_block = String::new();
    for (i, a) in ancestors.iter().enumerate() {
        path_block.push_str(&format!("[Beat {}]\n{}\n\n", i + 1, a.content));
    }
    if path_block.is_empty() {
        path_block.push_str("(this is the opening — no prior beats)\n\n");
    }
    format!(
        "You are writing the next choices in a branching story.\n\n\
         Original premise:\n{}\n\n\
         Story so far (oldest to most recent):\n{}\
         Current beat:\n{}\n\n\
         Generate 3 possible next choices the reader could make. For each, write:\n\
         - choice_text: what the reader picks (5-10 words, imperative)\n\
         - content: what happens next (150-300 words of prose)\n\n\
         Return a JSON array of exactly 3 objects with fields \"choice_text\" and \"content\".\n\
         Return ONLY the JSON — no prose before or after, no markdown code fences.\n",
        session.seed_prompt,
        path_block,
        beat.content,
    )
}

fn strip_code_fences(s: &str) -> &str {
    let t = s.trim();
    if let Some(after_open) = t.strip_prefix("```") {
        let after_lang = after_open
            .strip_prefix("json")
            .unwrap_or(after_open)
            .trim_start_matches(['\n', '\r']);
        let without_close = after_lang.strip_suffix("```").unwrap_or(after_lang);
        without_close.trim()
    } else {
        t
    }
}

fn parse_children(raw: &str) -> Result<Vec<ChildChoice>, String> {
    let unfenced = strip_code_fences(raw);
    let start = unfenced
        .find('[')
        .ok_or_else(|| "no JSON array in provider response".to_string())?;
    let end = unfenced
        .rfind(']')
        .ok_or_else(|| "no JSON array in provider response".to_string())?;
    if end < start {
        return Err("malformed JSON array bounds".to_string());
    }
    let json_str = &unfenced[start..=end];

    let choices: Vec<ChildChoice> =
        serde_json::from_str(json_str).map_err(|e| format!("invalid JSON array: {}", e))?;

    if choices.len() < 2 {
        return Err(format!(
            "expected 2-4 choices (need at least 2 for branching), got {}",
            choices.len()
        ));
    }
    if choices.len() > 4 {
        return Err(format!(
            "expected 2-4 choices, got {} (max 4)",
            choices.len()
        ));
    }
    Ok(choices)
}

pub async fn generate_children(
    State(state): State<AppState>,
    Path(beat_id): Path<String>,
    Json(request): Json<GenerateChildrenRequest>,
) -> AppResult<Json<Vec<StorytellingBeatResponse>>> {
    // ── Phase 1: verify beat exists, no children yet, load session + ancestors
    let db_path = state.db_path.0.clone();
    let beat_id_for_db = beat_id.clone();

    let (beat, session, ancestors) = tokio::task::spawn_blocking(
        move || -> Result<(StorytellingBeatResponse, StorytellingSessionResponse, Vec<StorytellingBeatResponse>), AppError> {
            let conn = DbPath(db_path).open().map_err(|e| AppError::Internal(e.to_string()))?;

            let beat: StorytellingBeatResponse = query_row(
                &conn,
                "SELECT id, session_id, parent_beat_id, ordinal, content, choice_text, created_at, updated_at
                 FROM storytelling_beats WHERE id = ?1",
                vec![box_param(beat_id_for_db.clone())],
                beat_response_from_row,
            )?
            .ok_or_else(|| AppError::NotFound("Beat not found".to_string()))?;

            let child_count: i32 = query_row(
                &conn,
                "SELECT COUNT(*) FROM storytelling_beats WHERE parent_beat_id = ?1",
                vec![box_param(beat_id_for_db.clone())],
                |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
            )?
            .unwrap_or(0);
            if child_count > 0 {
                return Err(AppError::BadRequest(
                    "Beat already has children — delete them first".to_string(),
                ));
            }

            let session: StorytellingSessionResponse = query_row(
                &conn,
                "SELECT s.id, s.title, s.seed_prompt, s.notebook_id, s.created_at, s.updated_at,
                         (SELECT COUNT(*) FROM storytelling_beats b WHERE b.session_id = s.id)
                 FROM storytelling_sessions s WHERE s.id = ?1",
                vec![box_param(beat.session_id.clone())],
                |row| session_response_from_row(&conn, row),
            )?
            .ok_or_else(|| AppError::Internal("Session not found for beat".to_string()))?;

            // Walk ancestors up to 10
            let mut ancestors: Vec<StorytellingBeatResponse> = Vec::new();
            let mut current_parent = beat.parent_beat_id.clone();
            while let Some(parent_id) = current_parent {
                if ancestors.len() >= 10 {
                    break;
                }
                let parent: StorytellingBeatResponse = query_row(
                    &conn,
                    "SELECT id, session_id, parent_beat_id, ordinal, content, choice_text, created_at, updated_at
                     FROM storytelling_beats WHERE id = ?1",
                    vec![box_param(parent_id.clone())],
                    beat_response_from_row,
                )?
                .ok_or_else(|| AppError::Internal("Broken parent chain".to_string()))?;
                current_parent = parent.parent_beat_id.clone();
                ancestors.push(parent);
            }
            ancestors.reverse();

            Ok((beat, session, ancestors))
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    // ── Phase 2: build prompt
    let prompt = build_children_prompt(&beat, &session, &ancestors);

    // ── Phase 3: provider chain
    let mut last_error = String::new();
    let mut successful_content: Option<String> = None;

    // Build provider chain: try all registered providers, then fallback chain
    let mut provider_chain: Vec<String> = Vec::new();
    for p in state.providers.get_all() {
        provider_chain.push(p.provider_id().to_string());
    }
    for p in state.providers.fallback_chain() {
        if !provider_chain.contains(p) {
            provider_chain.push(p.clone());
        }
    }

    for provider_id in &provider_chain {
        if let Some(provider) = state.providers.get(&provider_id) {
            if !provider.is_available().await {
                continue;
            }
            let result = provider.send_message(&prompt, request.model_override.as_deref()).await;
            if result.ok {
                if let Some(content) = result.response {
                    if !content.trim().is_empty() {
                        successful_content = Some(content);
                        break;
                    }
                }
            }
            last_error = result.error.unwrap_or_else(|| "provider failed".to_string());
        }
    }

    let raw_content = successful_content.ok_or_else(|| {
        AppError::ProviderUnavailable(format!("All providers failed: {}", last_error))
    })?;

    // ── Phase 4: parse JSON
    let children = parse_children(&raw_content)
        .map_err(|e| AppError::ProviderUnavailable(format!("Invalid provider response: {}", e)))?;

    // ── Phase 5: insert
    let db_path = state.db_path.0.clone();
    let beat_id_for_db = beat_id.clone();
    let session_id = beat.session_id.clone();

    let created = tokio::task::spawn_blocking(
        move || -> Result<Vec<StorytellingBeatResponse>, AppError> {
            let conn = DbPath(db_path).open().map_err(|e| AppError::Internal(e.to_string()))?;
            let now = now_iso();
            let mut created = Vec::with_capacity(children.len());

            for (i, child) in children.into_iter().enumerate() {
                let id = new_id();
                let content = child.content;
                let choice_text = child.choice_text;

                execute(
                    &conn,
                    "INSERT INTO storytelling_beats (id, session_id, parent_beat_id, ordinal, content, choice_text, created_at, updated_at)
                     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
                    vec![
                        box_param(id.clone()),
                        box_param(session_id.clone()),
                        box_param(Some(beat_id_for_db.clone())),
                        box_param(i as i32),
                        box_param(content.clone()),
                        box_param(Some(choice_text.clone())),
                        box_param(now.clone()),
                        box_param(now.clone()),
                    ],
                )?;

                created.push(StorytellingBeatResponse {
                    id,
                    session_id: session_id.clone(),
                    parent_beat_id: Some(beat_id_for_db.clone()),
                    ordinal: i as i32,
                    content,
                    choice_text: Some(choice_text),
                    created_at: now.clone(),
                    updated_at: now.clone(),
                });
            }
            Ok(created)
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(created))
}
