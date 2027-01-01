//! Flashcard commands — generate flashcards using provider chain.
//! Ported from Tauri cmd/flashcards.rs

use axum::{extract::{State, Path, Query}, Json};
use crate::db::{box_param, execute, new_id, now_iso, query_map, query_row, DbPath};
use crate::fsrs::{schedule_review, ReviewResult};
use crate::state::AppState;
use crate::providers::ProviderSendResult;
use crate::AppError;
use serde::{Deserialize, Serialize};
use std::sync::Arc;
use chrono::Utc;

#[derive(Deserialize)]
pub struct GenerateFlashcardsRequest {
    pub source_text: String,
    pub notebook_id: String,
    pub source_id: Option<String>,
    pub language: Option<String>,
    pub card_type: Option<String>,
    pub count: Option<i32>,
    pub artifact_tier: Option<String>,
}

#[derive(Serialize, Clone)]
pub struct FlashcardResponse {
    pub id: String,
    pub front: String,
    pub back: String,
    pub cloze_text: Option<String>,
    pub hint: Option<String>,
    pub tags: Vec<String>,
    pub source_id: Option<String>,
    pub notebook_id: String,
    pub status: String,
    pub needs_review: bool,
    pub stability: f64,
    pub difficulty: f64,
    pub next_review_date: Option<String>,
    pub lapses: i32,
    pub state: String,
    pub elapsed_days: f64,
    pub generation_source: Option<String>,
    pub template_id: String,
    pub model: String,
    pub guid: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Serialize)]
pub struct GenerateFlashcardsResponse {
    pub ok: bool,
    pub cards: Vec<FlashcardResponse>,
    pub count: i32,
    pub error: Option<String>,
    pub provider_used: Option<String>,
    pub artifact_tier_used: Option<String>,
    pub latency_ms: Option<i64>,
    pub input_chars: Option<i64>,
    pub output_chars: Option<i64>,
    pub skipped_duplicates: i32,
    pub paused: bool,
}

