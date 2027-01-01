//! Settings commands — get/update processing flags.
//! Ported from Tauri cmd/settings.rs

use axum::{extract::State, Json};
use crate::crypto::Crypto;
use crate::db::{box_param, now_iso, query_row, ProcessingFlags, DbPath};
use crate::state::AppState;
use crate::AppError;
use serde::{Deserialize, Serialize};

#[derive(Serialize)]
pub struct ProcessingFlagsResponse {
    pub allow_local_processing: bool,
    pub local_fallback_by_feature: serde_json::Value,
    pub cloud_parse_enabled: bool,
    pub cloud_parse_provider: Option<String>,
    pub ollama_url: Option<String>,
    pub ollama_default_model: Option<String>,
    pub session_cloud_local_switching: bool,
    pub session_auto_compaction_threshold: f64,
    pub session_auto_compaction_hard_limit: f64,
    pub session_high_priority_timeout_days: i32,
    pub sync_dir: Option<String>,
    pub sync_token: Option<String>,
    pub sync_paired_devices: Vec<String>,
    pub sync_auto_sync: bool,
    pub sync_userspace_only: bool,
    pub sync_notebooks: bool,
    pub sync_sessions: bool,
    pub sync_analytics_enabled: bool,
    pub sync_last_sync_at: Option<String>,
    pub sync_conflict_resolution: String,
}

#[derive(Deserialize)]
pub struct UpdateProcessingFlagsRequest {
    pub allow_local_processing: Option<bool>,
    pub local_fallback_by_feature: Option<serde_json::Value>,
    pub cloud_parse_enabled: Option<bool>,
    pub cloud_parse_provider: Option<String>,
    pub ollama_url: Option<String>,
    pub ollama_default_model: Option<String>,
    pub session_cloud_local_switching: Option<bool>,
    pub session_auto_compaction_threshold: Option<f64>,
    pub session_auto_compaction_hard_limit: Option<f64>,
    pub session_high_priority_timeout_days: Option<i32>,
    pub groq_api_key: Option<String>,
    pub nvidia_api_key: Option<String>,
    pub openrouter_api_key: Option<String>,
    pub gemini_api_key: Option<String>,
    pub cloudflare_api_token: Option<String>,
    pub sync_dir: Option<String>,
    pub sync_token: Option<String>,
    pub sync_paired_devices: Option<Vec<String>>,
    pub sync_auto_sync: Option<bool>,
    pub sync_userspace_only: Option<bool>,
    pub sync_notebooks: Option<bool>,
    pub sync_sessions: Option<bool>,
    pub sync_analytics_enabled: Option<bool>,
    pub sync_last_sync_at: Option<String>,
    pub sync_conflict_resolution: Option<String>,
}

