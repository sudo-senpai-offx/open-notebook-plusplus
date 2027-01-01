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
use std::collections::HashSet;
use std::sync::Arc;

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
    #[serde(default)]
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

// ── Deterministic metrics (no LLM) ─────────────────────────────────────

#[derive(Debug, Clone, Copy)]
struct Metrics {
    avg_sentence_length: f64,
    type_token_ratio: f64,
    flesch_kincaid: f64,
    passive_voice_ratio: f64,
}

/// Count sentences by splitting on sentence-ending punctuation.
fn count_sentences(text: &str) -> i32 {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return 0;
    }
    // Split on .!? — each run of sentence-ending punctuation ends a sentence.
    let count = trimmed
        .chars()
        .filter(|c| matches!(c, '.' | '!' | '?'))
        .count() as i32;
    if count == 0 {
        // No sentence terminators — treat as one sentence.
        1
    } else {
        count
    }
}

/// Count whitespace-separated tokens.
fn count_words(text: &str) -> i32 {
    text.split_whitespace().count() as i32
}

/// Count unique lowercase tokens.
fn count_unique_tokens(text: &str) -> i32 {
    let mut seen: std::collections::HashSet<String> = std::collections::HashSet::new();
    for tok in text.split_whitespace() {
        seen.insert(tok.to_lowercase());
    }
    seen.len() as i32
}

/// Rough syllable count via vowel-group heuristic.
fn count_syllables(text: &str) -> i32 {
    let mut count = 0i32;
    let mut in_vowel_group = false;
    for c in text.to_lowercase().chars() {
        let is_vowel = matches!(c, 'a' | 'e' | 'i' | 'o' | 'u' | 'y');
        if is_vowel && !in_vowel_group {
            count += 1;
            in_vowel_group = true;
        } else if !is_vowel {
            in_vowel_group = false;
        }
    }
    // Silent 'e' at end usually doesn't add a syllable (but keep ≥ 1 per word).
    for word in text.split_whitespace() {
        let w = word.trim_end_matches(|c: char| !c.is_alphabetic());
        if w.ends_with('e') && w.len() > 1 {
            count = count.saturating_sub(1);
        }
    }
    count.max(1)
}

/// Common past-participle endings used to spot passive voice.
fn is_past_participle(word: &str) -> bool {
    let w = word.trim_end_matches(|c: char| !c.is_alphabetic()).to_lowercase();
    w.ends_with("ed")
        || w.ends_with("en")
        || w.ends_with("n")
        || matches!(
            w.as_str(),
            "gone" | "been" | "done" | "seen" | "known" | "taken" | "broken" | "spoken" | "chosen"
        )
}

fn is_be_verb(word: &str) -> bool {
    matches!(
        word.to_lowercase().trim(),
        "is" | "am" | "are" | "was" | "were" | "be" | "been" | "being"
    )
}

fn count_passive_constructions(text: &str) -> i32 {
    let words: Vec<&str> = text.split_whitespace().collect();
    let mut count = 0i32;
    for i in 0..words.len().saturating_sub(1) {
        if is_be_verb(words[i]) && is_past_participle(words[i + 1]) {
            count += 1;
        }
    }
    count
}

fn avg_sentence_length(text: &str) -> f64 {
    let sentences = count_sentences(text) as f64;
    if sentences == 0.0 {
        return 0.0;
    }
    count_words(text) as f64 / sentences
}

fn type_token_ratio(text: &str) -> f64 {
    let total = count_words(text) as f64;
    if total == 0.0 {
        return 0.0;
    }
    count_unique_tokens(text) as f64 / total
}

fn flesch_kincaid(text: &str) -> f64 {
    let words = count_words(text) as f64;
    let sentences = count_sentences(text) as f64;
    let syllables = count_syllables(text) as f64;
    if words == 0.0 || sentences == 0.0 {
        return 0.0;
    }
    0.39 * (words / sentences) + 11.8 * (syllables / words) - 15.59
}

fn passive_voice_ratio(text: &str) -> f64 {
    let sentences = count_sentences(text) as f64;
    if sentences == 0.0 {
        return 0.0;
    }
    count_passive_constructions(text) as f64 / sentences
}

fn compute_metrics(text: &str) -> Metrics {
    Metrics {
        avg_sentence_length: avg_sentence_length(text),
        type_token_ratio: type_token_ratio(text),
        flesch_kincaid: flesch_kincaid(text),
        passive_voice_ratio: passive_voice_ratio(text),
    }
}

/// Normalized mean absolute difference between draft and profile metrics.
/// Caps prevent outliers from dominating: 30 words/sentence, FK 20.
fn stylometric_delta(draft: &Metrics, profile: &Metrics) -> f64 {
    let d1 = (draft.avg_sentence_length - profile.avg_sentence_length).abs() / 30.0;
    let d2 = (draft.type_token_ratio - profile.type_token_ratio).abs();
    let d3 = (draft.flesch_kincaid - profile.flesch_kincaid).abs() / 20.0;
    let d4 = (draft.passive_voice_ratio - profile.passive_voice_ratio).abs();
    let mean = (d1 + d2 + d3 + d4) / 4.0;
    mean.clamp(0.0, 1.0)
}

