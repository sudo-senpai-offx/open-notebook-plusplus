//! Training synthetic data (7a).
//!
//! Generates SFT-format training examples from source material via the
//! LLM provider chain. Examples are transient (returned in the response,
//! downloaded as JSONL by the frontend) — only metadata is persisted in
//! `training_runs`.
//!
//! Auth required — not in is_public, matching /api/podcasts and /api/storytelling.

use axum::{extract::State, Json};
use crate::db::{box_param, execute, new_id, now_iso, query_map, DbPath};
use crate::state::AppState;
use crate::{AppError, AppResult};
use serde::{Deserialize, Serialize};

// ── Request / response types ────────────────────────────────────────────

#[derive(Deserialize)]
pub struct SyntheticDataRequest {
    /// Explicit source IDs. When set (with ≥1 entries), wins over notebook_id
    /// for source resolution. Empty array → 400.
    pub source_ids: Option<Vec<String>>,
    /// Notebook to pull all sources from. Used when source_ids is None.
    pub notebook_id: Option<String>,
    /// "alpaca" | "chatml" | "completion". Defaults to "chatml".
    pub format: Option<String>,
    /// Number of examples to generate. Defaults to 10, capped at 100.
    pub count: Option<i32>,
    /// Optional "provider:model" override — same semantics as other endpoints.
    pub model_override: Option<String>,
}

#[derive(Serialize)]
pub struct SyntheticDataResponse {
    pub format: String,
    pub requested_count: i32,
    pub returned_count: i32,
    pub examples: Vec<serde_json::Value>,
    pub model_used: Option<String>,
}

#[derive(Serialize)]
pub struct FormatInfo {
    pub id: String,
    pub name: String,
    pub description: String,
}

#[derive(Serialize)]
pub struct TrainingRunResponse {
    pub id: String,
    pub source_ids: Vec<String>,
    pub notebook_id: Option<String>,
    pub format: String,
    pub requested_count: i32,
    pub returned_count: i32,
    pub model_used: Option<String>,
    pub created_at: String,
}

// ── Internal canonical example shape ────────────────────────────────────

#[derive(Deserialize, Clone)]
struct RawExample {
    instruction: String,
    #[serde(default)]
    input: String,
    output: String,
}

// ── Helpers ─────────────────────────────────────────────────────────────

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

fn build_training_prompt(source_text: &str, count: i32) -> String {
    format!(
        "You are creating training data for fine-tuning a small language model.\n\n\
         Source material:\n---\n{source}\n---\n\n\
         Generate {count} training examples based ONLY on the source material.\n\
         Each example should test the model's ability to recall or apply facts from the source.\n\
         Vary the question types: direct recall, application, comparison, explanation.\n\n\
         Return a JSON array where each object has:\n\
         - \"instruction\": a question or task (string, required)\n\
         - \"input\": optional context to include with the instruction (string, can be empty)\n\
         - \"output\": the model's target response (string, required)\n\n\
         Return ONLY the JSON array. No prose, no markdown code fences.",
        source = source_text,
        count = count,
    )
}

fn parse_examples(raw: &str) -> Result<Vec<RawExample>, String> {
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
    let examples: Vec<RawExample> =
        serde_json::from_str(json_str).map_err(|e| format!("invalid JSON array: {}", e))?;

    if examples.is_empty() {
        return Err("provider returned 0 examples".to_string());
    }
    for (i, ex) in examples.iter().enumerate() {
        if ex.instruction.trim().is_empty() {
            return Err(format!("example {} has empty instruction", i));
        }
        if ex.output.trim().is_empty() {
            return Err(format!("example {} has empty output", i));
        }
    }
    Ok(examples)
}

fn serialize_for_format(examples: &[RawExample], format: &str) -> Vec<serde_json::Value> {
    examples
        .iter()
        .map(|ex| match format {
            "alpaca" => serde_json::json!({
                "instruction": ex.instruction,
                "input": ex.input,
                "output": ex.output,
            }),
            "chatml" => {
                let user_content = if ex.input.trim().is_empty() {
                    ex.instruction.clone()
                } else {
                    format!("{}\n\n{}", ex.instruction, ex.input)
                };
                serde_json::json!({
                    "messages": [
                        {"role": "user", "content": user_content},
                        {"role": "assistant", "content": ex.output},
                    ]
                })
            }
            "completion" => {
                let prompt = if ex.input.trim().is_empty() {
                    ex.instruction.clone()
                } else {
                    format!("{}\n\n{}", ex.instruction, ex.input)
                };
                serde_json::json!({
                    "prompt": prompt,
                    "completion": ex.output,
                })
            }
            _ => unreachable!("format validated before serialization"),
        })
        .collect()
}

