//! System commands — health check, internet probe, auth, credentials,
//! settings, recently-viewed, transformations, episode profiles.
//!
//! All endpoints are backed by real SQLite queries via spawn_blocking.
//! No stubs, no fakes.

use axum::{
    extract::{Path, State, Query},
    Json,
};
use crate::db::{
    box_param, DbPath, EpisodeProfile, MinifluxInboxItem, RecentlyViewed,
    Transformation, execute, new_id, now_iso, bool_to_i32,
};
use crate::state::AppState;
use crate::{AppError, AppResult};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;

// ── Health check ──────────────────────────────────────────────────────

#[derive(Serialize)]
pub struct HealthCheckResponse {
    pub status: String,
    pub version: String,
    pub database: String,
    pub providers_available: Vec<String>,
}

pub async fn health_check(
    State(state): State<AppState>,
) -> AppResult<Json<HealthCheckResponse>> {
    // Verify the database is actually reachable
    let db_path = state.db_path.0.clone();
    let db_ok = tokio::task::spawn_blocking(move || -> bool {
        DbPath(db_path).open().is_ok()
    }).await.unwrap_or(false);

    // Collect provider IDs from the registry
    let providers_available: Vec<String> = state
        .providers
        .get_all()
        .iter()
        .map(|p| p.config().provider_id.clone())
        .collect();

    Ok(Json(HealthCheckResponse {
        status: if db_ok { "ok".to_string() } else { "degraded".to_string() },
        version: env!("CARGO_PKG_VERSION").to_string(),
        database: "sqlite".to_string(),
        providers_available,
    }))
}

// ── Internet probe ────────────────────────────────────────────────────

#[derive(Serialize)]
pub struct InternetProbeResponse {
    pub available: bool,
    pub targets_checked: i32,
    pub targets_reachable: i32,
}

pub async fn probe_internet(
    State(_state): State<AppState>,
) -> AppResult<Json<InternetProbeResponse>> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(5))
        .build()
        .map_err(|e| AppError::Internal(e.to_string()))?;

    let targets = [
        "https://example.com",
        "https://1.1.1.1",
    ];

    let mut reachable = 0;
    for url_str in &targets {
        if let Ok(resp) = client.head((*url_str)).send().await {
            if resp.status().as_u16() < 500 {
                reachable += 1;
            }
        }
    }

    Ok(Json(InternetProbeResponse {
        available: reachable >= 2,
        targets_checked: targets.len() as i32,
        targets_reachable: reachable,
    }))
}

// ── Runtime config ────────────────────────────────────────────────────

#[derive(Serialize)]
pub struct FeatureFlags {
    pub courses: bool,
    pub podcasts: bool,
    pub storytelling: bool,
    pub style_scorer: bool,
    pub social_accounts: bool,
}

#[derive(Serialize)]
pub struct RuntimeConfigResponse {
    pub api_url: String,
    pub features: FeatureFlags,
}

pub async fn get_runtime_config(
    State(state): State<AppState>,
) -> AppResult<Json<RuntimeConfigResponse>> {
    let experimental = std::env::var("ENABLE_EXPERIMENTAL_FEATURES")
        .map(|v| v == "1" || v.eq_ignore_ascii_case("true"))
        .unwrap_or(false);

    // Query PseudoMedusa sidecar for live capability discovery.
    // Returns None immediately when PSEUDOMEDUSA_URL is unset, and max ~500ms
    // on a cache miss when configured — never blocks UI loads.
    let pm_caps = state.pseudomedusa.capabilities().await;

    let features = FeatureFlags {
        courses: experimental,
        podcasts: experimental || pm_caps.as_ref().map(|c| c.tts).unwrap_or(false),
        storytelling: experimental,
        style_scorer: experimental,
        social_accounts: experimental,
    };

    Ok(Json(RuntimeConfigResponse {
        api_url: "http://localhost:5055".to_string(),
        features,
    }))
}

// ── Auth status ───────────────────────────────────────────────────────

#[derive(Serialize)]
pub struct AuthStatusResponse {
    pub auth_enabled: bool,
}

pub async fn auth_status() -> AppResult<Json<AuthStatusResponse>> {
    let auth_enabled = std::env::var("OPEN_NOTEBOOK_PASSWORD")
        .map(|v| !v.is_empty())
        .unwrap_or(false);
    Ok(Json(AuthStatusResponse { auth_enabled }))
}

// ── Credentials status ────────────────────────────────────────────────

#[derive(Serialize)]
pub struct CredentialsStatusResponse {
    pub configured: HashMap<String, bool>,
    pub source: HashMap<String, String>,
    pub encryption_configured: bool,
}

