//! Chat commands — session CRUD, execute, edit message, context.
//! Ported from Tauri cmd/chat.rs
//!
//! Uses Axum HTTP handlers + SQLite via spawn_blocking per DB operation.
//! Provider chain: cloud-first, Ollama local fallback.
//! Provider send uses real ProviderRegistry HTTP clients (no stub).

use axum::{
    extract::{State, Path, Json, Query},
};
use crate::db::{box_param, execute, new_id, now_iso, bool_to_i32, query_map, query_row, Session, Turn, Source, DbPath, ProcessingFlags};
use crate::state::AppState;
use crate::providers::ProviderSendResult;
use crate::AppError;
use serde::{Deserialize, Serialize};
use std::sync::Arc;

// ── Request/Response types ──────────────────────────────────────────────

#[derive(Deserialize)]
pub struct ExecuteChatRequest {
    pub session_id: String,
    pub message: String,
    pub context: serde_json::Value,
    pub model_override: Option<String>,
    pub history_since: Option<String>,
    pub attachments: Option<Vec<String>>,
    pub pc_fallback: Option<bool>,
}

#[derive(Serialize)]
pub struct ExecuteChatResponse {
    pub session_id: String,
    pub messages: Vec<ChatMessage>,
    pub history_selection: Option<HistorySelectionReport>,
    pub cloud_available: bool,
    pub switch_to_cloud_suggested: bool,
    pub provider_id: Option<String>,
    pub model_name: Option<String>,
    pub reasoning: Option<String>,
    pub local_fallback_used: bool,
    pub keyless_cloud_fallback_used: bool,
    pub cloud_exhausted: bool,
    pub fallback_notification: Option<serde_json::Value>,
    pub sources_cited: Vec<String>,
    pub citations: Vec<Citation>,
}

#[derive(Deserialize, Clone, Serialize)]
pub struct ChatMessage {
    pub id: String,
    pub r#type: String,
    pub content: String,
    pub timestamp: Option<String>,
    pub citations: Vec<Citation>,
}

#[derive(Serialize)]
pub struct HistorySelectionReport {
    pub kept_exchanges: i32,
    pub dropped_exchanges: i32,
    pub total_exchanges: i32,
    pub reason: String,
}

/// A citation linking a response claim back to its source passage.
/// `marker` is the literal "[Source N]" text found in the response.
/// `matched_text` is the source passage content that supports the claim.
#[derive(Serialize, Clone, Deserialize)]
pub struct Citation {
    pub source_id: String,
    pub source_title: Option<String>,
    pub marker: String,
    pub matched_text: Option<String>,
}

#[derive(Deserialize)]
pub struct CreateSessionRequest {
    pub notebook_id: String,
    pub title: Option<String>,
    pub model_override: Option<String>,
}

#[derive(Serialize)]
pub struct ChatSessionResponse {
    pub id: String,
    pub title: String,
    pub notebook_id: Option<String>,
    pub created: String,
    pub updated: String,
    pub message_count: Option<i32>,
    pub model_override: Option<String>,
    pub transcript_stored: bool,
    pub transcript_exported: bool,
}