// ── Handlers ────────────────────────────────────────────────────────────

/// GET /api/training/formats — supported SFT formats
pub async fn formats() -> AppResult<Json<Vec<FormatInfo>>> {
    Ok(Json(vec![
        FormatInfo {
            id: "alpaca".into(),
            name: "Alpaca".into(),
            description:
                "instruction / input / output — matches the original Alpaca fine-tuning format"
                    .into(),
        },
        FormatInfo {
            id: "chatml".into(),
            name: "ChatML".into(),
            description:
                "messages array with user/assistant roles — compatible with most modern tooling"
                    .into(),
        },
        FormatInfo {
            id: "completion".into(),
            name: "Completion".into(),
            description: "prompt / completion — classic completion-style fine-tuning".into(),
        },
    ]))
}

/// POST /api/training/synthetic-data — generate training examples
pub async fn synthetic_data(
    State(state): State<AppState>,
    Json(request): Json<SyntheticDataRequest>,
) -> AppResult<Json<SyntheticDataResponse>> {
    // ── 1. Validate inputs ──────────────────────────────────────────────
    let format = request.format.as_deref().unwrap_or("chatml").to_string();
    if !matches!(format.as_str(), "alpaca" | "chatml" | "completion") {
        return Err(AppError::BadRequest(format!(
            "unknown format: {} (expected alpaca | chatml | completion)",
            format
        )));
    }
    let count = request.count.unwrap_or(10);
    if count <= 0 {
        return Err(AppError::BadRequest("count must be positive".into()));
    }
    if count > 100 {
        return Err(AppError::BadRequest("count cannot exceed 100".into()));
    }
    if request.source_ids.is_none() && request.notebook_id.is_none() {
        return Err(AppError::BadRequest(
            "must provide source_ids or notebook_id".into(),
        ));
    }

    // Clone before request is moved into spawn_blocking closure
    let notebook_id_clone = request.notebook_id.clone();
    let model_override_clone = request.model_override.clone();

    // ── 2. Resolve sources ──────────────────────────────────────────────
    let db_path = state.db_path.0.clone();
    let (resolved_ids, source_text) = tokio::task::spawn_blocking(
        move || -> Result<(Vec<String>, String), AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            // Fetch (id, full_text) — one query per resolution path
            let rows: Vec<(String, Option<String>)> =
                if let Some(ids) = request.source_ids.clone() {
                    if ids.is_empty() {
                        return Err(AppError::BadRequest(
                            "source_ids cannot be empty".into(),
                        ));
                    }
                    // Build IN clause dynamically
                    let placeholders: Vec<String> =
                        (1..=ids.len()).map(|i| format!("?{}", i)).collect();
                    let sql = format!(
                        "SELECT id, full_text FROM sources WHERE id IN ({})",
                        placeholders.join(",")
                    );
                    let params: Vec<Box<dyn rusqlite::ToSql + Send>> =
                        ids.into_iter().map(box_param).collect();
                    query_map(&conn, &sql, params, |row| {
                        Ok((
                            row.get::<_, String>(0).map_err(|e| e.to_string())?,
                            row.get::<_, Option<String>>(1).unwrap_or(None),
                        ))
                    })
                    .map_err(|e| AppError::Internal(e.to_string()))?
                } else if let Some(nb_id) = request.notebook_id.clone() {
                    query_map(
                        &conn,
                        "SELECT id, full_text FROM sources WHERE notebook_id = ?1",
                        vec![box_param(nb_id)],
                        |row| {
                            Ok((
                                row.get::<_, String>(0).map_err(|e| e.to_string())?,
                                row.get::<_, Option<String>>(1).unwrap_or(None),
                            ))
                        },
                    )
                    .map_err(|e| AppError::Internal(e.to_string()))?
                } else {
                    return Err(AppError::BadRequest(
                        "must provide source_ids or notebook_id".into(),
                    ));
                };

            if rows.is_empty() {
                return Err(AppError::BadRequest(
                    "no matching sources found (source_ids may not exist, or notebook has no sources)"
                        .into(),
                ));
            }

            let mut combined = String::new();
            let mut ids: Vec<String> = Vec::new();
            for (id, text) in rows {
                if let Some(t) = text {
                    if !t.trim().is_empty() {
                        combined.push_str(&t);
                        combined.push_str("\n\n---\n\n");
                        ids.push(id);
                    }
                }
            }
            if combined.trim().is_empty() {
                return Err(AppError::BadRequest(
                    "sources have no extractable text".into(),
                ));
            }
            Ok((ids, combined))
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    // Cap source text so the prompt fits comfortably on small models
    let source_text: String = source_text.chars().take(12_000).collect();

    // ── 3. Build prompt + call providers ────────────────────────────────
    let prompt = build_training_prompt(&source_text, count);

    let mut provider_chain: Vec<String> = Vec::new();
    for p in state.providers.get_all() {
        provider_chain.push(p.provider_id().to_string());
    }
    for p in state.providers.fallback_chain() {
        if !provider_chain.contains(p) {
            provider_chain.push(p.clone());
        }
    }

    let requested_model = request.model_override.as_deref();
    let mut last_error = String::new();
    let mut successful: Option<(String, String)> = None;

    for pid in &provider_chain {
        if let Some(provider) = state.providers.get(pid) {
            if !provider.is_available().await {
                continue;
            }
            let result = provider.send_message(&prompt, requested_model).await;
            if result.ok {
                if let Some(content) = result.response {
                    if !content.trim().is_empty() {
                        let model_used = result
                            .model
                            .clone()
                            .unwrap_or_else(|| pid.clone());
                        successful = Some((content, model_used));
                        break;
                    }
                }
            }
            last_error = result.error.unwrap_or_else(|| "provider failed".into());
        }
    }

    let (raw_content, model_used) = successful.ok_or_else(|| {
        AppError::ProviderUnavailable(format!("All providers failed: {}", last_error))
    })?;

    // ── 4. Parse + serialize ────────────────────────────────────────────
    let examples = parse_examples(&raw_content).map_err(|e| {
        AppError::ProviderUnavailable(format!("Invalid provider response: {}", e))
    })?;
    let returned_count = examples.len() as i32;
    let formatted = serialize_for_format(&examples, &format);

    // ── 5. Log run (best-effort — response is what matters) ─────────────
    let db_path = state.db_path.0.clone();
    let run_id = new_id();
    let now = now_iso();
    let source_ids_json =
        serde_json::to_string(&resolved_ids).unwrap_or_else(|_| "[]".into());
    let format_for_log = format.clone();
    let notebook_id_for_log = notebook_id_clone.clone();
    let model_used_for_log = Some(model_used.clone());

    let _ = tokio::task::spawn_blocking(move || -> Result<(), String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        execute(
            &conn,
            "INSERT INTO training_runs (id, source_ids, notebook_id, format, requested_count, returned_count, model_used, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
            vec![
                box_param(run_id),
                box_param(source_ids_json),
                box_param(notebook_id_for_log),
                box_param(format_for_log),
                box_param(count),
                box_param(returned_count),
                box_param(model_used_for_log),
                box_param(now),
            ],
        )?;
        Ok(())
    })
    .await;

    Ok(Json(SyntheticDataResponse {
        format,
        requested_count: count,
        returned_count,
        examples: formatted,
        model_used: Some(model_used),
    }))
}

/// GET /api/training/runs — recent generation runs (metadata only)
pub async fn list_runs(
    State(state): State<AppState>,
) -> AppResult<Json<Vec<TrainingRunResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Vec<TrainingRunResponse>, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;
            let runs: Vec<TrainingRunResponse> = query_map(
                &conn,
                "SELECT id, source_ids, notebook_id, format, requested_count, returned_count, model_used, created_at
                 FROM training_runs ORDER BY created_at DESC LIMIT 50",
                Vec::new(),
                |row| {
                    let source_ids_json: String = row.get(1).map_err(|e| e.to_string())?;
                    let source_ids: Vec<String> =
                        serde_json::from_str(&source_ids_json).unwrap_or_default();
                    Ok(TrainingRunResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        source_ids,
                        notebook_id: row.get::<_, Option<String>>(2).unwrap_or(None),
                        format: row.get(3).map_err(|e| e.to_string())?,
                        requested_count: row.get(4).map_err(|e| e.to_string())?,
                        returned_count: row.get(5).map_err(|e| e.to_string())?,
                        model_used: row.get::<_, Option<String>>(6).unwrap_or(None),
                        created_at: row.get(7).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;
            Ok(runs)
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}