pub async fn credentials_status(
    State(state): State<AppState>,
) -> AppResult<Json<CredentialsStatusResponse>> {
    let encryption_configured = state.crypto.is_configured();
    let db_path = state.db_path.0.clone();
    let flags = tokio::task::spawn_blocking(move || -> Result<serde_json::Value, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        crate::db::query_row(
            &conn,
            "SELECT
             CASE WHEN deepseek_authorization_token IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN groq_api_key IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN nvidia_api_key IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN openrouter_api_key IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN cloudflare_api_key IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN gemini_api_key IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN duck_ai_url IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN ollama_url IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN deepseek_ds_session_id IS NOT NULL THEN 1 ELSE 0 END
             FROM processing_flags
             WHERE id = 'open_notebook:processing_flags'",
            vec![],
            |row| {
                Ok(serde_json::json!({
                    "deepseek": row.get::<_, i32>(0).map_err(|e| e.to_string())? != 0,
                    "groq": row.get::<_, i32>(1).map_err(|e| e.to_string())? != 0,
                    "nvidia": row.get::<_, i32>(2).map_err(|e| e.to_string())? != 0,
                    "openrouter": row.get::<_, i32>(3).map_err(|e| e.to_string())? != 0,
                    "cloudflare": row.get::<_, i32>(4).map_err(|e| e.to_string())? != 0,
                    "gemini": row.get::<_, i32>(5).map_err(|e| e.to_string())? != 0,
                    "duck_ai": row.get::<_, i32>(6).map_err(|e| e.to_string())? != 0,
                    "ollama": row.get::<_, i32>(7).map_err(|e| e.to_string())? != 0,
                    "deepseek_session": row.get::<_, i32>(8).map_err(|e| e.to_string())? != 0,
                }))
            },
        )?.ok_or_else(|| "processing_flags not found".to_string())
    }).await.map_err(|e| AppError::Internal(e.to_string()))?;

    let flags = flags?;

    let mut configured = HashMap::new();
    let mut source = HashMap::new();

    let provider_env_vars: &[(&str, &str, &str)] = &[
        ("deepseek", "DEEPSEEK_API_KEY", "deepseek"),
        ("groq", "GROQ_API_KEY", "groq"),
        ("nvidia", "NVIDIA_API_KEY", "nvidia"),
        ("openrouter", "OPENROUTER_API_KEY", "openrouter"),
        ("cloudflare", "CLOUDFLARE_API_TOKEN", "cloudflare"),
        ("gemini", "GEMINI_API_KEY", "gemini"),
        ("duck_ai", "DUCK_AI_URL", "duck_ai"),
        ("ollama", "OLLAMA_URL", "ollama"),
    ];

    for (provider_id, env_var, flag_key) in provider_env_vars {
        let db_configured = flags
            .get(flag_key)
            .and_then(|v| v.as_bool())
            .unwrap_or(false);

        let env_configured = std::env::var(env_var)
            .map(|v| !v.is_empty())
            .unwrap_or(false);

        let configured_val = db_configured || env_configured;
        configured.insert(provider_id.to_string(), configured_val);

        let src = if db_configured {
            "database".to_string()
        } else if env_configured {
            "environment".to_string()
        } else {
            "none".to_string()
        };
        source.insert(provider_id.to_string(), src);
    }

    Ok(Json(CredentialsStatusResponse {
        configured,
        source,
        encryption_configured,
    }))
}

// ── Credentials env status ────────────────────────────────────────────

pub async fn credentials_env_status() -> AppResult<Json<HashMap<String, bool>>> {
    let mut env_status = HashMap::new();

    let provider_env_vars: &[(&str, &str)] = &[
        ("deepseek", "DEEPSEEK_API_KEY"),
        ("groq", "GROQ_API_KEY"),
        ("nvidia", "NVIDIA_API_KEY"),
        ("openrouter", "OPENROUTER_API_KEY"),
        ("cloudflare", "CLOUDFLARE_API_TOKEN"),
        ("gemini", "GEMINI_API_KEY"),
        ("duck_ai", "DUCK_AI_URL"),
        ("ollama", "OLLAMA_URL"),
    ];

    for (provider_id, env_var) in provider_env_vars {
        let configured = std::env::var(env_var)
            .map(|v| !v.is_empty())
            .unwrap_or(false);
        env_status.insert(provider_id.to_string(), configured);
    }

    Ok(Json(env_status))
}

// ── Recently viewed ───────────────────────────────────────────────────

#[derive(Deserialize)]
pub struct RecentlyViewedQuery {
    pub limit: Option<String>,
}

#[derive(Serialize)]
pub struct RecentlyViewedResponse {
    pub r#type: String,
    pub id: String,
    pub title: String,
    pub last_viewed_at: String,
}