#[derive(Serialize)]
pub struct ChatSessionWithMessagesResponse {
    pub id: String,
    pub title: String,
    pub notebook_id: Option<String>,
    pub created: String,
    pub updated: String,
    pub message_count: i32,
    pub messages: Vec<ChatMessage>,
    pub model_override: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateSessionRequest {
    pub title: Option<String>,
    pub model_override: Option<String>,
}

// ── Build Context ─────────────────────────────────────────────────────

#[derive(Deserialize)]
pub struct BuildContextRequest {
    pub notebook_id: String,
    pub context_config: serde_json::Value,
    pub query: Option<String>,
    pub retrieval_limit: Option<usize>,
}

#[derive(Serialize)]
pub struct BuildContextResponse {
    pub context: serde_json::Value,
    pub token_count: usize,
    pub char_count: usize,
    pub retrieval: Option<serde_json::Value>,
}

// ── DB helpers (run in spawn_blocking) ─────────────────────────────────

fn open_conn(db_path: &str) -> std::result::Result<rusqlite::Connection, AppError> {
    DbPath(db_path.to_string()).open().map_err(|e| AppError::Internal(e.to_string()))
}

fn get_session_from_db(conn: &rusqlite::Connection, session_id: &str) -> std::result::Result<Option<Session>, AppError> {
    crate::db::query_row(
        conn,
        "SELECT id, notebook_id, title, active_provider, deepseek_session_id,
         deepseek_parent_session_id, browser_ai_session_token, created_at,
         last_used_at, model_override FROM sessions WHERE id = ?1",
        vec![box_param(session_id.to_string())],
        |row| {
            Ok(Session {
                id: row.get(0).map_err(|e| e.to_string())?,
                notebook_id: row.get(1).map_err(|e| e.to_string())?,
                title: row.get(2).map_err(|e| e.to_string())?,
                active_provider: row.get(3).map_err(|e| e.to_string())?,
                deepseek_session_id: row.get(4).map_err(|e| e.to_string())?,
                deepseek_parent_session_id: row.get(5).map_err(|e| e.to_string())?,
                browser_ai_session_token: row.get(6).map_err(|e| e.to_string())?,
                created_at: row.get(7).map_err(|e| e.to_string())?,
                last_used_at: row.get(8).map_err(|e| e.to_string())?,
                model_override: row.get(9).map_err(|e| e.to_string())?,
            })
        },
    )
    .map_err(|e| AppError::Internal(e.to_string()))
}

fn get_turns_from_db(conn: &rusqlite::Connection, session_id: &str) -> std::result::Result<Vec<Turn>, AppError> {
    crate::db::query_map(
        conn,
        "SELECT id, session_id, role, content, timestamp, provider, model, editable, attachments, citations
         FROM turns WHERE session_id = ?1 ORDER BY timestamp ASC",
        vec![box_param(session_id.to_string())],
        |row| {
            Ok(Turn {
                id: row.get(0).map_err(|e| e.to_string())?,
                session_id: row.get(1).map_err(|e| e.to_string())?,
                role: row.get(2).map_err(|e| e.to_string())?,
                content: row.get(3).map_err(|e| e.to_string())?,
                timestamp: row.get(4).map_err(|e| e.to_string())?,
                provider: row.get(5).map_err(|e| e.to_string())?,
                model: row.get(6).map_err(|e| e.to_string())?,
                editable: row.get::<_, i32>(7).map_err(|e| e.to_string())? != 0,
                attachments: serde_json::from_str(
                    &row.get::<_, String>(8).map_err(|e| e.to_string())?,
                )
                .unwrap_or_default(),
                citations: row.get(9).map_err(|e| e.to_string())?,
            })
        },
    )
    .map_err(|e| AppError::Internal(e.to_string()))
}

fn insert_turn(
    conn: &rusqlite::Connection,
    id: &str,
    session_id: &str,
    role: &str,
    content: &str,
    timestamp: &str,
    provider: &Option<String>,
    model: &Option<String>,
    editable: bool,
    attachments: &[String],
    citations: Option<&str>,
) -> std::result::Result<usize, AppError> {
    crate::db::execute(
        conn,
        "INSERT INTO turns (id, session_id, role, content, timestamp, provider, model, editable, attachments, citations)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
        vec![
            box_param(id.to_string()),
            box_param(session_id.to_string()),
            box_param(role.to_string()),
            box_param(content.to_string()),
            box_param(timestamp.to_string()),
            box_param(provider.clone()),
            box_param(model.clone()),
            box_param(bool_to_i32(editable)),
            box_param(serde_json::to_string(attachments).unwrap()),
            box_param(citations.map(|c| c.to_string())),
        ],
    )
    .map_err(|e| AppError::Internal(e.to_string()))
}

fn get_processing_flags_from_db(conn: &rusqlite::Connection) -> std::result::Result<ProcessingFlags, AppError> {
    crate::db::query_row(
        conn,
        "SELECT allow_local_processing, local_fallback_by_feature FROM processing_flags WHERE id = 'open_notebook:processing_flags'",
        vec![],
        |row| {
            Ok(ProcessingFlags {
                id: "open_notebook:processing_flags".to_string(),
                allow_local_processing: row.get::<_, i32>(0).map_err(|e| e.to_string())? != 0,
                local_fallback_by_feature: serde_json::from_str(
                    &row.get::<_, String>(1).map_err(|e| e.to_string())?,
                )
                .unwrap_or_default(),
                deepseek_ds_session_id: None,
                deepseek_authorization_token: None,
                deepseek_pc_url: None,
                google_ai_mode_url: None,
                lightpanda_cdp_url: None,
                gemini_api_key: None,
                duck_ai_url: None,
                duck_ai_default_model: None,
                groq_api_key: None,
                nvidia_api_key: None,
                openrouter_api_key: None,
                cloudflare_api_key: None,
                cloudflare_base_url: None,
                ollama_url: None,
                ollama_default_model: None,
                session_cloud_local_switching: true,
                session_auto_compaction_threshold: 0.7,
                session_auto_compaction_hard_limit: 0.95,
                session_high_priority_timeout_days: 30,
                cloud_parse_enabled: true,
                cloud_parse_provider: Some("vlm-run".to_string()),
                sync_dir: None,
                sync_token: None,
                sync_paired_devices: vec![],
                sync_auto_sync: false,
                sync_userspace_only: true,
                sync_notebooks: false,
                sync_sessions: false,
                sync_analytics_enabled: false,
                sync_last_sync_at: None,
                sync_conflict_resolution: "last_write_wins".to_string(),
                provider_configs: serde_json::Value::Null,
                updated_at: now_iso(),
            })
        },
    ).map_err(|e| AppError::Internal(e.to_string()))?.ok_or_else(|| AppError::NotFound("Processing flags not found".to_string()))
}

// ── Commands ────────────────────────────────────────────────────────────

pub async fn execute_chat(
    State(state): State<AppState>,
    Json(request): Json<ExecuteChatRequest>,
) -> crate::AppResult<Json<ExecuteChatResponse>> {
    let session_id = request.session_id.clone();
    let message = request.message.clone();
    let context = request.context.clone();
    let model_override = request.model_override.clone();
    let pc_fallback = request.pc_fallback.unwrap_or(false);
    let db_path = state.db_path.0.clone();
    let db_path_for_later = db_path.clone(); // Keep a copy after first spawn_blocking moves db_path
    let providers = Arc::clone(&state.providers);

    // ── Phase 1: DB operations in spawn_blocking ──
    let (session, mut turns, model_override_resolved) = tokio::task::spawn_blocking(move || -> Result<(Session, Vec<Turn>, Option<String>), AppError> {
        let conn = open_conn(&db_path)?;

        let session: Session = match get_session_from_db(&conn, &session_id)? {
            Some(s) => s,
            None => return Err(AppError::NotFound("Session not found".to_string())),
        };

        // Determine model override
        let model_override = model_override.or(session.model_override.clone());

        // Get existing turns
        let turns = get_turns_from_db(&conn, &session_id)?;

        Ok((session, turns, model_override))
    }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        ?;

    // Resolve provider and model from override (sync, outside spawn_blocking)
    let (requested_provider, requested_model) = resolve_provider_and_model(&model_override_resolved);

    // Build cloud provider chain (requested first, then fallback chain)
    let mut cloud_providers: Vec<String> = Vec::new();
    if let Some(p) = &requested_provider {
        if p != "ollama" {
            cloud_providers.push(p.clone());
        }
    }
    for p in providers.fallback_chain() {
        if p != "ollama" && !cloud_providers.contains(p) {
            cloud_providers.push(p.clone());
        }
    }

    // Add user turn (persist in spawn_blocking)
    let user_turn_id = new_id();
    let user_timestamp = now_iso();
    let user_turn_id_for_db = user_turn_id.clone();
    let user_timestamp_for_db = user_timestamp.clone();
    {
        let db_path_clone = db_path_for_later.clone();
        let session_id_clone = session.id.clone();
        let message_clone = message.clone();
        let model_override_clone = requested_model.clone();
        tokio::task::spawn_blocking(move || -> Result<(), AppError> {
            let conn = open_conn(&db_path_clone)?;
            insert_turn(
                &conn,
                &user_turn_id_for_db,
                &session_id_clone,
                "user",
                &message_clone,
                &user_timestamp_for_db,
                &None,
                &model_override_clone,
                true,
                &[],
                None,
            )?;
            Ok(())
        }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        .map_err(|e| AppError::Internal(format!("{e:?}")))?;
    }

    turns.push(Turn {
        id: user_turn_id,
        session_id: session.id.clone(),
        role: "user".to_string(),
        content: message.clone(),
        timestamp: user_timestamp,
        provider: None,
        model: requested_model.clone(),
        editable: true,
        attachments: vec![],
        citations: None,
    });

    // ── Phase 2: Provider chain (async) ──
    let flags = {
        let db_path_clone = db_path_for_later.clone();
        tokio::task::spawn_blocking(move || -> Result<ProcessingFlags, AppError> {
            let conn = open_conn(&db_path_clone)?;
            get_processing_flags_from_db(&conn)
        }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
    };

    let allow_local = flags.allow_local_processing;

    let mut send_result: Option<ProviderSendResult> = None;
    let mut cloud_exhausted = false;

    // Phase 2a: Try cloud providers
    for provider_id in &cloud_providers {
        let provider = match providers.get(provider_id) {
            Some(p) => p,
            None => { cloud_exhausted = true; continue; }
        };
        if !provider.is_available().await {
            cloud_exhausted = true;
            continue;
        }
        let grounded_prompt = build_grounded_prompt(&message, &context);
        let result = provider.send_message(&grounded_prompt, requested_model.as_deref()).await;
        if result.ok {
            send_result = Some(result);
            cloud_exhausted = false;
            break;
        }
        cloud_exhausted = true;
    }

    // Phase 2b: PseudoMedusa gateway — keyless cloud fallback (Kilo)
    let mut pg_fallback_used = false;
    let mut keyless_cloud_fallback_used = false;
    let mut fallback_notification: Option<serde_json::Value> = None;
    if send_result.is_none() {
        let grounded_prompt = build_grounded_prompt(&message, &context);
        let pg = state.pseudomedusa_gateway.clone();
        if pg.is_configured() {
            let pg_body = serde_json::json!({
                "model": "kilo-auto/free",
                "messages": [{"role": "user", "content": grounded_prompt}],
                "stream": false,
                "max_tokens": 1024,
            });
            if let Some(pg_result) = pg.run_capability("ai.complete", &pg_body).await {
                // Kilo returns OpenAI-compatible JSON: {"choices":[{"message":{"content":"..."}}]}
                // Other providers may return {"type":"text","content":"..."}
                let content = pg_result
                    .get("choices")
                    .and_then(|c| c.get(0))
                    .and_then(|c| c.get("message"))
                    .and_then(|c| c.get("content"))
                    .and_then(|c| c.as_str())
                    .or_else(|| pg_result.get("content").and_then(|c| c.as_str()))
                    .map(|s| s.to_string())
                    .filter(|s| !s.trim().is_empty());
                if let Some(text) = content {
                    send_result = Some(ProviderSendResult {
                        ok: true,
                        response: Some(text),
                        thinking: None,
                        error: None,
                        used_provider: Some("kilo-free".to_string()),
                        model: Some("kilo-auto/free".to_string()),
                    });
                    pg_fallback_used = true;
                    fallback_notification = Some(serde_json::json!({
                        "type": "keyless_cloud_fallback",
                        "message": "All configured cloud providers unavailable. Using keyless Kilo AI Gateway.",
                        "actions": ["continue_kilo", "check_cloud_providers", "open_settings"]
                    }));
                }
            }
        }
    }

    // Phase 2c: Local fallback (Ollama)
    let mut local_fallback_used = false;

    if send_result.is_none() && allow_local {
        let feature_allow_local = flags
            .local_fallback_by_feature
            .as_object()
            .and_then(|m| m.get("chat"))
            .and_then(|v| v.as_bool())
            .unwrap_or(allow_local);

        if feature_allow_local {
            local_fallback_used = true;
            let ollama_model = if requested_provider.as_deref() == Some("ollama") {
                requested_model.clone()
            } else {
                Some("llama3.2:1b-instruct-q2_k".to_string())
            };

            if let Some(ollama_provider) = providers.get("ollama") {
                let grounded_prompt = build_grounded_prompt(&message, &context);
                let result = ollama_provider.send_message(&grounded_prompt, ollama_model.as_deref()).await;
                if result.ok {
                    send_result = Some(result);
                    fallback_notification = Some(serde_json::json!({
                        "type": "local_fallback",
                        "message": "All cloud providers unavailable. Using local Ollama model.",
                        "actions": ["continue_local", "reconnect_cloud", "open_settings"]
                    }));
                }
            }
        }
    }

    // Combine fallback flags: either PseudoMedusa gateway (keyless cloud) or Ollama was used
    keyless_cloud_fallback_used = pg_fallback_used;

    let send_result = send_result.ok_or_else(|| AppError::ProviderUnavailable("All providers unavailable".to_string()))?;
    if !send_result.ok {
        return Err(AppError::ProviderUnavailable(format!("Provider error: {}", send_result.error.unwrap_or_default())));
    }

    let response_text = send_result.response.unwrap_or_default();
    let thinking_text = send_result.thinking.clone();
    let used_provider_id = send_result.used_provider.clone();
    let used_model_name = send_result.model.clone();

    // Compute citations from the assistant response for persistence
    let citations_json = serde_json::to_string(&parse_citations(&response_text, &context))
        .unwrap_or_else(|_| "[]".to_string());
    let citations_json_for_db = citations_json.clone();

    // Add assistant turn (persist in spawn_blocking)
    let assistant_turn_id = new_id();
    let assistant_timestamp = now_iso();
    let assistant_turn_id_for_db = assistant_turn_id.clone();
    let assistant_timestamp_for_db = assistant_timestamp.clone();
    {
        let db_path_clone = db_path_for_later.clone();
        let session_id_clone = session.id.clone();
        let response_text_clone = response_text.clone();
        let used_provider_id_clone = used_provider_id.clone();
        let used_model_name_clone = used_model_name.clone();
        tokio::task::spawn_blocking(move || -> Result<(), AppError> {
            let conn = open_conn(&db_path_clone)?;
            insert_turn(
                &conn,
                &assistant_turn_id_for_db,
                &session_id_clone,
                "assistant",
                &response_text_clone,
                &assistant_timestamp_for_db,
                &used_provider_id_clone,
                &used_model_name_clone,
                true,
                &[],
                Some(&citations_json_for_db),
            )?;
            Ok(())
        }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        .map_err(|e| AppError::Internal(format!("{e:?}")))?;
    }

    // Add assistant turn to the in-memory vector so it appears in the response
    turns.push(Turn {
        id: assistant_turn_id,
        session_id: session.id.clone(),
        role: "assistant".to_string(),
        content: response_text.clone(),
        timestamp: assistant_timestamp.clone(),
        provider: used_provider_id.clone(),
        model: used_model_name.clone(),
        editable: true,
        attachments: vec![],
        citations: Some(citations_json.clone()),
    });

    // Build response messages
    let messages: Vec<ChatMessage> = turns
        .iter()
        .map(|t| ChatMessage {
            id: t.id.clone(),
            r#type: t.role.clone(),
            content: t.content.clone(),
            timestamp: Some(t.timestamp.clone()),
            citations: t.citations
                .as_deref()
                .and_then(|s| serde_json::from_str(s).ok())
                .unwrap_or_default(),
        })
        .collect();

    // Get sources_cited from context
    let sources_cited: Vec<String> = context
        .get("sources")
        .and_then(|s| s.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|s| s.get("id").and_then(|id| id.as_str()).map(|s| s.to_string()))
                .collect()
        })
        .unwrap_or_default();

    // Parse [Source N] markers from the assistant response and map to
    // source metadata. Only sources actually cited in the response appear.
    let citations = parse_citations(&response_text, &context);

    Ok(Json(ExecuteChatResponse {
        session_id: session.id,
        messages,
        history_selection: Some(HistorySelectionReport {
            kept_exchanges: 1,
            dropped_exchanges: 0,
            total_exchanges: 1,
            reason: format!("{} response", used_provider_id.as_deref().unwrap_or("")),
        }),
        cloud_available: !cloud_exhausted,
        switch_to_cloud_suggested: false,
        provider_id: used_provider_id,
        model_name: used_model_name,
        reasoning: thinking_text,
        local_fallback_used,
        keyless_cloud_fallback_used,
        cloud_exhausted,
        fallback_notification,
        sources_cited,
        citations,
    }))
}

/// Build a grounded prompt by prepending retrieved source context.
/// The raw `user_message` is preserved for DB persistence; only the
/// provider invocation receives the grounded version.
fn build_grounded_prompt(user_message: &str, context: &serde_json::Value) -> String {
    let mut blocks: Vec<String> = Vec::new();
    let mut source_idx: usize = 0;

    // Index sources array first, then notes array, sharing a single numbering
    // so [Source N] in the response always maps to the same source.
    if let Some(sources) = context.get("sources").and_then(|v| v.as_array()) {
        for src in sources.iter() {
            let id = src.get("id").and_then(|v| v.as_str()).unwrap_or("unknown");
            let title = src.get("title").and_then(|v| v.as_str()).unwrap_or("Untitled Source");
            let content = src
                .get("content")
                .or_else(|| src.get("full_text"))
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim();

            if !content.is_empty() {
                source_idx += 1;
                blocks.push(format!(
                    "[Source {} | ID: {} | Title: {}]\n{}",
                    source_idx,
                    id,
                    title,
                    content
                ));
            }
        }
    }

    if let Some(notes) = context.get("notes").and_then(|v| v.as_array()) {
        for src in notes.iter() {
            let id = src.get("id").and_then(|v| v.as_str()).unwrap_or("unknown");
            let title = src.get("title").and_then(|v| v.as_str()).unwrap_or("Untitled Source");
            let content = src
                .get("content")
                .or_else(|| src.get("full_text"))
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim();

            if !content.is_empty() {
                source_idx += 1;
                blocks.push(format!(
                    "[Source {} | ID: {} | Title: {}]\n{}",
                    source_idx,
                    id,
                    title,
                    content
                ));
            }
        }
    }

    if blocks.is_empty() {
        return user_message.to_string();
    }

    // SDM439 context budget: ~12,000 chars (~3,000 tokens) for small models
    let joined_context = blocks.join("\n\n---\n\n");
    let safe_context: String = joined_context.chars().take(12_000).collect();

    format!(
        "You are a research assistant. Answer the user's question using ONLY the provided reference sources below. \
         Cite sources inline using [Source N] when referencing facts. If the answer is not contained in the sources, state that clearly.\n\n\
         === REFERENCE SOURCES ===\n{}\n=== END SOURCES ===\n\n\
         User Question: {}",
        safe_context,
        user_message
    )
}

/// Parse [Source N] markers from the assistant response text and map each
/// marker to its source metadata. Only sources actually referenced in the
/// response appear. Deduplicates markers so repeated citations of the same
/// source collapse to a single entry.
fn parse_citations(response_text: &str, context: &serde_json::Value) -> Vec<Citation> {
    let mut citations: Vec<Citation> = Vec::new();
    let mut seen_markers: std::collections::HashSet<usize> = std::collections::HashSet::new();

    // Build filtered lists of non-empty sources/notes, mirroring
    // build_grounded_prompt which only numbers non-empty entries.
    // This keeps [Source N] numbering consistent between prompt and parse.
    let non_empty = |src: &serde_json::Value| -> bool {
        src.get("content")
            .or_else(|| src.get("full_text"))
            .and_then(|v| v.as_str())
            .map(|s| !s.trim().is_empty())
            .unwrap_or(false)
    };
    let filtered_sources: Vec<&serde_json::Value> = context
        .get("sources")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter(|s| non_empty(s)).collect())
        .unwrap_or_default();
    let filtered_notes: Vec<&serde_json::Value> = context
        .get("notes")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter(|s| non_empty(s)).collect())
        .unwrap_or_default();
    let source_count = filtered_sources.len();

    let mut search_from = 0;
    let bytes = response_text.as_bytes();
    while search_from < bytes.len() {
        let remaining = &bytes[search_from..];
        let start = match memmem(remaining, b"[Source ") {
            Some(p) => p,
            None => break,
        };
        let abs_start = search_from + start;
        let after_marker = &bytes[abs_start + 8..]; // skip "[Source "
        let end = match memmem(after_marker, b"]") {
            Some(p) => p,
            None => break,
        };
        let n_str = std::str::from_utf8(&after_marker[..end]).unwrap_or("");
        if let Ok(n) = n_str.parse::<usize>() {
            if n > 0 && n <= source_count + filtered_notes.len() && !seen_markers.contains(&n) {
                seen_markers.insert(n);
                // [Source N] numbers sources first (1..=source_count), then notes
                // (source_count+1..=source_count+filtered_notes.len()), matching
                // build_grounded_prompt's continuous numbering.
                if let Some(src) = filtered_sources.get(n - 1) {
                    let source_id = src
                        .get("id")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string();
                    let source_title = src
                        .get("title")
                        .and_then(|v| v.as_str())
                        .map(|s| s.to_string());
                    let content = src
                        .get("content")
                        .or_else(|| src.get("full_text"))
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .trim()
                        .to_string();

                    citations.push(Citation {
                        source_id,
                        source_title,
                        marker: format!("[Source {}]", n),
                        matched_text: if content.is_empty() {
                            None
                        } else {
                            Some(content)
                        },
                    });
                } else if let Some(note) = filtered_notes.get(n - 1 - source_count) {
                    let note_id = note
                        .get("id")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string();
                    let note_title = note
                        .get("title")
                        .and_then(|v| v.as_str())
                        .map(|s| s.to_string());
                    let content = note
                        .get("content")
                        .or_else(|| note.get("full_text"))
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .trim()
                        .to_string();

                    citations.push(Citation {
                        source_id: note_id,
                        source_title: note_title,
                        marker: format!("[Source {}]", n),
                        matched_text: if content.is_empty() {
                            None
                        } else {
                            Some(content)
                        },
                    });
                }
            }
        }
        search_from = abs_start + end + 1;
    }

    citations
}

/// memmem: find the first occurrence of `needle` in `haystack`.
fn memmem(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() || haystack.len() < needle.len() {
        return None;
    }
    haystack.windows(needle.len()).position(|w| w == needle)
}

// ── Build Context Endpoint ────────────────────────────────────────────

pub async fn build_context(
    State(state): State<AppState>,
    Json(request): Json<BuildContextRequest>,
) -> crate::AppResult<Json<BuildContextResponse>> {
    let notebook_id = request.notebook_id.clone();
    let context_config = request.context_config.clone();
    let query = request.query.clone();
    let query_for_spawn = query.clone();
    let retrieval_limit = request.retrieval_limit.unwrap_or(10);
    let db_path = state.db_path.0.clone();
    let pseudomedusa = state.pseudomedusa.clone();

    // Phase 1: DB operations + keyword scoring in spawn_blocking
    let (context_sources, context_notes, total_chars, top_keyword, query_terms_len) =
        tokio::task::spawn_blocking(move || -> Result<
            (
                Vec<serde_json::Value>,
                Vec<serde_json::Value>,
                usize,
                Vec<(Source, usize)>,
                usize,
            ),
            String,
        > {
            let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

            // Verify notebook exists
            let notebook_exists: bool = query_row(
                &conn,
                "SELECT COUNT(*) FROM notebooks WHERE id = ?1",
                vec![box_param(notebook_id.clone())],
                |row| Ok(row.get::<_, i64>(0).map(|c| c > 0).unwrap_or(false)),
            )
            .map_err(|e| e.to_string())?
            .unwrap_or(false);

            if !notebook_exists {
                return Err(format!("Notebook not found: {}", notebook_id));
            }

            // Get all sources for the notebook
            let sources: Vec<Source> = query_map(
                &conn,
                "SELECT id, notebook_id, title, full_text, raw_text, artifacts, extraction_method,
                 raw_char_count, created_at, updated_at FROM sources WHERE notebook_id = ?1
                 ORDER BY updated_at DESC",
                vec![box_param(notebook_id.clone())],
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
            )
            .map_err(|e| e.to_string())?;

            let source_map: std::collections::HashMap<String, &Source> =
                sources.iter().map(|s| (s.id.clone(), s)).collect();

            // Parse context_config: { sources: Record<string, string>, notes: Record<string, string> }
            let sources_config = context_config
                .get("sources")
                .and_then(|v| v.as_object())
                .cloned()
                .unwrap_or_default();
            let notes_config = context_config
                .get("notes")
                .and_then(|v| v.as_object())
                .cloned()
                .unwrap_or_default();

            let mut context_sources: Vec<serde_json::Value> = Vec::new();
            let mut context_notes: Vec<serde_json::Value> = Vec::new();
            let mut total_chars: usize = 0;

            // Process sources based on selection mode
            for (source_id, mode) in &sources_config {
                let mode_str = mode.as_str().unwrap_or("off");
                if mode_str == "off" {
                    continue;
                }
                let source = match source_map.get(source_id) {
                    Some(s) => s,
                    None => continue,
                };
                let content = match mode_str {
                    "full" => source.full_text.clone(),
                    "insights" => source.full_text.clone().map(|t| {
                        if t.len() > 1500 {
                            format!("{}...", &t[..1500])
                        } else {
                            t
                        }
                    }),
                    _ => continue,
                };
                if let Some(content) = content {
                    let char_count = content.len();
                    total_chars += char_count;
                    context_sources.push(serde_json::json!({
                        "id": source.id,
                        "title": source.title,
                        "content": content,
                        "mode": mode_str,
                        "char_count": char_count,
                        "extraction_method": source.extraction_method,
                        "created_at": source.created_at,
                        "updated_at": source.updated_at,
                    }));
                }
            }

            // Process notes (notes share the sources table; skip if already included as a source)
            let included_ids: std::collections::HashSet<String> = context_sources
                .iter()
                .filter_map(|v| v.get("id").and_then(|id| id.as_str()).map(|s| s.to_string()))
                .collect();

            for (note_id, mode) in &notes_config {
                let mode_str = mode.as_str().unwrap_or("off");
                if mode_str == "off" || included_ids.contains(note_id) {
                    continue;
                }
                let source = match source_map.get(note_id) {
                    Some(s) => s,
                    None => continue,
                };
                let content = match mode_str {
                    "full" => source.full_text.clone(),
                    _ => continue,
                };
                if let Some(content) = content {
                    let char_count = content.len();
                    total_chars += char_count;
                    context_notes.push(serde_json::json!({
                        "id": source.id,
                        "title": source.title,
                        "content": content,
                        "mode": mode_str,
                        "char_count": char_count,
                    }));
                }
            }

            // Keyword-based scoring for candidate selection
            let query_terms: Vec<&str> = query_for_spawn
                .as_deref()
                .unwrap_or("")
                .split_whitespace()
                .filter(|w| w.len() > 2)
                .collect();
            let query_terms_len = query_terms.len();
            let mut scored: Vec<(usize, &Source)> = Vec::new();
            for source in &sources {
                let full_text = source.full_text.as_deref().unwrap_or("");
                let lower_text = full_text.to_lowercase();
                let score = query_terms
                    .iter()
                    .fold(0usize, |acc, term| {
                        if lower_text.contains(&term.to_lowercase()) {
                            acc + 1
                        } else {
                            acc
                        }
                    });
                if score > 0 {
                    scored.push((score, source));
                }
            }
            scored.sort_by(|a, b| b.0.cmp(&a.0));
            let limit = retrieval_limit.min(scored.len());
            let top: Vec<(Source, usize)> = scored
                .into_iter()
                .take(limit)
                .map(|(score, source)| (source.clone(), score))
                .collect();

            Ok((
                context_sources,
                context_notes,
                total_chars,
                top,
                query_terms_len,
            ))
        })
        .await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        .map_err(|e| AppError::Internal(e.to_string()))?;

    // Phase 2: Hybrid embedding retrieval (outside spawn_blocking)
    let mut final_top: Vec<&Source> = top_keyword.iter().map(|(s, _)| s).collect();
    if let Some(q) = &query {
        if !top_keyword.is_empty() && pseudomedusa.is_configured() {
            let batch_texts: Vec<String> = std::iter::once(q.clone())
                .chain(
                    top_keyword
                        .iter()
                        .filter_map(|(s, _)| s.full_text.clone())
                )
                .take(crate::pseudomedusa::MAX_EMBED_CHUNKS + 1)
                .collect();

            if let Some(embeddings) = pseudomedusa.embed(&batch_texts).await {
                if let Some(query_vec) = embeddings.first() {
                    let mut reranked: Vec<(&Source, f32)> = Vec::new();
                    for (i, source) in top_keyword.iter().enumerate() {
                        if let Some(chunk_vec) = embeddings.get(i + 1) {
                            let cosine = crate::pseudomedusa::cosine_similarity(query_vec, chunk_vec);
                            let keyword_score = source.1 as f32 / query_terms_len as f32;
                            let blended = 0.7 * cosine + 0.3 * keyword_score;
                            reranked.push((&source.0, blended));
                        }
                    }
                    reranked.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
                    final_top = reranked.into_iter().map(|(s, _)| s).collect();
                }
            }
        }
    }

    // Phase 3: Build response
    let chunks = final_top.len();
    let documents = final_top
        .iter()
        .map(|s| s.id.as_str())
        .collect::<std::collections::HashSet<_>>()
        .len();
    let characters: usize = final_top
        .iter()
        .filter_map(|s| s.full_text.as_ref().map(|t| t.len()))
        .sum();

    let mode = if chunks > 0 { "retrieval" } else { "empty" };

    let retrieval = Some(serde_json::json!({
        "mode": mode,
        "chunks": chunks,
        "documents": documents,
        "characters": characters,
    }));

    let token_count = total_chars / 4; // rough token estimate

    Ok(Json(BuildContextResponse {
        context: serde_json::json!({
            "sources": context_sources,
            "notes": context_notes,
        }),
        token_count,
        char_count: total_chars,
        retrieval,
    }))
}

#[derive(Deserialize)]
pub struct GetSessionsQuery {
    pub notebook_id: String,
}

pub async fn get_sessions(
    State(state): State<AppState>,
    Query(query): Query<GetSessionsQuery>,
) -> crate::AppResult<Json<Vec<ChatSessionResponse>>> {
    let notebook_id = query.notebook_id.clone();
    let db_path = state.db_path.0.clone();

    let result = tokio::task::spawn_blocking(move || -> Result<Vec<ChatSessionResponse>, AppError> {
        let conn = open_conn(&db_path)?;
        let sessions: Vec<ChatSessionResponse> = query_map(
            &conn,
            "SELECT id, title, notebook_id, created_at, last_used_at, model_override FROM sessions
             WHERE notebook_id = ?1 ORDER BY last_used_at DESC",
            vec![box_param(notebook_id)],
            |row| {
                Ok(ChatSessionResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    title: row.get(1).map_err(|e| e.to_string())?,
                    notebook_id: row.get(2).map_err(|e| e.to_string())?,
                    created: row.get(3).map_err(|e| e.to_string())?,
                    updated: row.get(4).map_err(|e| e.to_string())?,
                    message_count: None,
                    model_override: row.get(5).map_err(|e| e.to_string())?,
                    transcript_stored: false,
                    transcript_exported: false,
                })
            },
        )?;
        Ok(sessions)
    }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        ?;

    Ok(Json(result))
}

pub async fn create_session(
    State(state): State<AppState>,
    Json(request): Json<CreateSessionRequest>,
) -> crate::AppResult<Json<ChatSessionResponse>> {
    let notebook_id = request.notebook_id.clone();
    let title = request.title.clone();
    let model_override = request.model_override.clone();
    let db_path = state.db_path.0.clone();

    let result = tokio::task::spawn_blocking(move || -> Result<ChatSessionResponse, AppError> {
        let conn = open_conn(&db_path)?;
        let id = new_id();
        let now = now_iso();
        let title_val = title.unwrap_or_else(|| format!("Chat Session {}", now));

        execute(
            &conn,
            "INSERT INTO sessions (id, notebook_id, title, active_provider, created_at, last_used_at, model_override)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
            vec![
                box_param(id.clone()),
                box_param(notebook_id.clone()),
                box_param(title_val.clone()),
                box_param(Option::<String>::None),
                box_param(now.clone()),
                box_param(now.clone()),
                box_param(model_override),
            ],
        )?;

        Ok(ChatSessionResponse {
            id,
            title: title_val,
            notebook_id: Some(notebook_id),
            created: now.clone(),
            updated: now,
            message_count: Some(0),
            model_override: request.model_override,
            transcript_stored: false,
            transcript_exported: false,
        })
    }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        ?;

    Ok(Json(result))
}

pub async fn get_session(
    State(state): State<AppState>,
    Path(session_id): Path<String>,
) -> crate::AppResult<Json<ChatSessionWithMessagesResponse>> {
    let session_id = session_id.clone();
    let db_path = state.db_path.0.clone();

    let result = tokio::task::spawn_blocking(move || -> Result<ChatSessionWithMessagesResponse, AppError> {
        let conn = open_conn(&db_path)?;
        let session: Session = match get_session_from_db(&conn, &session_id)? {
            Some(s) => s,
            None => return Err(AppError::NotFound("Session not found".to_string())),
        };

        let messages: Vec<ChatMessage> = query_map(
            &conn,
            "SELECT id, role, content, timestamp, citations FROM turns WHERE session_id = ?1 ORDER BY timestamp ASC",
            vec![box_param(session_id.clone())],
            |row| {
                let citations_json: Option<String> = row.get(4).map_err(|e| e.to_string())?;
                let citations: Vec<Citation> = citations_json
                    .as_deref()
                    .and_then(|s| serde_json::from_str(s).ok())
                    .unwrap_or_default();
                Ok(ChatMessage {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    r#type: row.get(1).map_err(|e| e.to_string())?,
                    content: row.get(2).map_err(|e| e.to_string())?,
                    timestamp: row.get(3).map_err(|e| e.to_string())?,
                    citations,
                })
            },
        )?;

        Ok(ChatSessionWithMessagesResponse {
            id: session.id,
            title: session.title,
            notebook_id: session.notebook_id,
            created: session.created_at,
            updated: session.last_used_at,
            message_count: messages.len() as i32,
            messages,
            model_override: session.model_override,
        })
    }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        ?;

    Ok(Json(result))
}

pub async fn update_session(
    State(state): State<AppState>,
    Path(session_id): Path<String>,
    Json(request): Json<UpdateSessionRequest>,
) -> crate::AppResult<Json<ChatSessionResponse>> {
    let title = request.title.clone();
    let model_override = request.model_override.clone();
    let session_id = session_id.clone();
    let db_path = state.db_path.0.clone();

    let result = tokio::task::spawn_blocking(move || -> Result<ChatSessionResponse, AppError> {
        let conn = open_conn(&db_path)?;
        let now = now_iso();

        if let Some(t) = &title {
            execute(
                &conn,
                "UPDATE sessions SET title = ?1, last_used_at = ?2 WHERE id = ?3",
                vec![box_param(t.clone()), box_param(now.clone()), box_param(session_id.clone())],
            )?;
        }

        if let Some(mo) = &model_override {
            execute(
                &conn,
                "UPDATE sessions SET model_override = ?1, last_used_at = ?2 WHERE id = ?3",
                vec![box_param(mo.clone()), box_param(now.clone()), box_param(session_id.clone())],
            )?;
        }

        let session: Session = match get_session_from_db(&conn, &session_id)? {
            Some(s) => s,
            None => return Err(AppError::NotFound("Session not found".to_string())),
        };

        Ok(ChatSessionResponse {
            id: session.id,
            title: session.title,
            notebook_id: session.notebook_id,
            created: session.created_at,
            updated: session.last_used_at,
            message_count: None,
            model_override: session.model_override,
            transcript_stored: false,
            transcript_exported: false,
        })
    }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        ?;

    Ok(Json(result))
}

pub async fn delete_session(
    State(state): State<AppState>,
    Path(session_id): Path<String>,
) -> crate::AppResult<Json<bool>> {
    let session_id = session_id.clone();
    let db_path = state.db_path.0.clone();

    let result = tokio::task::spawn_blocking(move || -> Result<bool, AppError> {
        let conn = open_conn(&db_path)?;
        execute(
            &conn,
            "DELETE FROM turns WHERE session_id = ?1",
            vec![box_param(session_id.clone())],
        )?;

        let deleted = execute(
            &conn,
            "DELETE FROM sessions WHERE id = ?1",
            vec![box_param(session_id)],
        )?;

        Ok(deleted > 0)
    }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        ?;

    Ok(Json(result))
}

// ── Internal helpers ──────────────────────────────────────────────────

fn resolve_provider_and_model(
    model_override: &Option<String>,
) -> (Option<String>, Option<String>) {
    match model_override {
        Some(val) => {
            let value = if let Some(stripped) = val.strip_prefix("model:") {
                stripped.to_string()
            } else {
                val.clone()
            };
            if let Some((provider, model)) = value.split_once(':') {
                (Some(provider.to_string()), Some(model.to_string()))
            } else {
                (Some(value), None)
            }
        }
        None => (None, None),
    }
}

// ── Session Continuity ───────────────────────────────────────────────

#[derive(Serialize)]
pub struct SessionSeriesResponse {
    pub session_id: String,
    pub active_provider: Option<String>,
    pub provider_session_id: Option<String>,
    pub series_order: i32,
}

#[derive(Serialize)]
pub struct SessionCountersResponse {
    pub session_id: String,
    pub provider_id: String,
    pub token_count: i64,
    pub reasoning_tokens: i64,
    pub estimated_cost: f64,
    pub total_messages: i32,
}

pub async fn get_session_series(
    State(state): State<AppState>,
    Path(session_id): Path<String>,
) -> crate::AppResult<Json<SessionSeriesResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<SessionSeriesResponse, AppError> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let session: Session = match get_session_from_db(&conn, &session_id)? {
            Some(s) => s,
            None => return Err(AppError::NotFound("Session not found".to_string())),
        };

        Ok(SessionSeriesResponse {
            session_id: session.id,
            active_provider: session.active_provider,
            provider_session_id: session.deepseek_session_id,
            series_order: 0,
        })
    }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        ?;

    Ok(Json(result))
}

pub async fn get_session_counters(
    State(state): State<AppState>,
    Path(session_id): Path<String>,
) -> crate::AppResult<Json<SessionCountersResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<SessionCountersResponse, AppError> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let session: Session = match get_session_from_db(&conn, &session_id)? {
            Some(s) => s,
            None => return Err(AppError::NotFound("Session not found".to_string())),
        };

        // Count messages in session
        let message_count: i32 = query_map(
            &conn,
            "SELECT COUNT(*) as cnt FROM turns WHERE session_id = ?1",
            vec![box_param(session_id.clone())],
            |row| {
                row.get::<_, i64>(0)
                    .map(|cnt| cnt as i32)
                    .map_err(|e| e.to_string())
            },
        )?.first().copied().unwrap_or(0);

        Ok(SessionCountersResponse {
            session_id: session.id,
            provider_id: session.active_provider.unwrap_or_default(),
            token_count: 0,
            reasoning_tokens: 0,
            estimated_cost: 0.0,
            total_messages: message_count,
        })
    }).await
        .map_err(|e| AppError::Internal(format!("{e:?}")))?
        ?;

