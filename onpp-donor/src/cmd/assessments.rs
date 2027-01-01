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
                box_param(request.assessment_type.clone().unwrap_or_default()),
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
            assessment_type: request.assessment_type.unwrap_or_default(),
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