pub async fn recently_viewed(
    State(state): State<AppState>,
    Query(query): Query<RecentlyViewedQuery>,
) -> AppResult<Json<Vec<RecentlyViewedResponse>>> {
    let limit: i32 = query.limit
        .as_deref()
        .and_then(|v| v.parse().ok())
        .unwrap_or(12)
        .min(200);

    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<RecentlyViewedResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        crate::db::query_map(
            &conn,
            "SELECT id, type, title, last_viewed_at FROM recently_viewed
             ORDER BY last_viewed_at DESC LIMIT ?1",
            vec![box_param(limit)],
            |row| {
                Ok(RecentlyViewedResponse {
                    r#type: row.get(1).map_err(|e| e.to_string())?,
                    id: row.get(0).map_err(|e| e.to_string())?,
                    title: row.get(2).map_err(|e| e.to_string())?,
                    last_viewed_at: row.get(3).map_err(|e| e.to_string())?,
                })
            },
        )
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

// ── Settings ──────────────────────────────────────────────────────────

#[derive(Serialize)]
pub struct SettingsResponse {
    pub allow_local_processing: bool,
    pub cloud_parse_enabled: bool,
    pub cloud_parse_provider: Option<String>,
    pub ollama_url: Option<String>,
    pub ollama_default_model: Option<String>,
    pub session_cloud_local_switching: bool,
    pub session_auto_compaction_threshold: f64,
    pub session_auto_compaction_hard_limit: f64,
    pub session_high_priority_timeout_days: i32,
    pub deepseek_ds_session_id_configured: bool,
    pub deepseek_authorization_token_configured: bool,
    pub deepseek_pc_url: Option<String>,
    pub google_ai_mode_url: Option<String>,
    pub lightpanda_cdp_url: Option<String>,
    pub gemini_api_key_configured: bool,
    pub duck_ai_url: Option<String>,
    pub duck_ai_default_model: Option<String>,
    pub groq_api_key_configured: bool,
    pub nvidia_api_key_configured: bool,
    pub openrouter_api_key_configured: bool,
    pub cloudflare_api_key_configured: bool,
    pub cloudflare_base_url: Option<String>,
    // Runtime settings
    pub fallback_chain: Option<String>,
    pub provider_rpm_limits: Option<String>,
    pub deepseek_max_single_turn_chars: Option<i32>,
    pub ack_chunk_chars: Option<i32>,
    pub rolling_history_turns: Option<i32>,
    pub default_artifact_tier: Option<String>,
    pub fsrs_desired_retention: Option<f64>,
    pub fsrs_new_cards_per_day: Option<i32>,
    pub fsrs_leech_threshold: Option<i32>,
    pub storytelling_diversion_budget_max: Option<i32>,
    pub style_scorer_llm_weight: Option<f64>,
    pub podcast_tts_priority: Option<String>,
    pub source_staleness_threshold_hours: Option<i32>,
    pub inbox_auto_sync_enabled: bool,
    pub processing_mode: Option<String>,
    pub tier_1_order: Option<String>,
    pub tier_2_enabled: bool,
    pub tier_3_enabled: bool,
    pub prefer_api_key_providers: bool,
    pub cloud_retry_interval_seconds: Option<i32>,
    pub cloud_retry_max_minutes: Option<i32>,
    pub vault_retention_days: Option<i32>,
}

pub async fn settings_get(
    State(state): State<AppState>,
) -> AppResult<Json<SettingsResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<SettingsResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

        // Read processing_flags as JSON
        let flags: Option<serde_json::Value> = crate::db::query_row(
            &conn,
            "SELECT allow_local_processing, cloud_parse_enabled, cloud_parse_provider,
             ollama_url, ollama_default_model, session_cloud_local_switching,
             session_auto_compaction_threshold, session_auto_compaction_hard_limit,
             session_high_priority_timeout_days, deepseek_pc_url, google_ai_mode_url,
             lightpanda_cdp_url, duck_ai_url, duck_ai_default_model,
             cloudflare_base_url,
             CASE WHEN deepseek_ds_session_id IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN deepseek_authorization_token IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN gemini_api_key IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN groq_api_key IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN nvidia_api_key IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN openrouter_api_key IS NOT NULL THEN 1 ELSE 0 END,
             CASE WHEN cloudflare_api_key IS NOT NULL THEN 1 ELSE 0 END
             FROM processing_flags
             WHERE id = 'open_notebook:processing_flags'",
            vec![],
            |row| {
                Ok(serde_json::json!({
                    "allow_local_processing": row.get::<_, i32>(0).map_err(|e| e.to_string())? != 0,
                    "cloud_parse_enabled": row.get::<_, i32>(1).map_err(|e| e.to_string())? != 0,
                    "cloud_parse_provider": row.get::<_, Option<String>>(2).ok().flatten(),
                    "ollama_url": row.get::<_, Option<String>>(3).ok().flatten(),
                    "ollama_default_model": row.get::<_, Option<String>>(4).ok().flatten(),
                    "session_cloud_local_switching": row.get::<_, i32>(5).map_err(|e| e.to_string())? != 0,
                    "session_auto_compaction_threshold": row.get::<_, f64>(6).map_err(|e| e.to_string())?,
                    "session_auto_compaction_hard_limit": row.get::<_, f64>(7).map_err(|e| e.to_string())?,
                    "session_high_priority_timeout_days": row.get::<_, i32>(8).map_err(|e| e.to_string())?,
                    "deepseek_pc_url": row.get::<_, Option<String>>(9).ok().flatten(),
                    "google_ai_mode_url": row.get::<_, Option<String>>(10).ok().flatten(),
                    "lightpanda_cdp_url": row.get::<_, Option<String>>(11).ok().flatten(),
                    "duck_ai_url": row.get::<_, Option<String>>(12).ok().flatten(),
                    "duck_ai_default_model": row.get::<_, Option<String>>(13).ok().flatten(),
                    "cloudflare_base_url": row.get::<_, Option<String>>(14).ok().flatten(),
                    "deepseek_ds_session_id_configured": row.get::<_, i32>(15).map_err(|e| e.to_string())? != 0,
                    "deepseek_authorization_token_configured": row.get::<_, i32>(16).map_err(|e| e.to_string())? != 0,
                    "gemini_api_key_configured": row.get::<_, i32>(17).map_err(|e| e.to_string())? != 0,
                    "groq_api_key_configured": row.get::<_, i32>(18).map_err(|e| e.to_string())? != 0,
                    "nvidia_api_key_configured": row.get::<_, i32>(19).map_err(|e| e.to_string())? != 0,
                    "openrouter_api_key_configured": row.get::<_, i32>(20).map_err(|e| e.to_string())? != 0,
                    "cloudflare_api_key_configured": row.get::<_, i32>(21).map_err(|e| e.to_string())? != 0,
                }))
            },
        )?;

        // Read runtime_settings as JSON
        let runtime: Option<serde_json::Value> = crate::db::query_row(
            &conn,
            "SELECT fallback_chain, provider_rpm_limits, deepseek_max_single_turn_chars,
             ack_chunk_chars, rolling_history_turns, default_artifact_tier,
             fsrs_desired_retention, fsrs_new_cards_per_day, fsrs_leech_threshold,
             storytelling_diversion_budget_max, style_scorer_llm_weight,
             podcast_tts_priority, source_staleness_threshold_hours,
             inbox_auto_sync_enabled, processing_mode, tier_1_order, tier_2_enabled,
             tier_3_enabled, prefer_api_key_providers, cloud_retry_interval_seconds,
             cloud_retry_max_minutes, vault_retention_days FROM runtime_settings
             WHERE id = 'open_notebook:runtime_settings'",
            vec![],
            |row| {
                Ok(serde_json::json!({
                    "fallback_chain": row.get::<_, Option<String>>(0).unwrap_or(None),
                    "provider_rpm_limits": row.get::<_, Option<String>>(1).unwrap_or(None),
                    "deepseek_max_single_turn_chars": row.get::<_, Option<i32>>(2).unwrap_or(None),
                    "ack_chunk_chars": row.get::<_, Option<i32>>(3).unwrap_or(None),
                    "rolling_history_turns": row.get::<_, Option<i32>>(4).unwrap_or(None),
                    "default_artifact_tier": row.get::<_, Option<String>>(5).unwrap_or(None),
                    "fsrs_desired_retention": row.get::<_, Option<f64>>(6).unwrap_or(None),
                    "fsrs_new_cards_per_day": row.get::<_, Option<i32>>(7).unwrap_or(None),
                    "fsrs_leech_threshold": row.get::<_, Option<i32>>(8).unwrap_or(None),
                    "storytelling_diversion_budget_max": row.get::<_, Option<i32>>(9).unwrap_or(None),
                    "style_scorer_llm_weight": row.get::<_, Option<f64>>(10).unwrap_or(None),
                    "podcast_tts_priority": row.get::<_, Option<String>>(11).unwrap_or(None),
                    "source_staleness_threshold_hours": row.get::<_, Option<i32>>(12).unwrap_or(None),
                    "inbox_auto_sync_enabled": row.get::<_, i32>(13).unwrap_or(0) != 0,
                    "processing_mode": row.get::<_, Option<String>>(14).unwrap_or(None),
                    "tier_1_order": row.get::<_, Option<String>>(15).unwrap_or(None),
                    "tier_2_enabled": row.get::<_, i32>(16).unwrap_or(0) != 0,
                    "tier_3_enabled": row.get::<_, i32>(17).unwrap_or(0) != 0,
                    "prefer_api_key_providers": row.get::<_, i32>(18).unwrap_or(0) != 0,
                    "cloud_retry_interval_seconds": row.get::<_, Option<i32>>(19).unwrap_or(None),
                    "cloud_retry_max_minutes": row.get::<_, Option<i32>>(20).unwrap_or(None),
                    "vault_retention_days": row.get::<_, Option<i32>>(21).unwrap_or(None),
                }))
            },
        )?;

        let flags = flags.ok_or_else(|| "Processing flags not found".to_string())?;
        let runtime = runtime.unwrap_or(serde_json::Value::Null);

        // Merge runtime over flags (runtime takes precedence)
        let mut merged = flags;
        if let serde_json::Value::Object(ref mut map) = merged {
            if let serde_json::Value::Object(ref rt) = runtime {
                for (k, v) in rt {
                    map.insert(k.clone(), v.clone());
                }
            }
        }

        Ok(SettingsResponse {
            allow_local_processing: merged.get("allow_local_processing").and_then(|v| v.as_bool()).unwrap_or(false),
            cloud_parse_enabled: merged.get("cloud_parse_enabled").and_then(|v| v.as_bool()).unwrap_or(false),
            cloud_parse_provider: merged.get("cloud_parse_provider").and_then(|v| v.as_str()).map(|s| s.to_string()),
            ollama_url: merged.get("ollama_url").and_then(|v| v.as_str()).map(|s| s.to_string()),
            ollama_default_model: merged.get("ollama_default_model").and_then(|v| v.as_str()).map(|s| s.to_string()),
            session_cloud_local_switching: merged.get("session_cloud_local_switching").and_then(|v| v.as_bool()).unwrap_or(false),
            session_auto_compaction_threshold: merged.get("session_auto_compaction_threshold").and_then(|v| v.as_f64()).unwrap_or(0.0),
            session_auto_compaction_hard_limit: merged.get("session_auto_compaction_hard_limit").and_then(|v| v.as_f64()).unwrap_or(0.0),
            session_high_priority_timeout_days: merged.get("session_high_priority_timeout_days").and_then(|v| v.as_i64()).map(|v| v as i32).unwrap_or(0),
            deepseek_ds_session_id_configured: merged.get("deepseek_ds_session_id_configured").and_then(|v| v.as_bool()).unwrap_or(false),
            deepseek_authorization_token_configured: merged.get("deepseek_authorization_token_configured").and_then(|v| v.as_bool()).unwrap_or(false),
            deepseek_pc_url: merged.get("deepseek_pc_url").and_then(|v| v.as_str()).map(|s| s.to_string()),
            google_ai_mode_url: merged.get("google_ai_mode_url").and_then(|v| v.as_str()).map(|s| s.to_string()),
            lightpanda_cdp_url: merged.get("lightpanda_cdp_url").and_then(|v| v.as_str()).map(|s| s.to_string()),
            gemini_api_key_configured: merged.get("gemini_api_key_configured").and_then(|v| v.as_bool()).unwrap_or(false),
            duck_ai_url: merged.get("duck_ai_url").and_then(|v| v.as_str()).map(|s| s.to_string()),
            duck_ai_default_model: merged.get("duck_ai_default_model").and_then(|v| v.as_str()).map(|s| s.to_string()),
            groq_api_key_configured: merged.get("groq_api_key_configured").and_then(|v| v.as_bool()).unwrap_or(false),
            nvidia_api_key_configured: merged.get("nvidia_api_key_configured").and_then(|v| v.as_bool()).unwrap_or(false),
            openrouter_api_key_configured: merged.get("openrouter_api_key_configured").and_then(|v| v.as_bool()).unwrap_or(false),
            cloudflare_api_key_configured: merged.get("cloudflare_api_key_configured").and_then(|v| v.as_bool()).unwrap_or(false),
            cloudflare_base_url: merged.get("cloudflare_base_url").and_then(|v| v.as_str()).map(|s| s.to_string()),
            fallback_chain: merged.get("fallback_chain").and_then(|v| v.as_str()).map(|s| s.to_string()),
            provider_rpm_limits: merged.get("provider_rpm_limits").and_then(|v| v.as_str()).map(|s| s.to_string()),
            deepseek_max_single_turn_chars: merged.get("deepseek_max_single_turn_chars").and_then(|v| v.as_i64()).map(|v| v as i32),
            ack_chunk_chars: merged.get("ack_chunk_chars").and_then(|v| v.as_i64()).map(|v| v as i32),
            rolling_history_turns: merged.get("rolling_history_turns").and_then(|v| v.as_i64()).map(|v| v as i32),
            default_artifact_tier: merged.get("default_artifact_tier").and_then(|v| v.as_str()).map(|s| s.to_string()),
            fsrs_desired_retention: merged.get("fsrs_desired_retention").and_then(|v| v.as_f64()),
            fsrs_new_cards_per_day: merged.get("fsrs_new_cards_per_day").and_then(|v| v.as_i64()).map(|v| v as i32),
            fsrs_leech_threshold: merged.get("fsrs_leech_threshold").and_then(|v| v.as_i64()).map(|v| v as i32),
            storytelling_diversion_budget_max: merged.get("storytelling_diversion_budget_max").and_then(|v| v.as_i64()).map(|v| v as i32),
            style_scorer_llm_weight: merged.get("style_scorer_llm_weight").and_then(|v| v.as_f64()),
            podcast_tts_priority: merged.get("podcast_tts_priority").and_then(|v| v.as_str()).map(|s| s.to_string()),
            source_staleness_threshold_hours: merged.get("source_staleness_threshold_hours").and_then(|v| v.as_i64()).map(|v| v as i32),
            inbox_auto_sync_enabled: merged.get("inbox_auto_sync_enabled").and_then(|v| v.as_bool()).unwrap_or(false),
            processing_mode: merged.get("processing_mode").and_then(|v| v.as_str()).map(|s| s.to_string()),
            tier_1_order: merged.get("tier_1_order").and_then(|v| v.as_str()).map(|s| s.to_string()),
            tier_2_enabled: merged.get("tier_2_enabled").and_then(|v| v.as_bool()).unwrap_or(false),
            tier_3_enabled: merged.get("tier_3_enabled").and_then(|v| v.as_bool()).unwrap_or(false),
            prefer_api_key_providers: merged.get("prefer_api_key_providers").and_then(|v| v.as_bool()).unwrap_or(false),
            cloud_retry_interval_seconds: merged.get("cloud_retry_interval_seconds").and_then(|v| v.as_i64()).map(|v| v as i32),
            cloud_retry_max_minutes: merged.get("cloud_retry_max_minutes").and_then(|v| v.as_i64()).map(|v| v as i32),
            vault_retention_days: merged.get("vault_retention_days").and_then(|v| v.as_i64()).map(|v| v as i32),
        })
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

// ── Transformations ───────────────────────────────────────────────────

#[derive(Serialize)]
pub struct TransformationResponse {
    pub id: String,
    pub name: String,
    pub title: String,
    pub description: Option<String>,
    pub prompt: String,
    pub apply_default: bool,
    pub model_id: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

pub async fn transformations_list(
    State(state): State<AppState>,
) -> AppResult<Json<Vec<TransformationResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<TransformationResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        crate::db::query_map(
            &conn,
            "SELECT id, name, title, description, prompt, apply_default, model_id,
             created_at, updated_at FROM transformations ORDER BY name ASC",
            vec![],
            |row| {
                Ok(TransformationResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    name: row.get(1).map_err(|e| e.to_string())?,
                    title: row.get(2).map_err(|e| e.to_string())?,
                    description: row.get(3).map_err(|e| e.to_string())?,
                    prompt: row.get(4).map_err(|e| e.to_string())?,
                    apply_default: row.get::<_, i32>(5).map_err(|e| e.to_string())? != 0,
                    model_id: row.get(6).map_err(|e| e.to_string())?,
                    created_at: row.get(7).map_err(|e| e.to_string())?,
                    updated_at: row.get(8).map_err(|e| e.to_string())?,
                })
            },
        )
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

// ── Episode profiles ──────────────────────────────────────────────────

#[derive(Serialize)]
pub struct EpisodeProfileResponse {
    pub id: String,
    pub name: String,
    pub description: String,
    pub speaker_config: Option<String>,
    pub speaker_config_name: Option<String>,
    pub outline_llm: Option<String>,
    pub transcript_llm: Option<String>,
    pub language: Option<String>,
    pub default_briefing: String,
    pub num_segments: i32,
    pub max_tokens: Option<i32>,
    pub created_at: String,
    pub updated_at: String,
}

pub async fn episode_profiles(
    State(state): State<AppState>,
) -> AppResult<Json<Vec<EpisodeProfileResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<EpisodeProfileResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        crate::db::query_map(
            &conn,
            "SELECT id, name, description, speaker_config, outline_llm, transcript_llm,
             language, default_briefing, num_segments, max_tokens, created_at, updated_at FROM episode_profiles
             ORDER BY name ASC",
            vec![],
            |row| {
                Ok(EpisodeProfileResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    name: row.get(1).map_err(|e| e.to_string())?,
                    description: row.get(2).map_err(|e| e.to_string())?,
                    speaker_config: row.get(3).map_err(|e| e.to_string())?,
                    speaker_config_name: None, // no speaker_profiles table yet
                    outline_llm: row.get(4).map_err(|e| e.to_string())?,
                    transcript_llm: row.get(5).map_err(|e| e.to_string())?,
                    language: row.get(6).map_err(|e| e.to_string())?,
                    default_briefing: row.get(7).map_err(|e| e.to_string())?,
                    num_segments: row.get(8).map_err(|e| e.to_string())?,
                    max_tokens: row.get(9).map_err(|e| e.to_string())?,
                    created_at: row.get(10).map_err(|e| e.to_string())?,
                    updated_at: row.get(11).map_err(|e| e.to_string())?,
                })
            },
        )
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

