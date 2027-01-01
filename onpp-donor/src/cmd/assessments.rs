//! Assessments CRUD (5a).
//!
//! Data model:
//! - assessments: mock-exam definition (title, type, question count, optional timer)
//! - assessment_questions: questions belonging to an assessment (MC + T/F)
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
use std::collections::HashMap;
use std::sync::Arc;

// ── Assessment request/response types ──────────────────────────────────

#[derive(Serialize)]
pub struct AssessmentResponse {
    pub id: String,
    pub notebook_id: Option<String>,
    pub title: String,
    pub description: String,
    pub assessment_type: String,
    pub num_questions: i32,
    pub time_limit_seconds: Option<i32>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct CreateAssessmentRequest {
    pub notebook_id: Option<String>,
    pub title: String,
    pub description: Option<String>,
    pub assessment_type: Option<String>,
    pub num_questions: Option<i32>,
    pub time_limit_seconds: Option<i32>,
}

#[derive(Deserialize)]
pub struct UpdateAssessmentRequest {
    pub title: Option<String>,
    pub description: Option<String>,
    pub assessment_type: Option<String>,
    pub num_questions: Option<i32>,
    pub time_limit_seconds: Option<Option<i32>>,
}

#[derive(Deserialize)]
pub struct ListAssessmentsQuery {
    pub notebook_id: Option<String>,
}

// ── Question request/response types ────────────────────────────────────

#[derive(Serialize)]
pub struct AssessmentQuestionResponse {
    pub id: String,
    pub assessment_id: String,
    pub ordinal: i32,
    pub question_text: String,
    pub question_type: String,
    pub options: String,
    pub correct_answer: String,
    pub explanation: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct CreateAssessmentQuestionRequest {
    pub ordinal: Option<i32>,
    pub question_text: String,
    pub question_type: Option<String>,
    pub options: Option<Vec<String>>,
    pub correct_answer: String,
    pub explanation: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateAssessmentQuestionRequest {
    pub ordinal: Option<i32>,
    pub question_text: Option<String>,
    pub question_type: Option<String>,
    pub options: Option<Vec<String>>,
    pub correct_answer: Option<String>,
    pub explanation: Option<String>,
}

// ── Helpers ────────────────────────────────────────────────────────────

fn assessment_response_from_row(row: &rusqlite::Row<'_>) -> Result<AssessmentResponse, String> {
    Ok(AssessmentResponse {
        id: row.get(0).map_err(|e| e.to_string())?,
        notebook_id: row.get(1).map_err(|e| e.to_string())?,
        title: row.get(2).map_err(|e| e.to_string())?,
        description: row.get(3).map_err(|e| e.to_string())?,
        assessment_type: row.get(4).map_err(|e| e.to_string())?,
        num_questions: row.get(5).map_err(|e| e.to_string())?,
        time_limit_seconds: row.get::<_, Option<i32>>(6).unwrap_or(None),
        created_at: row.get(7).map_err(|e| e.to_string())?,
        updated_at: row.get(8).map_err(|e| e.to_string())?,
    })
}

fn assessment_question_response_from_row(
    row: &rusqlite::Row<'_>,
) -> Result<AssessmentQuestionResponse, String> {
    Ok(AssessmentQuestionResponse {
        id: row.get(0).map_err(|e| e.to_string())?,
        assessment_id: row.get(1).map_err(|e| e.to_string())?,
        ordinal: row.get(2).map_err(|e| e.to_string())?,
        question_text: row.get(3).map_err(|e| e.to_string())?,
        question_type: row.get(4).map_err(|e| e.to_string())?,
        options: row.get(5).map_err(|e| e.to_string())?,
        correct_answer: row.get(6).map_err(|e| e.to_string())?,
        explanation: row.get(7).map_err(|e| e.to_string())?,
        created_at: row.get(8).map_err(|e| e.to_string())?,
        updated_at: row.get(9).map_err(|e| e.to_string())?,
    })
}

fn validate_title(title: &str) -> Result<(), String> {
    let trimmed = title.trim();
    if trimmed.is_empty() {
        return Err("assessment title must not be empty".to_string());
    }
    Ok(())
}

fn validate_question_text(text: &str) -> Result<(), String> {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return Err("question text must not be empty".to_string());
    }
    Ok(())
}

// ── Handlers ───────────────────────────────────────────────────────────

/// GET /api/assessments — list assessments (optional ?notebook_id=)
pub async fn list_assessments(
    State(state): State<AppState>,
    Query(query): Query<ListAssessmentsQuery>,
) -> AppResult<Json<Vec<AssessmentResponse>>> {
    let db_path = state.db_path.0.clone();
    let result =
        tokio::task::spawn_blocking(
            move || -> Result<Vec<AssessmentResponse>, String> {
                let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
                match query.notebook_id {
                    Some(ref nb) => query_map(
                        &conn,
                        "SELECT id, notebook_id, title, description, assessment_type,
                                 num_questions, time_limit_seconds, created_at, updated_at
                         FROM assessments WHERE notebook_id = ?1 ORDER BY created_at DESC",
                        vec![box_param(nb.clone())],
                        assessment_response_from_row,
                    ),
                    None => query_map(
                        &conn,
                        "SELECT id, notebook_id, title, description, assessment_type,
                                 num_questions, time_limit_seconds, created_at, updated_at
                         FROM assessments ORDER BY created_at DESC",
                        Vec::new(),
                        assessment_response_from_row,
                    ),
                }
            },
        )
        .await
        .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// GET /api/assessments/{id} — get a single assessment
pub async fn get_assessment(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<AssessmentResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Option<AssessmentResponse>, String> {
            let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
            query_row(
                &conn,
                "SELECT id, notebook_id, title, description, assessment_type,
                         num_questions, time_limit_seconds, created_at, updated_at
                 FROM assessments WHERE id = ?1",
                vec![box_param(id.clone())],
                assessment_response_from_row,
            )
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        Some(a) => Ok(Json(a)),
        None => Err(AppError::NotFound("Assessment not found".to_string())),
    }
}

/// POST /api/assessments — create an assessment
pub async fn create_assessment(
    State(state): State<AppState>,
    Json(request): Json<CreateAssessmentRequest>,
) -> AppResult<Json<AssessmentResponse>> {
    validate_title(&request.title).map_err(|e| AppError::BadRequest(e))?;
    let db_path = state.db_path.0.clone();
    let id = new_id();
    let now = now_iso();

    let result = tokio::task::spawn_blocking(move || -> Result<AssessmentResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        execute(
            &conn,
            "INSERT INTO assessments (id, notebook_id, title, description, assessment_type,
                     num_questions, time_limit_seconds, created_at, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            vec![
                box_param(id.clone()),
                box_param(request.notebook_id.clone()),
                box_param(request.title.clone()),
                box_param(request.description.clone().unwrap_or_default()),
                box_param(request.assessment_type.clone().unwrap_or_else(|| "multiple_choice".to_string())),
                box_param(request.num_questions.unwrap_or(10)),
                box_param(request.time_limit_seconds.clone()),
                box_param(now.clone()),
                box_param(now.clone()),
            ],
        )?;
        Ok(AssessmentResponse {
            id,
            notebook_id: request.notebook_id,
            title: request.title,
            description: request.description.unwrap_or_default(),
            assessment_type: request.assessment_type.clone().unwrap_or_else(|| "multiple_choice".to_string()),
            num_questions: request.num_questions.unwrap_or(10),
            time_limit_seconds: request.time_limit_seconds,
            created_at: now.clone(),
            updated_at: now,
        })
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// PUT /api/assessments/{id} — update an assessment
pub async fn update_assessment(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<UpdateAssessmentRequest>,
) -> AppResult<Json<AssessmentResponse>> {
    if let Some(ref title) = request.title {
        validate_title(title).map_err(|e| AppError::BadRequest(e))?;
    }
    let db_path = state.db_path.0.clone();
    let now = now_iso();

    let result = tokio::task::spawn_blocking(move || -> Result<AssessmentResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

        let existing: Option<(String, Option<String>, String, String, String, i32, Option<i32>)> =
            query_row(
                &conn,
                "SELECT id, notebook_id, title, description, assessment_type,
                         num_questions, time_limit_seconds
                 FROM assessments WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok((
                        row.get(0).map_err(|e| e.to_string())?,
                        row.get(1).map_err(|e| e.to_string())?,
                        row.get(2).map_err(|e| e.to_string())?,
                        row.get(3).map_err(|e| e.to_string())?,
                        row.get(4).map_err(|e| e.to_string())?,
                        row.get(5).map_err(|e| e.to_string())?,
                        row.get::<_, Option<i32>>(6).unwrap_or(None),
                    ))
                },
            )?;
        let (
            _old_id,
            old_notebook_id,
            old_title,
            old_description,
            old_assessment_type,
            old_num_questions,
            old_time_limit,
        ) = existing.ok_or_else(|| "Assessment not found".to_string())?;

        let new_title = request.title.unwrap_or(old_title);
        let new_description = request.description.unwrap_or(old_description);
        let new_assessment_type = request.assessment_type.unwrap_or(old_assessment_type);
        let new_num_questions = request.num_questions.unwrap_or(old_num_questions);
        let new_time_limit = request.time_limit_seconds.unwrap_or(old_time_limit);

        execute(
            &conn,
            "UPDATE assessments
             SET title = ?1, description = ?2, assessment_type = ?3,
                 num_questions = ?4, time_limit_seconds = ?5, updated_at = ?6
             WHERE id = ?7",
            vec![
                box_param(new_title.clone()),
                box_param(new_description.clone()),
                box_param(new_assessment_type.clone()),
                box_param(new_num_questions),
                box_param(new_time_limit.clone()),
                box_param(now.clone()),
                box_param(id.clone()),
            ],
        )?;

        Ok(AssessmentResponse {
            id,
            notebook_id: old_notebook_id,
            title: new_title,
            description: new_description,
            assessment_type: new_assessment_type,
            num_questions: new_num_questions,
            time_limit_seconds: new_time_limit,
            created_at: now.clone(),
            updated_at: now,
        })
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// DELETE /api/assessments/{id} — delete an assessment (cascades to questions)
pub async fn delete_assessment(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let rows = execute(
            &conn,
            "DELETE FROM assessments WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(rows > 0)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        true => Ok(Json(true)),
        false => Err(AppError::NotFound("Assessment not found".to_string())),
    }
}

/// GET /api/assessments/{id}/questions — list questions for an assessment
pub async fn list_questions(
    State(state): State<AppState>,
    Path(assessment_id): Path<String>,
) -> AppResult<Json<Vec<AssessmentQuestionResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<Vec<AssessmentQuestionResponse>, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        query_map(
            &conn,
            "SELECT id, assessment_id, ordinal, question_text, question_type,
                     options, correct_answer, explanation, created_at, updated_at
             FROM assessment_questions WHERE assessment_id = ?1 ORDER BY ordinal ASC",
            vec![box_param(assessment_id.clone())],
            assessment_question_response_from_row,
        )
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// POST /api/assessments/{id}/questions — add a question to an assessment
pub async fn create_question(
    State(state): State<AppState>,
    Path(assessment_id): Path<String>,
    Json(request): Json<CreateAssessmentQuestionRequest>,
) -> AppResult<Json<AssessmentQuestionResponse>> {
    validate_question_text(&request.question_text).map_err(|e| AppError::BadRequest(e))?;
    let db_path = state.db_path.0.clone();
    let id = new_id();
    let now = now_iso();
    let ordinal = request.ordinal.unwrap_or(0);
    let question_type = request.question_type.clone().unwrap_or_default();
    let options = request
        .options
        .map(|v| serde_json::to_string(&v).unwrap_or_else(|_| "[]".to_string()))
        .unwrap_or_else(|| "[]".to_string());
    let explanation = request.explanation.unwrap_or_default();

    let result = tokio::task::spawn_blocking(
        move || -> Result<AssessmentQuestionResponse, String> {
            let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
            execute(
                &conn,
                "INSERT INTO assessment_questions (id, assessment_id, ordinal, question_text,
                         question_type, options, correct_answer, explanation, created_at, updated_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
                vec![
                    box_param(id.clone()),
                    box_param(assessment_id.clone()),
                    box_param(ordinal),
                    box_param(request.question_text.clone()),
                    box_param(question_type.clone()),
                    box_param(options.clone()),
                    box_param(request.correct_answer.clone()),
                    box_param(explanation.clone()),
                    box_param(now.clone()),
                    box_param(now.clone()),
                ],
            )?;
            Ok(AssessmentQuestionResponse {
                id,
                assessment_id,
                ordinal,
                question_text: request.question_text,
                question_type,
                options,
                correct_answer: request.correct_answer,
                explanation,
                created_at: now.clone(),
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// GET /api/assessment-questions/{id} — get a single question
pub async fn get_question(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<AssessmentQuestionResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Option<AssessmentQuestionResponse>, String> {
            let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
            query_row(
                &conn,
                "SELECT id, assessment_id, ordinal, question_text, question_type,
                         options, correct_answer, explanation, created_at, updated_at
                 FROM assessment_questions WHERE id = ?1",
                vec![box_param(id.clone())],
                assessment_question_response_from_row,
            )
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        Some(q) => Ok(Json(q)),
        None => Err(AppError::NotFound("Question not found".to_string())),
    }
}

/// PUT /api/assessment-questions/{id} — update a question
pub async fn update_question(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<UpdateAssessmentQuestionRequest>,
) -> AppResult<Json<AssessmentQuestionResponse>> {
    if let Some(ref text) = request.question_text {
        validate_question_text(text).map_err(|e| AppError::BadRequest(e))?;
    }
    let db_path = state.db_path.0.clone();
    let now = now_iso();

    let result = tokio::task::spawn_blocking(move || -> Result<AssessmentQuestionResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;

        let existing: Option<(String, String, i32, String, String, String, String, String)> =
            query_row(
                &conn,
                "SELECT id, assessment_id, ordinal, question_text, question_type,
                         options, correct_answer, explanation
                 FROM assessment_questions WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok((
                        row.get(0).map_err(|e| e.to_string())?,
                        row.get(1).map_err(|e| e.to_string())?,
                        row.get(2).map_err(|e| e.to_string())?,
                        row.get(3).map_err(|e| e.to_string())?,
                        row.get(4).map_err(|e| e.to_string())?,
                        row.get(5).map_err(|e| e.to_string())?,
                        row.get(6).map_err(|e| e.to_string())?,
                        row.get(7).map_err(|e| e.to_string())?,
                    ))
                },
            )?;
        let (
            _old_id,
            old_assessment_id,
            old_ordinal,
            old_question_text,
            old_question_type,
            old_options,
            old_correct_answer,
            old_explanation,
        ) = existing.ok_or_else(|| "Question not found".to_string())?;

        let new_question_text = request.question_text.unwrap_or(old_question_text);
        let new_question_type = request.question_type.unwrap_or(old_question_type);
        let new_ordinal = request.ordinal.unwrap_or(old_ordinal);
        let new_options = request
            .options
            .map(|v| serde_json::to_string(&v).unwrap_or_else(|_| "[]".to_string()))
            .unwrap_or(old_options);
        let new_correct_answer = request.correct_answer.unwrap_or(old_correct_answer);
        let new_explanation = request.explanation.unwrap_or(old_explanation);

        execute(
            &conn,
            "UPDATE assessment_questions
             SET ordinal = ?1, question_text = ?2, question_type = ?3,
                 options = ?4, correct_answer = ?5, explanation = ?6, updated_at = ?7
             WHERE id = ?8",
            vec![
                box_param(new_ordinal),
                box_param(new_question_text.clone()),
                box_param(new_question_type.clone()),
                box_param(new_options.clone()),
                box_param(new_correct_answer.clone()),
                box_param(new_explanation.clone()),
                box_param(now.clone()),
                box_param(id.clone()),
            ],
        )?;

        Ok(AssessmentQuestionResponse {
            id,
            assessment_id: old_assessment_id,
            ordinal: new_ordinal,
            question_text: new_question_text,
            question_type: new_question_type,
            options: new_options,
            correct_answer: new_correct_answer,
            explanation: new_explanation,
            created_at: now.clone(),
            updated_at: now,
        })
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// DELETE /api/assessment-questions/{id} — delete a question
pub async fn delete_question(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<bool>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<bool, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let rows = execute(
            &conn,
            "DELETE FROM assessment_questions WHERE id = ?1",
            vec![box_param(id.clone())],
        )?;
        Ok(rows > 0)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        true => Ok(Json(true)),
        false => Err(AppError::NotFound("Question not found".to_string())),
    }
}

// ── Question generation (5b-1) ─────────────────────────────────────────

#[derive(Deserialize)]
pub struct GenerateQuestionsRequest {
    pub model_override: Option<String>,
}

#[derive(Deserialize)]
struct ParsedQuestion {
    question_text: String,
    question_type: String,
    options: Vec<String>,
    correct_answer: String,
    explanation: Option<String>,
}

#[derive(Deserialize)]
struct GeneratedQuestion {
    question_text: String,
    question_type: String,
    options: Vec<String>,
    correct_answer: String,
    explanation: Option<String>,
}

fn build_questions_prompt(
    assessment_title: &str,
    assessment_desc: &str,
    assessment_type: &str,
    num_questions: i32,
    source_text: &str,
) -> String {
    format!(
        "You are a test writer creating a {assessment_type} assessment.\n\n\
         Topic: {title}\n\
         Description: {desc}\n\n\
         Source material:\n---\n{source}\n---\n\n\
         Generate {num} {atype} questions based ONLY on the source material.\n\n\
         For each question, return an object with:\n\
         - question_text: the question\n\
         - question_type: \"multiple_choice\" or \"true_false\"\n\
         - options: array of 4 strings (for multiple_choice), or [\"true\", \"false\"] (for true_false)\n\
         - correct_answer: the correct option text (must exactly match one of the options)\n\
         - explanation: 1-2 sentences explaining why\n\n\
         Return ONLY a JSON array, no prose, no code fences:\n\
         [{{\"question_text\": \"...\", \"question_type\": \"multiple_choice\", \"options\": [...], \"correct_answer\": \"...\", \"explanation\": \"...\"}}]\n",
        assessment_type = assessment_type,
        title = assessment_title,
        desc = assessment_desc,
        source = source_text,
        num = num_questions,
        atype = assessment_type,
    )
}

/// Duplicate of storytelling::strip_code_fences (YAGNI — don't refactor).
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

fn parse_questions(raw: &str) -> Result<Vec<ParsedQuestion>, String> {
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

    let questions: Vec<ParsedQuestion> =
        serde_json::from_str(json_str).map_err(|e| format!("invalid JSON array: {}", e))?;

    if questions.is_empty() {
        return Err("provider returned empty question array".to_string());
    }

    for q in &questions {
        if q.question_text.trim().is_empty() {
            return Err("question with empty question_text".to_string());
        }
        if q.options.is_empty() {
            return Err(format!(
                "question \"{}\" has no options",
                q.question_text
            ));
        }
        if !q.options.contains(&q.correct_answer) {
            return Err(format!(
                "question \"{}\": correct_answer \"{}\" not in options",
                q.question_text, q.correct_answer
            ));
        }
    }

    Ok(questions)
}

/// Cap concatenated source text at ~12k chars so the prompt stays bounded.
fn cap_source_text(sources: &[crate::db::Source], max_chars: usize) -> String {
    let mut parts: Vec<String> = Vec::new();
    let mut used = 0usize;
    for s in sources {
        let text = s.full_text.as_deref().unwrap_or("");
        if text.is_empty() {
            continue;
        }
        let remaining = max_chars.saturating_sub(used);
        if remaining == 0 {
            break;
        }
        let chunk = if text.len() > remaining {
            &text[..remaining]
        } else {
            text
        };
        parts.push(chunk.to_string());
        used += chunk.len();
    }
    parts.join("\n\n---\n\n")
}

/// POST /api/assessments/{id}/generate-questions — generate questions via LLM provider chain
pub async fn generate_questions(
    State(state): State<AppState>,
    Path(assessment_id): Path<String>,
    Json(request): Json<GenerateQuestionsRequest>,
) -> AppResult<Json<Vec<AssessmentQuestionResponse>>> {
    if request
        .model_override
        .as_deref()
        .map(|m| m.trim().is_empty())
        .unwrap_or(false)
    {
        return Err(AppError::BadRequest("model_override must not be empty".to_string()));
    }

    let db_path = state.db_path.0.clone();
    let providers = Arc::clone(&state.providers);
    let aid = assessment_id.clone();

    // ── Phase 1: verify assessment, no existing questions, load notebook sources ──
    let (assessment, sources, num_questions) = {
        let result = tokio::task::spawn_blocking(move || -> Result<(crate::db::Assessment, Vec<crate::db::Source>, i32), String> {
            let conn = DbPath(db_path.clone()).open().map_err(|e| e.to_string())?;

            let assessment: Option<crate::db::Assessment> = query_row(
                &conn,
                "SELECT id, notebook_id, title, description, assessment_type,
                         num_questions, time_limit_seconds, created_at, updated_at
                 FROM assessments WHERE id = ?1",
                vec![box_param(aid.clone())],
                |row| {
                    Ok(crate::db::Assessment {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        notebook_id: row.get(1).map_err(|e| e.to_string())?,
                        title: row.get(2).map_err(|e| e.to_string())?,
                        description: row.get(3).map_err(|e| e.to_string())?,
                        assessment_type: row.get(4).map_err(|e| e.to_string())?,
                        num_questions: row.get(5).map_err(|e| e.to_string())?,
                        time_limit_seconds: row.get::<_, Option<i32>>(6).unwrap_or(None),
                        created_at: row.get(7).map_err(|e| e.to_string())?,
                        updated_at: row.get(8).map_err(|e| e.to_string())?,
                    })
                },
            )?;
            let assessment = assessment.ok_or_else(|| "NOT_FOUND: Assessment not found".to_string())?;

            let notebook_id = assessment.notebook_id.clone().ok_or_else(|| {
                "BAD_REQUEST: link this assessment to a notebook first (set notebook_id)".to_string()
            })?;

            // Check no existing questions
            let existing_count: Option<i32> = query_row(
                &conn,
                "SELECT COUNT(*) FROM assessment_questions WHERE assessment_id = ?1",
                vec![box_param(assessment.id.clone())],
                |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
            )?;
            if existing_count.unwrap_or(0) > 0 {
                return Err("BAD_REQUEST: assessment already has questions — delete them first".to_string());
            }

            // Load sources from notebook
            let sources: Vec<crate::db::Source> = query_map(
                &conn,
                "SELECT id, notebook_id, title, full_text, raw_text, artifacts,
                         extraction_method, raw_char_count, created_at, updated_at
                 FROM sources WHERE notebook_id = ?1 ORDER BY created_at ASC",
                vec![box_param(notebook_id)],
                |row| {
                    Ok(crate::db::Source {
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
            )?;
            if sources.is_empty() {
                return Err("BAD_REQUEST: this notebook has no sources — add material first".to_string());
            }

            let num = assessment.num_questions.max(1);
            Ok((assessment, sources, num))
        })
        .await
        .map_err(|e| AppError::Internal(e.to_string()))?;
        match result {
            Ok((a, s, n)) => (a, s, n),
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
    match assessment.assessment_type.as_str() {
        "multiple_choice" | "true_false" | "mixed" => {}
        _ => return Err(AppError::BadRequest(format!("unknown assessment_type: {}", assessment.assessment_type))),
    }

    // ── Phase 2: build source text + prompt ──
    let source_text = cap_source_text(&sources, 12_000);
    let prompt = build_questions_prompt(
        &assessment.title,
        &assessment.description,
        &assessment.assessment_type,
        num_questions,
        &source_text,
    );

    // ── Phase 3: provider chain (storytelling pattern) ──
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
    let mut parsed_questions: Option<Vec<ParsedQuestion>> = None;

    for provider_id in &provider_chain {
        if let Some(provider) = providers.get(provider_id) {
            if !provider.is_available().await {
                continue;
            }
            let result = provider.send_message(&prompt, request.model_override.as_deref()).await;
            if result.ok {
                if let Some(raw) = result.response {
                    match parse_questions(&raw) {
                        Ok(parsed) => {
                            parsed_questions = Some(parsed);
                            break;
                        }
                        Err(e) => {
                            last_error = format!("question parse error: {e}");
                            continue;
                        }
                    }
                }
            }
            last_error = result.error.unwrap_or_else(|| "provider failed".to_string());
        }
    }

    let questions = parsed_questions.ok_or_else(|| {
        AppError::ProviderUnavailable(format!("All providers unavailable for question generation: {last_error}"))
    })?;

    // Cap at num_questions (trim extras)
    let questions: Vec<ParsedQuestion> = questions.into_iter().take(num_questions as usize).collect();

    // ── Phase 4: insert questions ──
    let db_path = state.db_path.0.clone();
    let aid_for_db = assessment.id.clone();
    let now = now_iso();

    let created = tokio::task::spawn_blocking(move || -> Result<Vec<AssessmentQuestionResponse>, AppError> {
        let conn = DbPath(db_path).open().map_err(|e| AppError::Internal(e.to_string()))?;
        let mut created = Vec::with_capacity(questions.len());

        for (i, q) in questions.into_iter().enumerate() {
            let id = new_id();
            let options_json = serde_json::to_string(&q.options).unwrap_or_else(|_| "[]".to_string());
            let explanation = q.explanation.unwrap_or_default();

            execute(
                &conn,
                "INSERT INTO assessment_questions (id, assessment_id, ordinal, question_text,
                         question_type, options, correct_answer, explanation, created_at, updated_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
                vec![
                    box_param(id.clone()),
                    box_param(aid_for_db.clone()),
                    box_param(i as i32),
                    box_param(q.question_text.clone()),
                    box_param(q.question_type.clone()),
                    box_param(options_json.clone()),
                    box_param(q.correct_answer.clone()),
                    box_param(explanation.clone()),
                    box_param(now.clone()),
                    box_param(now.clone()),
                ],
            )?;

            created.push(AssessmentQuestionResponse {
                id,
                assessment_id: aid_for_db.clone(),
                ordinal: i as i32,
                question_text: q.question_text,
                question_type: q.question_type,
                options: options_json,
                correct_answer: q.correct_answer,
                explanation,
                created_at: now.clone(),
                updated_at: now.clone(),
            });
        }
        Ok(created)
    })
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(created))
}

// ── Assessment attempts (5b-2) ─────────────────────────────────────────

#[derive(Serialize)]
pub struct AttemptQuestionResponse {
    pub id: String,
    pub ordinal: i32,
    pub question_text: String,
    pub question_type: String,
    pub options: String,
}

#[derive(Serialize, Deserialize)]
pub struct AttemptResultResponse {
    pub question_id: String,
    pub question_text: String,
    pub user_answer: String,
    pub correct_answer: String,
    pub is_correct: bool,
    pub explanation: String,
}

#[derive(Serialize)]
pub struct AssessmentAttemptResponse {
    pub id: String,
    pub assessment_id: String,
    pub started_at: String,
    pub submitted_at: Option<String>,
    pub score: Option<f64>,
    pub total_questions: i32,
    pub questions: Option<Vec<AttemptQuestionResponse>>,
    pub results: Option<Vec<AttemptResultResponse>>,
}

#[derive(Serialize)]
pub struct AttemptSummaryResponse {
    pub id: String,
    pub started_at: String,
    pub submitted_at: Option<String>,
    pub score: Option<f64>,
    pub total_questions: i32,
}

#[derive(Deserialize)]
pub struct SubmitAttemptRequest {
    pub answers: Vec<AnswerSubmission>,
}

#[derive(Deserialize)]
pub struct AnswerSubmission {
    pub question_id: String,
    pub user_answer: String,
}

#[derive(Serialize)]
pub struct SubmitAttemptResponse {
    pub score: f64,
    pub total_questions: i32,
    pub correct_count: i32,
    pub results: Vec<AttemptResultResponse>,
}

/// POST /api/assessments/{assessment_id}/attempts — start a new attempt
pub async fn start_attempt(
    State(state): State<AppState>,
    Path(assessment_id): Path<String>,
) -> AppResult<Json<AssessmentAttemptResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<AssessmentAttemptResponse, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            let exists: Option<i32> = query_row(
                &conn,
                "SELECT 1 FROM assessments WHERE id = ?1",
                vec![box_param(assessment_id.clone())],
                |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;
            if exists.is_none() {
                return Err(AppError::NotFound("Assessment not found".to_string()));
            }

            let questions: Vec<AttemptQuestionResponse> = query_map(
                &conn,
                "SELECT id, ordinal, question_text, question_type, options
                 FROM assessment_questions WHERE assessment_id = ?1 ORDER BY ordinal ASC",
                vec![box_param(assessment_id.clone())],
                |row| {
                    Ok(AttemptQuestionResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        ordinal: row.get(1).map_err(|e| e.to_string())?,
                        question_text: row.get(2).map_err(|e| e.to_string())?,
                        question_type: row.get(3).map_err(|e| e.to_string())?,
                        options: row.get(4).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            if questions.is_empty() {
                return Err(AppError::BadRequest(
                    "Assessment has no questions — generate or add questions first".to_string(),
                ));
            }

            let attempt_id = new_id();
            let now = now_iso();
            let total = questions.len() as i32;

            execute(
                &conn,
                "INSERT INTO assessment_attempts (id, assessment_id, started_at, total_questions, answers_json)
                 VALUES (?1, ?2, ?3, ?4, ?5)",
                vec![
                    box_param(attempt_id.clone()),
                    box_param(assessment_id.clone()),
                    box_param(now.clone()),
                    box_param(total),
                    box_param("[]".to_string()),
                ],
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            Ok(AssessmentAttemptResponse {
                id: attempt_id,
                assessment_id,
                started_at: now,
                submitted_at: None,
                score: None,
                total_questions: total,
                questions: Some(questions),
                results: None,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// POST /api/assessment-attempts/{id}/submit — grade and finalize
pub async fn submit_attempt(
    State(state): State<AppState>,
    Path(attempt_id): Path<String>,
    Json(request): Json<SubmitAttemptRequest>,
) -> AppResult<Json<SubmitAttemptResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<SubmitAttemptResponse, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            let attempt_row: Option<(String, Option<String>, i32)> = query_row(
                &conn,
                "SELECT assessment_id, submitted_at, total_questions
                 FROM assessment_attempts WHERE id = ?1",
                vec![box_param(attempt_id.clone())],
                |row| {
                    Ok((
                        row.get(0).map_err(|e| e.to_string())?,
                        row.get::<_, Option<String>>(1).unwrap_or(None),
                        row.get(2).map_err(|e| e.to_string())?,
                    ))
                },
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            let (assessment_id, submitted_at, total_questions) = attempt_row
                .ok_or_else(|| AppError::NotFound("Attempt not found".to_string()))?;

            if submitted_at.is_some() {
                return Err(AppError::BadRequest("Attempt already submitted".to_string()));
            }

            let questions: Vec<(String, String, String, String)> = query_map(
                &conn,
                "SELECT id, question_text, correct_answer, explanation
                 FROM assessment_questions WHERE assessment_id = ?1
                 ORDER BY ordinal ASC LIMIT ?2",
                vec![box_param(assessment_id.clone()), box_param(total_questions)],
                |row| {
                    Ok((
                        row.get(0).map_err(|e| e.to_string())?,
                        row.get(1).map_err(|e| e.to_string())?,
                        row.get(2).map_err(|e| e.to_string())?,
                        row.get(3).map_err(|e| e.to_string())?,
                    ))
                },
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            let mut submitted: HashMap<String, String> = HashMap::new();
            for a in &request.answers {
                submitted.insert(a.question_id.clone(), a.user_answer.clone());
            }

            let mut results: Vec<AttemptResultResponse> = Vec::with_capacity(questions.len());
            let mut correct_count: i32 = 0;

            for (qid, qtext, correct, explanation) in questions {
                let user_answer = submitted.get(&qid).cloned().unwrap_or_default();
                let is_correct = !user_answer.trim().is_empty()
                    && user_answer.trim().eq_ignore_ascii_case(correct.trim());
                if is_correct {
                    correct_count += 1;
                }
                results.push(AttemptResultResponse {
                    question_id: qid,
                    question_text: qtext,
                    user_answer,
                    correct_answer: correct,
                    is_correct,
                    explanation,
                });
            }

            let score = if total_questions > 0 {
                correct_count as f64 / total_questions as f64
            } else {
                0.0
            };

            let now = now_iso();
            let answers_json =
                serde_json::to_string(&results).unwrap_or_else(|_| "[]".to_string());

            execute(
                &conn,
                "UPDATE assessment_attempts
                 SET submitted_at = ?1, score = ?2, answers_json = ?3
                 WHERE id = ?4",
                vec![
                    box_param(now.clone()),
                    box_param(score),
                    box_param(answers_json),
                    box_param(attempt_id.clone()),
                ],
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            Ok(SubmitAttemptResponse {
                score,
                total_questions,
                correct_count,
                results,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// GET /api/assessment-attempts/{id} — get attempt (questions while in progress, results once submitted)
pub async fn get_attempt(
    State(state): State<AppState>,
    Path(attempt_id): Path<String>,
) -> AppResult<Json<AssessmentAttemptResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<AssessmentAttemptResponse, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;

            let attempt_row: Option<(
                String,
                String,
                String,
                Option<String>,
                Option<f64>,
                i32,
                String,
            )> = query_row(
                &conn,
                "SELECT id, assessment_id, started_at, submitted_at, score, total_questions, answers_json
                 FROM assessment_attempts WHERE id = ?1",
                vec![box_param(attempt_id.clone())],
                |row| {
                    Ok((
                        row.get(0).map_err(|e| e.to_string())?,
                        row.get(1).map_err(|e| e.to_string())?,
                        row.get(2).map_err(|e| e.to_string())?,
                        row.get::<_, Option<String>>(3).unwrap_or(None),
                        row.get::<_, Option<f64>>(4).unwrap_or(None),
                        row.get(5).map_err(|e| e.to_string())?,
                        row.get(6).map_err(|e| e.to_string())?,
                    ))
                },
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;

            let (id, assessment_id, started_at, submitted_at, score, total_questions, answers_json) =
                attempt_row.ok_or_else(|| AppError::NotFound("Attempt not found".to_string()))?;

            if submitted_at.is_some() {
                let results: Vec<AttemptResultResponse> =
                    serde_json::from_str(&answers_json).unwrap_or_default();
                Ok(AssessmentAttemptResponse {
                    id,
                    assessment_id,
                    started_at,
                    submitted_at,
                    score,
                    total_questions,
                    questions: None,
                    results: Some(results),
                })
            } else {
                let questions: Vec<AttemptQuestionResponse> = query_map(
                    &conn,
                    "SELECT id, ordinal, question_text, question_type, options
                     FROM assessment_questions WHERE assessment_id = ?1
                     ORDER BY ordinal ASC LIMIT ?2",
                    vec![box_param(assessment_id.clone()), box_param(total_questions)],
                    |row| {
                        Ok(AttemptQuestionResponse {
                            id: row.get(0).map_err(|e| e.to_string())?,
                            ordinal: row.get(1).map_err(|e| e.to_string())?,
                            question_text: row.get(2).map_err(|e| e.to_string())?,
                            question_type: row.get(3).map_err(|e| e.to_string())?,
                            options: row.get(4).map_err(|e| e.to_string())?,
                        })
                    },
                )
                .map_err(|e| AppError::Internal(e.to_string()))?;
                Ok(AssessmentAttemptResponse {
                    id,
                    assessment_id,
                    started_at,
                    submitted_at,
                    score,
                    total_questions,
                    questions: Some(questions),
                    results: None,
                })
            }
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}

/// GET /api/assessments/{assessment_id}/attempts — list attempts for an assessment
pub async fn list_attempts(
    State(state): State<AppState>,
    Path(assessment_id): Path<String>,
) -> AppResult<Json<Vec<AttemptSummaryResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Vec<AttemptSummaryResponse>, AppError> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| AppError::Internal(e.to_string()))?;
            let attempts: Vec<AttemptSummaryResponse> = query_map(
                &conn,
                "SELECT id, started_at, submitted_at, score, total_questions
                 FROM assessment_attempts WHERE assessment_id = ?1
                 ORDER BY started_at DESC",
                vec![box_param(assessment_id.clone())],
                |row| {
                    Ok(AttemptSummaryResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        started_at: row.get(1).map_err(|e| e.to_string())?,
                        submitted_at: row.get::<_, Option<String>>(2).unwrap_or(None),
                        score: row.get::<_, Option<f64>>(3).unwrap_or(None),
                        total_questions: row.get(4).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| AppError::Internal(e.to_string()))?;
            Ok(attempts)
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    Ok(Json(result))
}