pub async fn generate_flashcards(
    State(state): State<AppState>,
    Json(request): Json<GenerateFlashcardsRequest>,
) -> crate::AppResult<Json<GenerateFlashcardsResponse>> {
    let notebook_id = request.notebook_id.clone();
    let source_id = request.source_id.clone();
    let count = request.count.unwrap_or(10).clamp(1, 50);
    let language = request.language.unwrap_or_else(|| "en".to_string());
    let source_text = request.source_text.clone();
    let db_path = state.db_path.0.clone();
    let providers = Arc::clone(&state.providers);

    let start = std::time::Instant::now();

    // Build flashcard generation prompt
    let prompt = format!(
        "Generate {} flashcards from the following text. Language: {}. \
         Return each flashcard as a JSON object with fields: front, back, cloze_text, hint, tags. \
         Format as a JSON array of objects.\n\nText: {}",
        count, language, source_text
    );

    // Try providers in fallback chain
    let mut send_result: Option<ProviderSendResult> = None;
    for provider_id in providers.fallback_chain() {
        let provider = match providers.get(provider_id) {
            Some(p) => p,
            None => continue,
        };
        if !provider.is_available().await {
            continue;
        }
        let result = provider.send_message(&prompt, None).await;
        if result.ok {
            send_result = Some(result);
            break;
        }
    }

    let send_result = match send_result {
        Some(r) => r,
        None => {
            return Ok(Json(GenerateFlashcardsResponse {
                ok: false,
                cards: vec![],
                count: 0,
                error: Some("All providers unavailable".to_string()),
                provider_used: None,
                artifact_tier_used: request.artifact_tier,
                latency_ms: Some(start.elapsed().as_millis() as i64),
                input_chars: Some(source_text.len() as i64),
                output_chars: Some(0),
                skipped_duplicates: 0,
                paused: false,
            }));
        }
    };

    let provider_used = send_result.used_provider.clone();
    let response_text = send_result.response.unwrap_or_default();
    let elapsed = start.elapsed().as_millis() as i64;

    // Try to parse flashcards from response
    let cards: Vec<FlashcardResponse> = parse_flashcards_from_response(
        &response_text,
        &notebook_id,
        source_id.as_deref(),
    );

    // Persist flashcards to DB
    let db_path_clone = db_path.clone();
    let cards_for_db = cards.clone();
    tokio::task::spawn_blocking(move || -> Result<(), String> {
        let conn = DbPath(db_path_clone).open().map_err(|e| e.to_string())?;
        for card in &cards_for_db {
            execute(
                &conn,
                "INSERT INTO flashcards (id, front, back, cloze_text, hint, tags, source_id, notebook_id, status, needs_review, stability, difficulty, next_review_date, lapses, state, elapsed_days, generation_source, template_id, guid, created_at, updated_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18, ?19, ?20, ?21)",
                vec![
                    box_param(card.id.clone()),
                    box_param(card.front.clone()),
                    box_param(card.back.clone()),
                    box_param(card.cloze_text.clone()),
                    box_param(card.hint.clone()),
                    box_param(serde_json::to_string(&card.tags).unwrap()),
                    box_param(card.source_id.clone()),
                    box_param(card.notebook_id.clone()),
                    box_param(card.status.clone()),
                    box_param(if card.needs_review { 1i32 } else { 0i32 }),
                    box_param(card.stability),
                    box_param(card.difficulty),
                    box_param(card.next_review_date.clone()),
                    box_param(card.lapses),
                    box_param(card.state.clone()),
                    box_param(card.elapsed_days),
                    box_param(card.generation_source.clone()),
                    box_param(card.template_id.clone()),
                    box_param(card.guid.clone()),
                    box_param(card.created_at.clone()),
                    box_param(card.updated_at.clone()),
                ],
            )?;
        }
        Ok(())
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    let card_count = cards.len() as i32;

    Ok(Json(GenerateFlashcardsResponse {
        ok: true,
        cards,
        count: card_count,
        error: None,
        provider_used,
        artifact_tier_used: request.artifact_tier,
        latency_ms: Some(elapsed),
        input_chars: Some(source_text.len() as i64),
        output_chars: Some(response_text.len() as i64),
        skipped_duplicates: 0,
        paused: false,
    }))
}

fn parse_flashcards_from_response(
    response: &str,
    notebook_id: &str,
    source_id: Option<&str>,
) -> Vec<FlashcardResponse> {
    // Try to parse JSON array from response
    let cards: Vec<FlashcardResponse> = if let Ok(arr) = serde_json::from_str::<Vec<serde_json::Value>>(response) {
        arr.into_iter().filter_map(|v| {
            let front = v.get("front")?.as_str()?.to_string();
            let back = v.get("back")?.as_str()?.to_string();
            Some(FlashcardResponse {
                id: new_id(),
                front,
                back,
                cloze_text: v.get("cloze_text").and_then(|v| v.as_str()).map(|s| s.to_string()),
                hint: v.get("hint").and_then(|v| v.as_str()).map(|s| s.to_string()),
                tags: v.get("tags").and_then(|v| v.as_array())
                    .map(|arr| arr.iter().filter_map(|v| v.as_str().map(|s| s.to_string())).collect())
                    .unwrap_or_default(),
                source_id: source_id.map(|s| s.to_string()),
                notebook_id: notebook_id.to_string(),
                status: "draft".to_string(),
                needs_review: false,
                stability: 0.0,
                difficulty: 0.0,
                next_review_date: None,
                lapses: 0,
                state: "new".to_string(),
                elapsed_days: 0.0,
                generation_source: None,
                template_id: "basic".to_string(),
                model: "basic".to_string(),
                guid: None,
                created_at: now_iso(),
                updated_at: now_iso(),
            })
        }).collect()
    } else {
        // Fallback: create one card from the raw response
        if response.trim().is_empty() {
            vec![]
        } else {
            vec![FlashcardResponse {
                id: new_id(),
                front: response.lines().next().unwrap_or("").to_string(),
                back: response.lines().skip(1).next().unwrap_or("").to_string(),
                cloze_text: None,
                hint: None,
                tags: vec![],
                source_id: source_id.map(|s| s.to_string()),
                notebook_id: notebook_id.to_string(),
                status: "draft".to_string(),
                needs_review: false,
                stability: 0.0,
                difficulty: 0.0,
                next_review_date: None,
                lapses: 0,
                state: "new".to_string(),
                elapsed_days: 0.0,
                generation_source: None,
                template_id: "basic".to_string(),
                model: "basic".to_string(),
                guid: None,
                created_at: now_iso(),
                updated_at: now_iso(),
            }]
        }
    };

    cards
}

// ── Flashcards CRUD ─────────────────────────────────────────────────

#[derive(Deserialize)]
pub struct ListFlashcardsRequest {
    #[serde(default)]
    pub notebook_id: String,
    pub status: Option<String>,
    pub limit: Option<i32>,
    pub offset: Option<i32>,
}

#[derive(Deserialize)]
pub struct CreateFlashcardRequest {
    pub front: String,
    pub back: String,
    pub cloze_text: Option<String>,
    pub hint: Option<String>,
    pub tags: Option<Vec<String>>,
    pub source_id: Option<String>,
    pub notebook_id: String,
    pub status: Option<String>,
    pub needs_review: Option<bool>,
    pub generation_source: Option<String>,
    pub template_id: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateFlashcardRequest {
    pub front: Option<String>,
    pub back: Option<String>,
    pub cloze_text: Option<String>,
    pub hint: Option<String>,
    pub tags: Option<Vec<String>>,
    pub status: Option<String>,
    pub needs_review: Option<bool>,
}

/// Request to submit a review rating for a flashcard.
#[derive(Deserialize)]
pub struct ReviewFlashcardRequest {
    /// FSRS rating: 1=Again, 2=Hard, 3=Good, 4=Easy
    pub rating: u32,
}

/// FSRS settings read from runtime_settings.
#[derive(Debug, Clone, Default)]
pub struct FsrsSettings {
    pub desired_retention: f32,
    pub new_cards_per_day: i32,
}

/// Read FSRS scheduling parameters from runtime_settings.
/// Returns defaults if the row or columns are missing.
fn read_fsrs_settings(conn: &rusqlite::Connection) -> Result<FsrsSettings, String> {
    let settings: Option<serde_json::Value> = query_row(
        conn,
        "SELECT fsrs_desired_retention, fsrs_new_cards_per_day, fsrs_leech_threshold
         FROM runtime_settings
         WHERE id = 'open_notebook:runtime_settings'",
        vec![],
        |row| {
            Ok(serde_json::json!({
                "desired_retention": row.get::<_, Option<f64>>(0).unwrap_or(None),
                "new_cards_per_day": row.get::<_, Option<i32>>(1).unwrap_or(None),
                "leech_threshold": row.get::<_, Option<i32>>(2).unwrap_or(None),
            }))
        },
    )?;

    let s = settings.ok_or_else(|| "runtime_settings row not found".to_string())?;

    let desired_retention = s
        .get("desired_retention")
        .and_then(|v| v.as_f64())
        .unwrap_or(0.90) as f32;
    let new_cards_per_day = s
        .get("new_cards_per_day")
        .and_then(|v| v.as_i64())
        .map(|v| v as i32)
        .unwrap_or(20);

    Ok(FsrsSettings {
        desired_retention,
        new_cards_per_day,
    })
}

/// Query parameters for fetching due flashcards.
#[derive(Deserialize)]
pub struct DueFlashcardsRequest {
    #[serde(default)]
    pub notebook_id: String,
    #[serde(default)]
    pub limit: Option<i32>,
}

fn flashcard_from_row(row: &rusqlite::Row<'_>) -> Result<FlashcardResponse, String> {
    Ok(FlashcardResponse {
        id: row.get(0).map_err(|e| e.to_string())?,
        front: row.get(1).map_err(|e| e.to_string())?,
        back: row.get(2).map_err(|e| e.to_string())?,
        cloze_text: row.get(3).map_err(|e| e.to_string())?,
        hint: row.get(4).map_err(|e| e.to_string())?,
        tags: serde_json::from_str(
            &row.get::<_, String>(5).map_err(|e| e.to_string())?,
        ).unwrap_or_default(),
        source_id: row.get(6).map_err(|e| e.to_string())?,
        notebook_id: row.get(7).map_err(|e| e.to_string())?,
        status: row.get(8).map_err(|e| e.to_string())?,
        // needs_review is computed from state + next_review_date, not trusted
        // from the DB column, because the stored value can go stale.
        // A card needs review if it's overdue (next_review_date <= now) or
        // brand new (next_review_date is None and state is "new").
        needs_review: {
            let next_review_date: Option<String> =
                row.get::<_, Option<String>>(12).map_err(|e| e.to_string())?;
            let state: String = row.get(14).map_err(|e| e.to_string())?;
            let now = Utc::now().to_rfc3339();
            match next_review_date {
                Some(ref nr_date) => nr_date <= &now,
                None => matches!(state.as_str(), "new"),
            }
        },
        stability: row.get::<_, f64>(10).map_err(|e| e.to_string())?,
        difficulty: row.get::<_, f64>(11).map_err(|e| e.to_string())?,
        next_review_date: row.get::<_, Option<String>>(12).map_err(|e| e.to_string())?,
        lapses: row.get::<_, i32>(13).map_err(|e| e.to_string())?,
        state: row.get(14).map_err(|e| e.to_string())?,
        elapsed_days: row.get::<_, f64>(15).map_err(|e| e.to_string())?,
        generation_source: row.get(16).map_err(|e| e.to_string())?,
        template_id: row.get(17).map_err(|e| e.to_string())?,
        model: row.get(17).map_err(|e| e.to_string())?,
        guid: row.get(18).map_err(|e| e.to_string())?,
        created_at: row.get(19).map_err(|e| e.to_string())?,
        updated_at: row.get(20).map_err(|e| e.to_string())?,
    })
}

pub async fn list_flashcards(
    State(state): State<AppState>,
    Query(params): Query<ListFlashcardsRequest>,
) -> crate::AppResult<Json<Vec<FlashcardResponse>>> {
    let notebook_id = params.notebook_id.clone();
    let status = params.status.clone();
    let limit = params.limit.unwrap_or(100);
    let offset = params.offset.unwrap_or(0);
    let db_path = state.db_path.0.clone();
    // Build query with optional filters
    let mut query = String::from(
        "SELECT id, front, back, cloze_text, hint, tags, source_id, notebook_id,
         status, needs_review, stability, difficulty, next_review_date, lapses, state, elapsed_days,
         generation_source, template_id, guid, created_at, updated_at
         FROM flashcards",
    );
    let mut params_vec: Vec<String> = Vec::new();
    let mut param_idx: usize = 1;
    if !notebook_id.is_empty() {
        query.push_str(&format!(" WHERE notebook_id = ?{}", param_idx));
        params_vec.push(notebook_id);
        param_idx += 1;
    }
    if let Some(s) = &status {
        if params_vec.is_empty() {
            query.push_str(&format!(" WHERE status = ?{}", param_idx));
        } else {
            query.push_str(&format!(" AND status = ?{}", param_idx));
        }
        params_vec.push(s.clone());
        param_idx += 1;
    }
    query.push_str(&format!(" ORDER BY updated_at DESC LIMIT ?{} OFFSET ?{}", param_idx, param_idx + 1));
    params_vec.push(limit.to_string());
    params_vec.push(offset.to_string());

    let db_params: Vec<_> = params_vec.iter().map(|p| box_param(p.clone())).collect();

    let result = tokio::task::spawn_blocking(move || -> Result<Vec<FlashcardResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let flashcards: Vec<FlashcardResponse> = query_map(
            &conn,
            &query,
            db_params,
            flashcard_from_row,
        )?;
        Ok(flashcards)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn create_flashcard(
    State(state): State<AppState>,
    Json(request): Json<CreateFlashcardRequest>,
) -> crate::AppResult<Json<FlashcardResponse>> {
    let notebook_id = request.notebook_id.clone();
    let db_path = state.db_path.0.clone();

    let result = tokio::task::spawn_blocking(move || -> Result<FlashcardResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let id = new_id();
        let now = now_iso();
        let tags = request.tags.unwrap_or_default();
        let status = request.status.unwrap_or_else(|| "draft".to_string());
        let needs_review = request.needs_review.unwrap_or(false);
        let template_id = request.template_id.unwrap_or_else(|| "basic".to_string());

        execute(
            &conn,
            "INSERT INTO flashcards (id, front, back, cloze_text, hint, tags, source_id, notebook_id,
             status, needs_review, stability, difficulty, next_review_date, lapses, state, elapsed_days, generation_source, template_id, guid, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18, ?19, ?20, ?21)",
            vec![
                box_param(id.clone()),
                box_param(request.front.clone()),
                box_param(request.back.clone()),
                box_param(request.cloze_text.clone()),
                box_param(request.hint.clone()),
                box_param(serde_json::to_string(&tags).unwrap()),
                box_param(request.source_id.clone()),
                box_param(notebook_id.clone()),
                box_param(status.clone()),
                box_param(if needs_review { 1i32 } else { 0i32 }),
                box_param(0.0f64),
                box_param(0.0f64),
                box_param(None::<String>),
                box_param(0i32),
                box_param("new".to_string()),
                box_param(0.0f64),
                box_param(request.generation_source.clone()),
                box_param(template_id.clone()),
                box_param(None::<String>),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;

        Ok(FlashcardResponse {
            id,
            front: request.front,
            back: request.back,
            cloze_text: request.cloze_text,
            hint: request.hint,
            tags,
            source_id: request.source_id,
            notebook_id,
            status,
            needs_review,
            stability: 0.0,
            difficulty: 0.0,
            next_review_date: None,
            lapses: 0,
            state: "new".to_string(),
            elapsed_days: 0.0,
            generation_source: request.generation_source,
            template_id: template_id.clone(),
            model: template_id,
            guid: None,
            created_at: now.clone(),
            updated_at: now,
        })
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn get_flashcard(
    State(state): State<AppState>,
    Path(card_id): Path<String>,
) -> crate::AppResult<Json<FlashcardResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<FlashcardResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let card: FlashcardResponse = match query_row(
            &conn,
            "SELECT id, front, back, cloze_text, hint, tags, source_id, notebook_id,
             status, needs_review, stability, difficulty, next_review_date, lapses, state, elapsed_days,
             generation_source, template_id, guid, created_at, updated_at
             FROM flashcards WHERE id = ?1",
            vec![box_param(card_id)],
            flashcard_from_row,
        )? {
            Some(c) => c,
            None => return Err("Flashcard not found".to_string()),
        };

        Ok(card)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn update_flashcard(
    State(state): State<AppState>,
    Path(card_id): Path<String>,
    Json(request): Json<UpdateFlashcardRequest>,
) -> crate::AppResult<Json<FlashcardResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<FlashcardResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let now = now_iso();

        if let Some(f) = &request.front {
            execute(
                &conn,
                "UPDATE flashcards SET front = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(f.clone()), box_param(now.clone()), box_param(card_id.clone())],
            )?;
        }
        if let Some(b) = &request.back {
            execute(
                &conn,
                "UPDATE flashcards SET back = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(b.clone()), box_param(now.clone()), box_param(card_id.clone())],
            )?;
        }
        if let Some(s) = &request.status {
            execute(
                &conn,
                "UPDATE flashcards SET status = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(s.clone()), box_param(now.clone()), box_param(card_id.clone())],
            )?;
        }
        if let Some(nr) = request.needs_review {
            execute(
                &conn,
                "UPDATE flashcards SET needs_review = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(if nr { 1i32 } else { 0i32 }), box_param(now.clone()), box_param(card_id.clone())],
            )?;
        }

        let card: FlashcardResponse = match query_row(
            &conn,
            "SELECT id, front, back, cloze_text, hint, tags, source_id, notebook_id,
             status, needs_review, stability, difficulty, next_review_date, lapses, state, elapsed_days,
             generation_source, template_id, guid, created_at, updated_at
             FROM flashcards WHERE id = ?1",
            vec![box_param(card_id)],
            flashcard_from_row,
        )? {
            Some(c) => c,
            None => return Err("Flashcard not found".to_string()),
        };

        Ok(card)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

/// Submit a review rating for a flashcard and advance its FSRS state.
pub async fn review_flashcard(
    State(state): State<AppState>,
    Path(card_id): Path<String>,
    Json(request): Json<ReviewFlashcardRequest>,
) -> crate::AppResult<Json<FlashcardResponse>> {
    let db_path = state.db_path.0.clone();
    let rating = request.rating;

    if rating < 1 || rating > 4 {
        return Err(AppError::BadRequest(
            "rating must be 1 (Again), 2 (Hard), 3 (Good), or 4 (Easy)".to_string(),
        ));
    }

    let result = tokio::task::spawn_blocking(move || -> Result<FlashcardResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

        // Read FSRS settings from runtime_settings
        let fsrs_settings = read_fsrs_settings(&conn)?;

        // Fetch current card state
        let card: FlashcardResponse = match query_row(
            &conn,
            "SELECT id, front, back, cloze_text, hint, tags, source_id, notebook_id,
             status, needs_review, stability, difficulty, next_review_date, lapses, state, elapsed_days,
             generation_source, template_id, guid, created_at, updated_at
             FROM flashcards WHERE id = ?1",
            vec![box_param(card_id.clone())],
            flashcard_from_row,
        )? {
            Some(c) => c,
            None => return Err("Flashcard not found".to_string()),
        };

        // Compute elapsed days since last review (or 0 for new cards)
        let elapsed_days = if let Some(ref nr_date) = card.next_review_date {
            let now = chrono::Utc::now();
            let due = chrono::DateTime::parse_from_rfc3339(nr_date)
                .map_err(|e| e.to_string())?
                .with_timezone(&chrono::Utc);
            (now - due).num_seconds() as f64 / 86400.0
        } else {
            0.0
        };

        // Run FSRS scheduler
        let prev_state = Some((
            card.stability,
            card.difficulty,
            card.state.clone(),
            elapsed_days.max(0.0),
        ));
        let review = schedule_review(prev_state, rating, Some(fsrs_settings.desired_retention));

        let now = now_iso();

        // Persist updated state
        execute(
            &conn,
            "UPDATE flashcards
             SET stability = ?1, difficulty = ?2, next_review_date = ?3, lapses = ?4,
                 state = ?5, elapsed_days = ?6, updated_at = ?7
             WHERE id = ?8",
            vec![
                box_param(review.stability),
                box_param(review.difficulty),
                box_param(review.next_review_date.clone()),
                box_param(card.lapses + review.lapses),
                box_param(review.state.clone()),
                box_param(elapsed_days),
                box_param(now.clone()),
                box_param(card_id.clone()),
            ],
        )?;

        // Record the review event in the reviews table
        let review_id = new_id();
        execute(
            &conn,
            "INSERT INTO reviews (id, card_id, reviewed_at, rating, duration_ms)
             VALUES (?1, ?2, ?3, ?4, ?5)",
            vec![
                box_param(review_id.clone()),
                box_param(card_id.clone()),
                box_param(now.clone()),
                box_param(rating),
                box_param(None::<i64>),
            ],
        )?;

        Ok(FlashcardResponse {
            id: card.id,
            front: card.front,
            back: card.back,
            cloze_text: card.cloze_text,
            hint: card.hint,
            tags: card.tags,
            source_id: card.source_id,
            notebook_id: card.notebook_id,
            status: card.status,
            needs_review: false, // just reviewed, will be due again at next_review_date
            stability: review.stability,
            difficulty: review.difficulty,
            next_review_date: Some(review.next_review_date.clone()),
            lapses: card.lapses + review.lapses,
            state: review.state,
            elapsed_days,
            generation_source: card.generation_source,
            template_id: card.template_id.clone(),
            model: card.template_id,
            guid: card.guid.clone(),
            created_at: card.created_at,
            updated_at: now,
        })
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

/// Return flashcards due for review (next_review_date <= now) for a notebook.
pub async fn due_flashcards(
    State(state): State<AppState>,
    Query(params): Query<DueFlashcardsRequest>,
) -> crate::AppResult<Json<Vec<FlashcardResponse>>> {
    let notebook_id = params.notebook_id.clone();
    let requested_limit = params.limit.unwrap_or(50);
    let db_path = state.db_path.0.clone();
    let now = now_iso();

    let result = tokio::task::spawn_blocking(move || -> Result<Vec<FlashcardResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

        // Cap the due-card limit at fsrs_new_cards_per_day from settings.
        let fsrs_settings = read_fsrs_settings(&conn)?;
        let limit = requested_limit.min(fsrs_settings.new_cards_per_day).max(1);

        // Build query with optional notebook filter — when notebook_id is empty,
        // return due cards across all notebooks (the frontend calls /due without
        // a notebook filter on first load).
        let mut due_query = String::from(
            "SELECT id, front, back, cloze_text, hint, tags, source_id, notebook_id,
             status, needs_review, stability, difficulty, next_review_date, lapses, state, elapsed_days,
             generation_source, template_id, guid, created_at, updated_at
             FROM flashcards WHERE ",
        );
        let mut due_params: Vec<String> = Vec::new();
        let mut param_idx: usize = 1;
        if !notebook_id.is_empty() {
            due_query.push_str(&format!("notebook_id = ?{} AND ", param_idx));
            due_params.push(notebook_id);
            param_idx += 1;
        }
        due_query.push_str(&format!(
            "(state = 'new' OR state = 'learning' OR state = 'relearning' OR next_review_date <= ?{}) ",
            param_idx
        ));
        due_params.push(now);
        param_idx += 1;
        due_query.push_str(&format!(
            "ORDER BY next_review_date ASC, updated_at DESC LIMIT ?{}",
            param_idx
        ));
        due_params.push(limit.to_string());

        let db_params: Vec<_> = due_params.iter().map(|p| box_param(p.clone())).collect();

        let flashcards: Vec<FlashcardResponse> = query_map(
            &conn,
            &due_query,
            db_params,
            flashcard_from_row,
        )?;
        Ok(flashcards)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn delete_flashcard(
    State(state): State<AppState>,
    Path(card_id): Path<String>,
) -> crate::AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let deleted = execute(
            &conn,
            "DELETE FROM flashcards WHERE id = ?1",
            vec![box_param(card_id)],
        )?;
        Ok(deleted > 0)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}