// ── Transformation request/response types ──────────────────────────────

#[derive(Deserialize)]
pub struct CreateTransformationRequest {
    pub name: String,
    pub title: String,
    pub description: Option<String>,
    pub prompt: String,
    pub apply_default: Option<bool>,
    pub model_id: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateTransformationRequest {
    pub name: Option<String>,
    pub title: Option<String>,
    pub description: Option<String>,
    pub prompt: Option<String>,
    pub apply_default: Option<bool>,
    pub model_id: Option<String>,
}

// ── Transformation CRUD ───────────────────────────────────────────────

pub async fn get_transformation(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<TransformationResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<TransformationResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let t: Option<TransformationResponse> = crate::db::query_row(
            &conn,
            "SELECT id, name, title, description, prompt, apply_default, model_id,
             created_at, updated_at FROM transformations WHERE id = ?1",
            vec![box_param(id.clone())],
            |row| {
                Ok(TransformationResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    name: row.get(1).map_err(|e| e.to_string())?,
                    title: row.get(2).map_err(|e| e.to_string())?,
                    description: row.get(3).map_err(|e| e.to_string())?,
                    prompt: row.get(4).map_err(|e| e.to_string())?,
                    apply_default: row.get::<_, i32>(5).map_err(|e| e.to_string())? != 0,
                    model_id: row.get(6).map_err(|e| e.to_string())?,
                    created_at: row.get(7).map_err(|e| e.to_string())?,
                    updated_at: row.get(8).map_err(|e| e.to_string())?,
                })
            },
        )?;
        Ok(t)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Transformation not found".to_string()))?;