fn heuristic_score(delta: f64) -> f64 {
    (1.0 - delta).clamp(0.0, 1.0)
}

// ── Duplicate of storytelling::strip_code_fences (YAGNI — don't refactor) ─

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

// ── LLM response parsing with range-fix ────────────────────────────────

#[derive(Deserialize)]
struct LlmScoreResponse {
    score: f64,
    reasoning: Option<String>,
}

/// Parse LLM JSON response. Range-fix:
///   0..1     → use as-is
///   1..100   → divide by 100 (handles LLMs returning "85" instead of "0.85")
///   else     → error (truly out of range = provider failure)
fn parse_llm_score(raw: &str) -> Result<f64, String> {
    let unfenced = strip_code_fences(raw);
    let start = unfenced
        .find('{')
        .ok_or_else(|| "no JSON object in LLM response".to_string())?;
    let end = unfenced
        .rfind('}')
        .ok_or_else(|| "no JSON object in LLM response".to_string())?;
    if end < start {
        return Err("malformed JSON bounds".to_string());
    }
    let json_str = &unfenced[start..=end];
    let parsed: LlmScoreResponse =
        serde_json::from_str(json_str).map_err(|e| format!("invalid LLM JSON: {}", e))?;
    let score = parsed.score;
    let fixed = if (0.0..=1.0).contains(&score) {
        score
    } else if (1.0..=100.0).contains(&score) {
        score / 100.0
    } else {
        return Err(format!("LLM score out of range: {score}"));
    };
    Ok(fixed.clamp(0.0, 1.0))
}

fn build_style_score_prompt(
    profile_name: &str,
    profile_desc: &str,
    sample_text: &str,
    content: &str,
) -> String {
    format!(
        "You are a writing-style evaluator. Rate how closely a draft matches a target style.\n\n\
         Target style name: {name}\n\
         Target style description: {desc}\n\n\
         Reference exemplar (written in the target style):\n---\n{sample}\n---\n\n\
         Draft to evaluate:\n---\n{draft}\n---\n\n\
         Rate the draft's style match on a scale from 0.0 to 1.0:\n\
         - 0.0 = completely different style\n\
         - 0.5 = some similarities but clearly different\n\
         - 1.0 = indistinguishable from the reference exemplar\n\n\
         Consider: sentence length, vocabulary richness, formality, tone, sentence structure, use of figurative language.\n\n\
         Return ONLY valid JSON, nothing else:\n\
         {{\"score\": 0.85, \"reasoning\": \"brief 1-2 sentence explanation\"}}\n\n\
         No prose before or after. No markdown code fences.",
        name = profile_name,
        desc = profile_desc,
        sample = sample_text,
        draft = content,
    )
}

// ── ScoreStyleRequest + score_content handler ─────────────────────────

#[derive(Deserialize)]
pub struct ScoreStyleRequest {
    pub profile_id: String,
    pub content: String,
    pub model_override: Option<String>,
}