    Ok(Json(result))
}

// ── Unit tests ──────────────────────────────────────────────────────────

#[cfg(test)]
mod tests {
    use super::*;

    fn ctx(sources: &[(&str, &str, &str)]) -> serde_json::Value {
        serde_json::json!({
            "sources": sources.iter().map(|(id, title, content)| {
                serde_json::json!({
                    "id": id,
                    "title": title,
                    "content": content,
                })
            }).collect::<Vec<_>>()
        })
    }

    #[test]
    fn parse_citations_empty_response() {
        let context = ctx(&[("s1", "Source One", "content one")]);
        let citations = super::parse_citations("Hello there", &context);
        assert!(citations.is_empty());
    }

    #[test]
    fn parse_citations_single_citation() {
        let context = ctx(&[("s1", "Source One", "The sky is blue")]);
        let citations = super::parse_citations(
            "The sky is blue [Source 1]",
            &context,
        );
        assert_eq!(citations.len(), 1);
        assert_eq!(citations[0].source_id, "s1");
        assert_eq!(citations[0].source_title, Some("Source One".to_string()));
        assert_eq!(citations[0].marker, "[Source 1]");
        assert_eq!(citations[0].matched_text, Some("The sky is blue".to_string()));
    }

    #[test]
    fn parse_citations_multiple_citations() {
        let context = ctx(&[
            ("s1", "Source One", "The sky is blue"),
            ("s2", "Source Two", "Grass is green"),
        ]);
        let citations = super::parse_citations(
            "The sky is blue [Source 1] and grass is green [Source 2]",
            &context,
        );
        assert_eq!(citations.len(), 2);
        assert_eq!(citations[0].source_id, "s1");
        assert_eq!(citations[1].source_id, "s2");
    }