    Ok(Json(result))
}

pub async fn create_transformation(
    State(state): State<AppState>,
    Json(request): Json<CreateTransformationRequest>,
) -> AppResult<Json<TransformationResponse>> {
    if request.name.trim().is_empty() {
        return Err(AppError::BadRequest("name is required".to_string()));
    }
    if request.prompt.trim().is_empty() {
        return Err(AppError::BadRequest("prompt is required".to_string()));
    }

    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<TransformationResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let id = new_id();
        let now = now_iso();

        execute(
            &conn,
            "INSERT INTO transformations (id, name, title, description, prompt, apply_default, model_id, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            vec![
                box_param(id.clone()),
                box_param(request.name.clone()),
                box_param(request.title.clone()),
                box_param(request.description.clone()),
                box_param(request.prompt.clone()),
                box_param(bool_to_i32(request.apply_default.unwrap_or(false))),
                box_param(request.model_id.clone()),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;

        Ok(TransformationResponse {
            id,
            name: request.name,
            title: request.title,
            description: request.description,
            prompt: request.prompt,
            apply_default: request.apply_default.unwrap_or(false),
            model_id: request.model_id,
            created_at: now.clone(),
            updated_at: now,
        })
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn update_transformation(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<UpdateTransformationRequest>,
) -> AppResult<Json<TransformationResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<TransformationResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let now = now_iso();

        if let Some(name) = &request.name {
            if name.trim().is_empty() {
                return Err("name cannot be empty".to_string());
            }
            execute(
                &conn,
                "UPDATE transformations SET name = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(name.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(title) = &request.title {
            execute(
                &conn,
                "UPDATE transformations SET title = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(title.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(description) = &request.description {
            execute(
                &conn,
                "UPDATE transformations SET description = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(description.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(prompt) = &request.prompt {
            if prompt.trim().is_empty() {
                return Err("prompt cannot be empty".to_string());
            }
            execute(
                &conn,
                "UPDATE transformations SET prompt = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(prompt.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(apply_default) = request.apply_default {
            execute(
                &conn,
                "UPDATE transformations SET apply_default = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(bool_to_i32(apply_default)), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(model_id) = &request.model_id {
            execute(
                &conn,
                "UPDATE transformations SET model_id = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(model_id.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }

        let t: Option<TransformationResponse> = crate::db::query_row(
            &conn,
            "SELECT id, name, title, description, prompt, apply_default, model_id,
             created_at, updated_at FROM transformations WHERE id = ?1",
            vec![box_param(id.clone())],
            |row| {
                Ok(TransformationResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    name: row.get(1).map_err(|e| e.to_string())?,
                    title: row.get(2).map_err(|e| e.to_string())?,
                    description: row.get(3).map_err(|e| e.to_string())?,
                    prompt: row.get(4).map_err(|e| e.to_string())?,
                    apply_default: row.get::<_, i32>(5).map_err(|e| e.to_string())? != 0,
                    model_id: row.get(6).map_err(|e| e.to_string())?,
                    created_at: row.get(7).map_err(|e| e.to_string())?,
                    updated_at: row.get(8).map_err(|e| e.to_string())?,
                })
            },
        )?;
        Ok(t)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?  // unwrap JoinError → Result<Option<T>, String>
    .map_err(|e| AppError::Internal(e.to_string()))?  // convert String → AppError, unwrap → Option<T>
    .ok_or_else(|| AppError::NotFound("Transformation not found".to_string()))?;  // None → 404

    Ok(Json(result))
}

pub async fn delete_transformation(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let deleted = execute(
            &conn,
            "DELETE FROM transformations WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(deleted > 0)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    if !result {
        return Err(AppError::NotFound("Transformation not found".to_string()));
    }

    Ok(Json(true))
}

// ── Episode profile request/response types ──────────────────────────────

#[derive(Deserialize)]
pub struct CreateEpisodeProfileRequest {
    pub name: String,
    pub description: Option<String>,
    pub speaker_config: Option<String>,
    pub outline_llm: Option<String>,
    pub transcript_llm: Option<String>,
    pub language: Option<String>,
    pub default_briefing: String,
    pub num_segments: Option<i32>,
    pub max_tokens: Option<i32>,
}

#[derive(Deserialize)]
pub struct UpdateEpisodeProfileRequest {
    pub name: Option<String>,
    pub description: Option<String>,
    pub speaker_config: Option<String>,
    pub outline_llm: Option<String>,
    pub transcript_llm: Option<String>,
    pub language: Option<String>,
    pub default_briefing: Option<String>,
    pub num_segments: Option<i32>,
    pub max_tokens: Option<i32>,
}

// ── Episode profile CRUD ───────────────────────────────────────────────

pub async fn get_episode_profile(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<EpisodeProfileResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<EpisodeProfileResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let ep: Option<EpisodeProfileResponse> = crate::db::query_row(
            &conn,
            "SELECT id, name, description, speaker_config, outline_llm, transcript_llm,
             language, default_briefing, num_segments, max_tokens, created_at, updated_at FROM episode_profiles WHERE id = ?1",
            vec![box_param(id.clone())],
            |row| {
                Ok(EpisodeProfileResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    name: row.get(1).map_err(|e| e.to_string())?,
                    description: row.get(2).map_err(|e| e.to_string())?,
                    speaker_config: row.get(3).map_err(|e| e.to_string())?,
                    speaker_config_name: None,
                    outline_llm: row.get(4).map_err(|e| e.to_string())?,
                    transcript_llm: row.get(5).map_err(|e| e.to_string())?,
                    language: row.get(6).map_err(|e| e.to_string())?,
                    default_briefing: row.get(7).map_err(|e| e.to_string())?,
                    num_segments: row.get(8).map_err(|e| e.to_string())?,
                    max_tokens: row.get(9).map_err(|e| e.to_string())?,
                    created_at: row.get(10).map_err(|e| e.to_string())?,
                    updated_at: row.get(11).map_err(|e| e.to_string())?,
                })
            },
        )?;
        Ok(ep)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Episode profile not found".to_string()))?;

    Ok(Json(result))
}

pub async fn create_episode_profile(
    State(state): State<AppState>,
    Json(request): Json<CreateEpisodeProfileRequest>,
) -> AppResult<Json<EpisodeProfileResponse>> {
    if request.name.trim().is_empty() {
        return Err(AppError::BadRequest("name is required".to_string()));
    }
    if request.default_briefing.trim().is_empty() {
        return Err(AppError::BadRequest("default_briefing is required".to_string()));
    }
    if let Some(num_segments) = request.num_segments {
        if num_segments <= 0 {
            return Err(AppError::BadRequest("num_segments must be greater than 0".to_string()));
        }
    }
    if let Some(max_tokens) = request.max_tokens {
        if max_tokens <= 0 {
            return Err(AppError::BadRequest("max_tokens must be greater than 0".to_string()));
        }
    }

    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<EpisodeProfileResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let id = new_id();
        let now = now_iso();

        execute(
            &conn,
            "INSERT INTO episode_profiles (id, name, description, speaker_config, outline_llm, transcript_llm, language, default_briefing, num_segments, max_tokens, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12)",
            vec![
                box_param(id.clone()),
                box_param(request.name.clone()),
                box_param(request.description.clone().unwrap_or_default()),
                box_param(request.speaker_config.clone()),
                box_param(request.outline_llm.clone()),
                box_param(request.transcript_llm.clone()),
                box_param(request.language.clone()),
                box_param(request.default_briefing.clone()),
                box_param(request.num_segments.unwrap_or(3)),
                box_param(request.max_tokens.clone()),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;

        Ok(EpisodeProfileResponse {
            id,
            name: request.name,
            description: request.description.unwrap_or_default(),
            speaker_config: request.speaker_config,
            speaker_config_name: None,
            outline_llm: request.outline_llm,
            transcript_llm: request.transcript_llm,
            language: request.language,
            default_briefing: request.default_briefing,
            num_segments: request.num_segments.unwrap_or(3),
            max_tokens: request.max_tokens,
            created_at: now.clone(),
            updated_at: now,
        })
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    Ok(Json(result))
}

pub async fn update_episode_profile(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<UpdateEpisodeProfileRequest>,
) -> AppResult<Json<EpisodeProfileResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Option<EpisodeProfileResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let now = now_iso();

        if let Some(name) = &request.name {
            if name.trim().is_empty() {
                return Err("name cannot be empty".to_string());
            }
            execute(
                &conn,
                "UPDATE episode_profiles SET name = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(name.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(description) = &request.description {
            execute(
                &conn,
                "UPDATE episode_profiles SET description = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(description.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(speaker_config) = &request.speaker_config {
            execute(
                &conn,
                "UPDATE episode_profiles SET speaker_config = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(speaker_config.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(outline_llm) = &request.outline_llm {
            execute(
                &conn,
                "UPDATE episode_profiles SET outline_llm = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(outline_llm.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(transcript_llm) = &request.transcript_llm {
            execute(
                &conn,
                "UPDATE episode_profiles SET transcript_llm = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(transcript_llm.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(language) = &request.language {
            execute(
                &conn,
                "UPDATE episode_profiles SET language = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(language.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(default_briefing) = &request.default_briefing {
            if default_briefing.trim().is_empty() {
                return Err("default_briefing cannot be empty".to_string());
            }
            execute(
                &conn,
                "UPDATE episode_profiles SET default_briefing = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(default_briefing.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(num_segments) = request.num_segments {
            if num_segments <= 0 {
                return Err("num_segments must be greater than 0".to_string());
            }
            execute(
                &conn,
                "UPDATE episode_profiles SET num_segments = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(num_segments), box_param(now.clone()), box_param(id.clone())],
            )?;
        }
        if let Some(max_tokens) = &request.max_tokens {
            if *max_tokens <= 0 {
                return Err("max_tokens must be greater than 0".to_string());
            }
            execute(
                &conn,
                "UPDATE episode_profiles SET max_tokens = ?1, updated_at = ?2 WHERE id = ?3",
                vec![box_param(max_tokens.clone()), box_param(now.clone()), box_param(id.clone())],
            )?;
        }

        let ep: Option<EpisodeProfileResponse> = crate::db::query_row(
            &conn,
            "SELECT id, name, description, speaker_config, outline_llm, transcript_llm,
             language, default_briefing, num_segments, max_tokens, created_at, updated_at FROM episode_profiles WHERE id = ?1",
            vec![box_param(id.clone())],
            |row| {
                Ok(EpisodeProfileResponse {
                    id: row.get(0).map_err(|e| e.to_string())?,
                    name: row.get(1).map_err(|e| e.to_string())?,
                    description: row.get(2).map_err(|e| e.to_string())?,
                    speaker_config: row.get(3).map_err(|e| e.to_string())?,
                    speaker_config_name: None,
                    outline_llm: row.get(4).map_err(|e| e.to_string())?,
                    transcript_llm: row.get(5).map_err(|e| e.to_string())?,
                    language: row.get(6).map_err(|e| e.to_string())?,
                    default_briefing: row.get(7).map_err(|e| e.to_string())?,
                    num_segments: row.get(8).map_err(|e| e.to_string())?,
                    max_tokens: row.get(9).map_err(|e| e.to_string())?,
                    created_at: row.get(10).map_err(|e| e.to_string())?,
                    updated_at: row.get(11).map_err(|e| e.to_string())?,
                })
            },
        )?;
        Ok(ep)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?
    .ok_or_else(|| AppError::NotFound("Episode profile not found".to_string()))?;

    Ok(Json(result))
}

pub async fn delete_episode_profile(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let deleted = execute(
            &conn,
            "DELETE FROM episode_profiles WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(deleted > 0)
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;

    if !result {
        return Err(AppError::NotFound("Episode profile not found".to_string()));
    }

    Ok(Json(true))
}