/// POST /api/style/score — score a draft against a style profile.
/// Combines deterministic heuristics with LLM evaluation.
pub async fn score_content(
    State(state): State<AppState>,
    Json(request): Json<ScoreStyleRequest>,
) -> AppResult<Json<StyleScoreResponse>> {
    if request.content.trim().is_empty() {
        return Err(AppError::BadRequest("content must not be empty".to_string()));
    }

    let db_path = state.db_path.0.clone();
    let providers = Arc::clone(&state.providers);
    let profile_id = request.profile_id.clone();
    let content = request.content.clone();
    let model_override = request.model_override.clone();

    // ── Phase 1: fetch profile + llm_weight (DB, sync) ──
    let (profile, llm_weight) = {
        let result = tokio::task::spawn_blocking(
            move || -> Result<(crate::db::StyleProfile, f64), String> {
                let conn = DbPath(db_path.clone()).open().map_err(|e| e.to_string())?;

                let profile: Option<crate::db::StyleProfile> = query_row(
                    &conn,
                    "SELECT id, name, description, sample_text, created_at, updated_at
                     FROM style_profiles WHERE id = ?1",
                    vec![box_param(profile_id.clone())],
                    |row| {
                        Ok(crate::db::StyleProfile {
                            id: row.get(0).map_err(|e| e.to_string())?,
                            name: row.get(1).map_err(|e| e.to_string())?,
                            description: row.get(2).map_err(|e| e.to_string())?,
                            sample_text: row.get(3).map_err(|e| e.to_string())?,
                            created_at: row.get(4).map_err(|e| e.to_string())?,
                            updated_at: row.get(5).map_err(|e| e.to_string())?,
                        })
                    },
                )?;
                let profile = profile.ok_or_else(|| "NOT_FOUND: Profile not found".to_string())?;

                if profile.sample_text.trim().is_empty() {
                    return Err(
                        "BAD_REQUEST: add reference text to this profile before scoring".to_string(),
                    );
                }

                // Read style_scorer_llm_weight from runtime_settings (default 0.60)
                let weight: Option<f64> = query_row(
                    &conn,
                    "SELECT style_scorer_llm_weight FROM runtime_settings WHERE id = 'open_notebook:runtime_settings'",
                    vec![],
                    |row| row.get::<_, f64>(0).map_err(|e| e.to_string()),
                )
                .ok()
                .flatten();
                let llm_weight = weight.unwrap_or(0.60).clamp(0.0, 1.0);

                Ok((profile, llm_weight))
            },
        )
        .await
        .map_err(|e| AppError::Internal(e.to_string()))?;
        match result {
            Ok((p, w)) => (p, w),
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

    // ── Phase 2: deterministic heuristics (sync, no LLM) ──
    let draft_metrics = compute_metrics(&content);
    let profile_metrics = compute_metrics(&profile.sample_text);
    let delta = stylometric_delta(&draft_metrics, &profile_metrics);
    let heuristic = heuristic_score(delta);

    // ── Phase 3: LLM score via provider chain (async) ──
    let prompt = build_style_score_prompt(
        &profile.name,
        &profile.description,
        &profile.sample_text,
        &content,
    );

    // Build provider chain: all registered providers, then fallback chain
    let mut provider_chain: Vec<String> = Vec::new();
    for p in providers.get_all() {
        provider_chain.push(p.provider_id().to_string());
    }
    for p in providers.fallback_chain() {
        if !provider_chain.contains(p) {
            provider_chain.push(p.clone());
        }
    }

    let mut last_error = String::new();
    let mut llm_score: Option<f64> = None;
    let mut llm_reasoning: Option<String> = None;

    for provider_id in &provider_chain {
        if let Some(provider) = providers.get(provider_id) {
            if !provider.is_available().await {
                continue;
            }
            let result = provider.send_message(&prompt, model_override.as_deref()).await;
            let response = result.response;
            let thinking = result.thinking;
            let error = result.error;
            if result.ok {
                if let Some(raw) = response {
                    match parse_llm_score(&raw) {
                        Ok(score) => {
                            llm_score = Some(score);
                            llm_reasoning = thinking;
                            break;
                        }
                        Err(e) => {
                            last_error = format!("LLM parse error: {e}");
                            continue;
                        }
                    }
                }
            }
            last_error = error.unwrap_or_else(|| "provider failed".to_string());
        }
    }

    let llm_score = llm_score.ok_or_else(|| {
        AppError::ProviderUnavailable(format!("All providers unavailable for style scoring: {last_error}"))
    })?;

    // ── Phase 4: blend + save ──
    let combined = llm_weight * llm_score + (1.0 - llm_weight) * heuristic;
    let breakdown = serde_json::json!({
        "avgSentenceLength": draft_metrics.avg_sentence_length,
        "typeTokenRatio": draft_metrics.type_token_ratio,
        "fleschKincaid": draft_metrics.flesch_kincaid,
        "passiveVoice": draft_metrics.passive_voice_ratio,
        "profileAvgSentenceLength": profile_metrics.avg_sentence_length,
        "profileTypeTokenRatio": profile_metrics.type_token_ratio,
        "profileFleschKincaid": profile_metrics.flesch_kincaid,
        "profilePassiveVoice": profile_metrics.passive_voice_ratio,
        "stylometricDelta": delta,
    })
    .to_string();

    let reasoning = llm_reasoning.unwrap_or_else(|| {
        format!(
            "Heuristic delta {:.3} → score {:.3}; LLM match {:.3}",
            delta, heuristic, llm_score
        )
    });

    let db_path = state.db_path.0.clone();
    let score_id = new_id();
    let now = now_iso();
    let profile_id_for_db = profile.id.clone();

    let created = tokio::task::spawn_blocking(move || -> Result<StyleScoreResponse, AppError> {
        let conn = DbPath(db_path).open().map_err(|e| AppError::Internal(e.to_string()))?;
        execute(
            &conn,
            "INSERT INTO style_scores (id, profile_id, content, heuristic_score, llm_score, combined_score, breakdown, reasoning, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            vec![
                box_param(score_id.clone()),
                box_param(profile_id_for_db.clone()),
                box_param(content.clone()),
                box_param(heuristic),
                box_param(llm_score),
                box_param(combined),
                box_param(breakdown.clone()),
                box_param(reasoning.clone()),
                box_param(now.clone()),
            ],
        )?;
        Ok(StyleScoreResponse {
            id: score_id,
            profile_id: profile_id_for_db,
            content,
            heuristic_score: heuristic,
            llm_score,
            combined_score: combined,
            breakdown,
            reasoning,
            created_at: now,
        })
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(created))
}