    #[test]
    fn parse_citations_dedupes_repeated_markers() {
        let context = ctx(&[("s1", "Source One", "The sky is blue")]);
        let citations = super::parse_citations(
            "[Source 1] says [Source 1] it is blue",
            &context,
        );
        assert_eq!(citations.len(), 1);
        assert_eq!(citations[0].source_id, "s1");
    }

    #[test]
    fn parse_citations_ignores_out_of_range() {
        let context = ctx(&[("s1", "Source One", "The sky is blue")]);
        let citations = super::parse_citations(
            "See [Source 1] and [Source 99]",
            &context,
        );
        assert_eq!(citations.len(), 1);
        assert_eq!(citations[0].source_id, "s1");
    }

    #[test]
    fn parse_citations_no_sources_in_context() {
        let context = serde_json::json!({});
        let citations = super::parse_citations("See [Source 1]", &context);
        assert!(citations.is_empty());
    }

    #[test]
    fn parse_citations_empty_content() {
        let context = ctx(&[("s1", "Source One", "")]);
        // Empty-content sources are filtered out (matching build_grounded_prompt),
        // so [Source 1] does not resolve to the empty source — citations is empty.
        let citations = super::parse_citations(
            "See [Source 1]",
            &context,
        );
        assert!(citations.is_empty(), "empty-content sources should not be citable");
    }

    #[test]
    fn parse_citations_source_zero_ignored() {
        let context = ctx(&[("s1", "Source One", "The sky is blue")]);
        let citations = super::parse_citations("See [Source 0]", &context);
        assert!(citations.is_empty());
    }

    #[test]
    fn parse_citations_resolves_notes_range() {
        let context = serde_json::json!({
            "sources": [
                {"id": "s1", "title": "Source One", "content": "The sky is blue"},
                {"id": "s2", "title": "Source Two", "content": "Grass is green"},
            ],
            "notes": [
                {"id": "n1", "title": "Note One", "content": "Water is wet"},
                {"id": "n2", "title": "Note Two", "content": "Fire is hot"},
            ],
        });
        let citations = super::parse_citations(
            "Sky [Source 1], water [Source 3], fire [Source 4]",
            &context,
        );
        assert_eq!(citations.len(), 3);
        assert_eq!(citations[0].source_id, "s1");
        assert_eq!(citations[0].marker, "[Source 1]");
        assert_eq!(citations[1].source_id, "n1");
        assert_eq!(citations[1].marker, "[Source 3]");
        assert_eq!(citations[2].source_id, "n2");
        assert_eq!(citations[2].marker, "[Source 4]");
    }
}