pub async fn get_processing_flags(
    State(state): State<AppState>,
) -> crate::AppResult<Json<ProcessingFlagsResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<ProcessingFlagsResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let row = crate::db::query_row(
            &conn,
            "SELECT allow_local_processing, local_fallback_by_feature, cloud_parse_enabled,
             cloud_parse_provider, ollama_url, ollama_default_model,
             session_cloud_local_switching, session_auto_compaction_threshold,
             session_auto_compaction_hard_limit, session_high_priority_timeout_days,
             sync_dir, sync_token, sync_paired_devices, sync_auto_sync,
             sync_userspace_only, sync_notebooks, sync_sessions,
             sync_analytics_enabled, sync_last_sync_at, sync_conflict_resolution
             FROM processing_flags
             WHERE id = 'open_notebook:processing_flags'",
            vec![],
            |row| {
                Ok(ProcessingFlagsResponse {
                    allow_local_processing: row.get::<_, i32>(0).map_err(|e| e.to_string())? != 0,
                    local_fallback_by_feature: serde_json::from_str(
                        &row.get::<_, String>(1).map_err(|e| e.to_string())?,
                    ).unwrap_or_default(),
                    cloud_parse_enabled: row.get::<_, i32>(2).map_err(|e| e.to_string())? != 0,
                    cloud_parse_provider: row.get(3).map_err(|e| e.to_string())?,
                    ollama_url: row.get(4).map_err(|e| e.to_string())?,
                    ollama_default_model: row.get(5).map_err(|e| e.to_string())?,
                    session_cloud_local_switching: row.get::<_, i32>(6).map_err(|e| e.to_string())? != 0,
                    session_auto_compaction_threshold: row.get(7).map_err(|e| e.to_string())?,
                    session_auto_compaction_hard_limit: row.get(8).map_err(|e| e.to_string())?,
                    session_high_priority_timeout_days: row.get(9).map_err(|e| e.to_string())?,
                    sync_dir: row.get(10).map_err(|e| e.to_string())?,
                    sync_token: row.get(11).map_err(|e| e.to_string())?,
                    sync_paired_devices: serde_json::from_str(
                        &row.get::<_, String>(12).map_err(|e| e.to_string())?,
                    ).unwrap_or_default(),
                    sync_auto_sync: row.get::<_, i32>(13).map_err(|e| e.to_string())? != 0,
                    sync_userspace_only: row.get::<_, i32>(14).map_err(|e| e.to_string())? != 0,
                    sync_notebooks: row.get::<_, i32>(15).map_err(|e| e.to_string())? != 0,
                    sync_sessions: row.get::<_, i32>(16).map_err(|e| e.to_string())? != 0,
                    sync_analytics_enabled: row.get::<_, i32>(17).map_err(|e| e.to_string())? != 0,
                    sync_last_sync_at: row.get(18).map_err(|e| e.to_string())?,
                    sync_conflict_resolution: row.get(19).map_err(|e| e.to_string())?,
                })
            },
        )?;
        match row {
            Some(flags) => Ok(flags),
            None => Err("Processing flags not found".to_string()),
        }
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn update_processing_flags(
    State(state): State<AppState>,
    Json(request): Json<UpdateProcessingFlagsRequest>,
) -> crate::AppResult<Json<ProcessingFlagsResponse>> {
    let now = now_iso();
    let db_path = state.db_path.0.clone();
    let crypto = state.crypto.clone();

    // Build dynamic UPDATE
    let mut updates = Vec::new();
    let mut params: Vec<Box<dyn rusqlite::ToSql + Send>> = Vec::new();

    if let Some(v) = request.allow_local_processing {
        updates.push("allow_local_processing = ?".to_string());
        params.push(box_param(if v { 1i32 } else { 0i32 }));
    }
    if let Some(v) = &request.local_fallback_by_feature {
        updates.push("local_fallback_by_feature = ?".to_string());
        params.push(box_param(serde_json::to_string(v).unwrap()));
    }
    if let Some(v) = request.cloud_parse_enabled {
        updates.push("cloud_parse_enabled = ?".to_string());
        params.push(box_param(if v { 1i32 } else { 0i32 }));
    }
    if let Some(v) = &request.cloud_parse_provider {
        updates.push("cloud_parse_provider = ?".to_string());
        params.push(box_param(v.clone()));
    }
    if let Some(v) = &request.ollama_url {
        updates.push("ollama_url = ?".to_string());
        params.push(box_param(v.clone()));
    }
    if let Some(v) = &request.ollama_default_model {
        updates.push("ollama_default_model = ?".to_string());
        params.push(box_param(v.clone()));
    }
    if let Some(v) = request.session_cloud_local_switching {
        updates.push("session_cloud_local_switching = ?".to_string());
        params.push(box_param(if v { 1i32 } else { 0i32 }));
    }
    if let Some(v) = request.session_auto_compaction_threshold {
        updates.push("session_auto_compaction_threshold = ?".to_string());
        params.push(box_param(v));
    }
    if let Some(v) = request.session_auto_compaction_hard_limit {
        updates.push("session_auto_compaction_hard_limit = ?".to_string());
        params.push(box_param(v));
    }
    if let Some(v) = request.session_high_priority_timeout_days {
        updates.push("session_high_priority_timeout_days = ?".to_string());
        params.push(box_param(v));
    }

    // ── Sync configuration ──
    if let Some(v) = &request.sync_dir {
        updates.push("sync_dir = ?".to_string());
        params.push(box_param(v.clone()));
    }
    if let Some(v) = &request.sync_token {
        updates.push("sync_token = ?".to_string());
        params.push(box_param(v.clone()));
    }
    if let Some(v) = &request.sync_paired_devices {
        updates.push("sync_paired_devices = ?".to_string());
        params.push(box_param(serde_json::to_string(v).unwrap()));
    }
    if let Some(v) = request.sync_auto_sync {
        updates.push("sync_auto_sync = ?".to_string());
        params.push(box_param(if v { 1i32 } else { 0i32 }));
    }
    if let Some(v) = request.sync_userspace_only {
        updates.push("sync_userspace_only = ?".to_string());
        params.push(box_param(if v { 1i32 } else { 0i32 }));
    }
    if let Some(v) = request.sync_notebooks {
        updates.push("sync_notebooks = ?".to_string());
        params.push(box_param(if v { 1i32 } else { 0i32 }));
    }
    if let Some(v) = request.sync_sessions {
        updates.push("sync_sessions = ?".to_string());
        params.push(box_param(if v { 1i32 } else { 0i32 }));
    }
    if let Some(v) = request.sync_analytics_enabled {
        updates.push("sync_analytics_enabled = ?".to_string());
        params.push(box_param(if v { 1i32 } else { 0i32 }));
    }
    if let Some(v) = &request.sync_last_sync_at {
        updates.push("sync_last_sync_at = ?".to_string());
        params.push(box_param(v.clone()));
    }
    if let Some(v) = &request.sync_conflict_resolution {
        updates.push("sync_conflict_resolution = ?".to_string());
        params.push(box_param(v.clone()));
    }

    // ── API keys: encrypt before write ──
    // None   → keep existing ciphertext (column untouched)
    // Some("") → clear column to NULL explicitly
    // Some(val) → encrypt with AES-256-GCM, store base64 ciphertext
    enum KeyOp {
        Skip,
        Clear,
        Encrypted { ciphertext: String, plaintext: String },
    }

    let key_op = |val: Option<String>, crypto: &Crypto| -> Result<KeyOp, String> {
        match val {
            None => Ok(KeyOp::Skip),
            Some(s) if s.trim().is_empty() => Ok(KeyOp::Clear),
            Some(s) => {
                let trimmed = s.trim();
                Ok(KeyOp::Encrypted {
                    ciphertext: crypto.encrypt(trimmed),
                    plaintext: trimmed.to_string(),
                })
            }
        }
    };

    let ops = [
        ("groq", key_op(request.groq_api_key, &crypto)?),
        ("nvidia", key_op(request.nvidia_api_key, &crypto)?),
        ("openrouter", key_op(request.openrouter_api_key, &crypto)?),
        ("gemini", key_op(request.gemini_api_key, &crypto)?),
        ("cloudflare", key_op(request.cloudflare_api_token, &crypto)?),
    ];

    // Collect live_keys updates (provider_id -> plaintext or None)
    let mut live_key_updates: Vec<(String, Option<String>)> = Vec::new();

    for (provider_id, op) in ops {
        match op {
            KeyOp::Skip => {}
            KeyOp::Clear => {
                let col = format!("{}_api_key", provider_id);
                updates.push(format!("{} = NULL", col));
                live_key_updates.push((provider_id.to_string(), None));
            }
            KeyOp::Encrypted { ciphertext, plaintext } => {
                let col = format!("{}_api_key", provider_id);
                updates.push(format!("{} = ?", col));
                params.push(box_param(ciphertext));
                live_key_updates.push((provider_id.to_string(), Some(plaintext)));
            }
        }
    }

    updates.push("updated_at = ?".to_string());
    params.push(box_param(now.clone()));

    if !updates.is_empty() {
        let sql = format!(
            "UPDATE processing_flags SET {} WHERE id = 'open_notebook:processing_flags'",
            updates.join(", ")
        );
        let db_path_clone = db_path.clone();
        tokio::task::spawn_blocking(move || -> Result<(), String> {
            let conn = DbPath(db_path_clone).open().map_err(|e| e.to_string())?;
            crate::db::execute(&conn, &sql, params)?;
            Ok(())
        }).await
        .map_err(|e| AppError::Internal(e.to_string()))?
        .map_err(|e| AppError::Internal(e.to_string()))?;
    }

    // ── Update live_keys so providers pick up new keys without restart ──
    if !live_key_updates.is_empty() {
        let live_keys = state.live_keys.clone();
        tokio::task::spawn_blocking(move || -> Result<(), String> {
            let mut guard = live_keys.try_lock().map_err(|e| e.to_string())?;
            for (provider_id, key_val) in live_key_updates {
                guard.insert(provider_id, key_val);
            }
            Ok(())
        }).await.map_err(|e| AppError::Internal(e.to_string()))?;
    }

    // Return updated flags
    get_processing_flags(State(state)).await
}
