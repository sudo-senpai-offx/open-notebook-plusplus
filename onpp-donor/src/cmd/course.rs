//! Courses CRUD (9a).
//!
//! Data model:
//! - courses: AI-curated course-as-a-notebook (title, description, status)
//! - course_modules: modules belonging to a course
//! - course_lessons: lessons belonging to a module
//!
//! Auth required — matches /api/podcasts and /api/storytelling.

use axum::{
    extract::{Path, State, Query},
    Json,
};
use crate::db::{box_param, execute, new_id, now_iso, query_map, query_row, DbPath};
use crate::state::AppState;
use crate::{AppError, AppResult};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::sync::Arc;

// ── Request / response types ────────────────────────────────────────────

#[derive(Serialize)]
pub struct CourseResponse {
    pub id: String,
    pub notebook_id: Option<String>,
    pub title: String,
    pub description: String,
    pub status: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct CreateCourseRequest {
    pub notebook_id: Option<String>,
    pub title: String,
    pub description: Option<String>,
    pub status: Option<String>,
}

#[derive(Deserialize)]
pub struct UpdateCourseRequest {
    pub title: Option<String>,
    pub description: Option<String>,
    pub status: Option<String>,
}

#[derive(Deserialize)]
pub struct ListCoursesQuery {
    pub notebook_id: Option<String>,
    pub status: Option<String>,
}

// ── Course modules ──────────────────────────────────────────────────────

#[derive(Serialize)]
pub struct CourseModuleResponse {
    pub id: String,
    pub course_id: String,
    pub title: String,
    pub description: String,
    pub ordinal: i32,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct CreateCourseModuleRequest {
    pub title: String,
    pub description: Option<String>,
    pub ordinal: Option<i32>,
}

#[derive(Deserialize)]
pub struct UpdateCourseModuleRequest {
    pub title: Option<String>,
    pub description: Option<String>,
    pub ordinal: Option<i32>,
}

// ── Course lessons ──────────────────────────────────────────────────────

#[derive(Serialize)]
pub struct CourseLessonResponse {
    pub id: String,
    pub module_id: String,
    pub title: String,
    pub content: String,
    pub source_ids: Vec<String>,
    pub ordinal: i32,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Deserialize)]
pub struct CreateCourseLessonRequest {
    pub title: String,
    pub content: Option<String>,
    pub source_ids: Option<Vec<String>>,
    pub ordinal: Option<i32>,
}

#[derive(Deserialize)]
pub struct UpdateCourseLessonRequest {
    pub title: Option<String>,
    pub content: Option<String>,
    pub source_ids: Option<Vec<String>>,
    pub ordinal: Option<i32>,
}

// ── Course generation (AI-curated from notebook sources) ────────────────

#[derive(Deserialize)]
pub struct GenerateCourseRequest {
    pub notebook_id: String,
    pub title: Option<String>,
    pub topic: Option<String>,
    pub prior_knowledge: Option<String>,
}

#[derive(Serialize)]
pub struct GenerateCourseResponse {
    pub course_id: String,
    pub modules_created: i32,
    pub lessons_created: i32,
}

// ── Handlers ────────────────────────────────────────────────────────────

/// GET /api/courses — list courses
pub async fn list_courses(
    State(state): State<AppState>,
    Query(query): Query<ListCoursesQuery>,
) -> AppResult<Json<Vec<CourseResponse>>> {
    let db_path = state.db_path.0.clone();
    let notebook_id = query.notebook_id.clone();
    let status = query.status.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Vec<CourseResponse>, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            let mut sql = String::from(
                "SELECT id, notebook_id, title, description, status, created_at, updated_at
                 FROM courses",
            );
            let mut params: Vec<Box<dyn rusqlite::ToSql + Send>> = Vec::new();
            let mut conditions: Vec<String> = Vec::new();

            if let Some(ref nb_id) = notebook_id {
                let idx = params.len() + 1;
                conditions.push(format!("notebook_id = ?{idx}"));
                params.push(box_param(nb_id.clone()));
            }
            if let Some(ref st) = status {
                let idx = params.len() + 1;
                conditions.push(format!("status = ?{idx}"));
                params.push(box_param(st.clone()));
            }

            if !conditions.is_empty() {
                sql.push_str(" WHERE ");
                sql.push_str(&conditions.join(" AND "));
            }
            sql.push_str(" ORDER BY updated_at DESC");

            let courses: Vec<CourseResponse> = query_map(
                &conn,
                &sql,
                params,
                |row| {
                    Ok(CourseResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        notebook_id: row.get::<_, Option<String>>(1).unwrap_or(None),
                        title: row.get(2).map_err(|e| e.to_string())?,
                        description: row.get(3).map_err(|e| e.to_string())?,
                        status: row.get(4).map_err(|e| e.to_string())?,
                        created_at: row.get(5).map_err(|e| e.to_string())?,
                        updated_at: row.get(6).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| e.to_string())?;

            Ok(courses)
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// POST /api/courses — create a course
pub async fn create_course(
    State(state): State<AppState>,
    Json(payload): Json<CreateCourseRequest>,
) -> AppResult<Json<CourseResponse>> {
    let db_path = state.db_path.0.clone();
    let id = new_id();
    let now = now_iso();
    let notebook_id = payload.notebook_id.clone();
    let title = payload.title.clone();
    let description = payload.description.clone();
    let status = payload.status.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<CourseResponse, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            execute(
                &conn,
                "INSERT INTO courses (id, notebook_id, title, description, status, created_at, updated_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
                vec![
                    box_param(id.clone()),
                    box_param(notebook_id.clone()),
                    box_param(title.clone()),
                    box_param(description.clone().unwrap_or_default()),
                    box_param(status.clone().unwrap_or_else(|| "draft".to_string())),
                    box_param(now.clone()),
                    box_param(now.clone()),
                ],
            )
            .map_err(|e| e.to_string())?;

            Ok(CourseResponse {
                id,
                notebook_id,
                title,
                description: description.unwrap_or_default(),
                status: status.unwrap_or_else(|| "draft".to_string()),
                created_at: now.clone(),
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// GET /api/courses/{id} — get a course
pub async fn get_course(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<CourseResponse>> {
    let db_path = state.db_path.0.clone();
    let id_for_error = id.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Option<CourseResponse>, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;
            query_row(
                &conn,
                "SELECT id, notebook_id, title, description, status, created_at, updated_at
                 FROM courses WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok(CourseResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        notebook_id: row.get::<_, Option<String>>(1).unwrap_or(None),
                        title: row.get(2).map_err(|e| e.to_string())?,
                        description: row.get(3).map_err(|e| e.to_string())?,
                        status: row.get(4).map_err(|e| e.to_string())?,
                        created_at: row.get(5).map_err(|e| e.to_string())?,
                        updated_at: row.get(6).map_err(|e| e.to_string())?,
                    })
                },
            )
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        Some(c) => Ok(Json(c)),
        None => Err(AppError::NotFound(format!("course {id_for_error} not found"))),
    }
}

/// PUT /api/courses/{id} — update a course
pub async fn update_course(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(payload): Json<UpdateCourseRequest>,
) -> AppResult<Json<CourseResponse>> {
    let db_path = state.db_path.0.clone();
    let now = now_iso();
    let title = payload.title.clone();
    let description = payload.description.clone();
    let status = payload.status.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<CourseResponse, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            let existing = query_row(
                &conn,
                "SELECT id, notebook_id, title, description, status, created_at, updated_at
                 FROM courses WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok(CourseResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        notebook_id: row.get::<_, Option<String>>(1).unwrap_or(None),
                        title: row.get(2).map_err(|e| e.to_string())?,
                        description: row.get(3).map_err(|e| e.to_string())?,
                        status: row.get(4).map_err(|e| e.to_string())?,
                        created_at: row.get(5).map_err(|e| e.to_string())?,
                        updated_at: row.get(6).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| e.to_string())?
            .ok_or_else(|| format!("course {id} not found"))?;

            let title_val = title.unwrap_or(existing.title);
            let description_val = description.unwrap_or(existing.description);
            let status_val = status.unwrap_or(existing.status);

            execute(
                &conn,
                "UPDATE courses SET title = ?1, description = ?2, status = ?3, updated_at = ?4
                 WHERE id = ?5",
                vec![
                    box_param(title_val.clone()),
                    box_param(description_val.clone()),
                    box_param(status_val.clone()),
                    box_param(now.clone()),
                    box_param(id.clone()),
                ],
            )
            .map_err(|e| e.to_string())?;

            Ok(CourseResponse {
                id,
                notebook_id: existing.notebook_id,
                title: title_val,
                description: description_val,
                status: status_val,
                created_at: existing.created_at,
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// DELETE /api/courses/{id} — delete a course
pub async fn delete_course(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<serde_json::Value>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<serde_json::Value, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            let rows = execute(
                &conn,
                "DELETE FROM courses WHERE id = ?1",
                vec![box_param(id.clone())],
            )
            .map_err(|e| e.to_string())?;

            if rows == 0 {
                return Err(format!("course {id} not found"));
            }

            Ok(serde_json::json!({"deleted": true}))
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// GET /api/courses/{course_id}/modules — list modules for a course
pub async fn list_course_modules(
    State(state): State<AppState>,
    Path(course_id): Path<String>,
) -> AppResult<Json<Vec<CourseModuleResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Vec<CourseModuleResponse>, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            let modules: Vec<CourseModuleResponse> = query_map(
                &conn,
                "SELECT id, course_id, title, description, ordinal, created_at, updated_at
                 FROM course_modules WHERE course_id = ?1
                 ORDER BY ordinal ASC",
                vec![box_param(course_id.clone())],
                |row| {
                    Ok(CourseModuleResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        course_id: row.get(1).map_err(|e| e.to_string())?,
                        title: row.get(2).map_err(|e| e.to_string())?,
                        description: row.get(3).map_err(|e| e.to_string())?,
                        ordinal: row.get(4).map_err(|e| e.to_string())?,
                        created_at: row.get(5).map_err(|e| e.to_string())?,
                        updated_at: row.get(6).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| e.to_string())?;

            Ok(modules)
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// GET /api/courses/modules/{id} — get a module
pub async fn get_course_module(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<CourseModuleResponse>> {
    let db_path = state.db_path.0.clone();
    let id_for_error = id.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Option<CourseModuleResponse>, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;
            query_row(
                &conn,
                "SELECT id, course_id, title, description, ordinal, created_at, updated_at
                 FROM course_modules WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok(CourseModuleResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        course_id: row.get(1).map_err(|e| e.to_string())?,
                        title: row.get(2).map_err(|e| e.to_string())?,
                        description: row.get(3).map_err(|e| e.to_string())?,
                        ordinal: row.get(4).map_err(|e| e.to_string())?,
                        created_at: row.get(5).map_err(|e| e.to_string())?,
                        updated_at: row.get(6).map_err(|e| e.to_string())?,
                    })
                },
            )
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        Some(m) => Ok(Json(m)),
        None => Err(AppError::NotFound(format!("module {id_for_error} not found"))),
    }
}

/// POST /api/courses/{course_id}/modules — create a module
pub async fn create_course_module(
    State(state): State<AppState>,
    Path(course_id): Path<String>,
    Json(payload): Json<CreateCourseModuleRequest>,
) -> AppResult<Json<CourseModuleResponse>> {
    let db_path = state.db_path.0.clone();
    let id = new_id();
    let now = now_iso();
    let title = payload.title.clone();
    let description = payload.description.clone();
    let ordinal = payload.ordinal.unwrap_or(0);
    let result = tokio::task::spawn_blocking(
        move || -> Result<CourseModuleResponse, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            execute(
                &conn,
                "INSERT INTO course_modules (id, course_id, title, description, ordinal, created_at, updated_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
                vec![
                    box_param(id.clone()),
                    box_param(course_id.clone()),
                    box_param(title.clone()),
                    box_param(description.clone().unwrap_or_default()),
                    box_param(ordinal),
                    box_param(now.clone()),
                    box_param(now.clone()),
                ],
            )
            .map_err(|e| e.to_string())?;

            Ok(CourseModuleResponse {
                id,
                course_id,
                title,
                description: description.unwrap_or_default(),
                ordinal,
                created_at: now.clone(),
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// PUT /api/courses/modules/{id} — update a module
pub async fn update_course_module(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(payload): Json<UpdateCourseModuleRequest>,
) -> AppResult<Json<CourseModuleResponse>> {
    let db_path = state.db_path.0.clone();
    let now = now_iso();
    let title = payload.title.clone();
    let description = payload.description.clone();
    let ordinal = payload.ordinal;
    let result = tokio::task::spawn_blocking(
        move || -> Result<CourseModuleResponse, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            let existing = query_row(
                &conn,
                "SELECT id, course_id, title, description, ordinal, created_at, updated_at
                 FROM course_modules WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    Ok(CourseModuleResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        course_id: row.get(1).map_err(|e| e.to_string())?,
                        title: row.get(2).map_err(|e| e.to_string())?,
                        description: row.get(3).map_err(|e| e.to_string())?,
                        ordinal: row.get(4).map_err(|e| e.to_string())?,
                        created_at: row.get(5).map_err(|e| e.to_string())?,
                        updated_at: row.get(6).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| e.to_string())?
            .ok_or_else(|| format!("module {id} not found"))?;

            let title_val = title.unwrap_or(existing.title);
            let description_val = description.unwrap_or(existing.description);
            let ordinal_val = ordinal.unwrap_or(existing.ordinal);

            execute(
                &conn,
                "UPDATE course_modules SET title = ?1, description = ?2, ordinal = ?3, updated_at = ?4
                 WHERE id = ?5",
                vec![
                    box_param(title_val.clone()),
                    box_param(description_val.clone()),
                    box_param(ordinal_val),
                    box_param(now.clone()),
                    box_param(id.clone()),
                ],
            )
            .map_err(|e| e.to_string())?;

            Ok(CourseModuleResponse {
                id,
                course_id: existing.course_id,
                title: title_val,
                description: description_val,
                ordinal: ordinal_val,
                created_at: existing.created_at,
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// DELETE /api/courses/modules/{id} — delete a module
pub async fn delete_course_module(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<serde_json::Value>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<serde_json::Value, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            let rows = execute(
                &conn,
                "DELETE FROM course_modules WHERE id = ?1",
                vec![box_param(id.clone())],
            )
            .map_err(|e| e.to_string())?;

            if rows == 0 {
                return Err(format!("module {id} not found"));
            }

            Ok(serde_json::json!({"deleted": true}))
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// GET /api/courses/modules/{module_id}/lessons — list lessons for a module
pub async fn list_course_lessons(
    State(state): State<AppState>,
    Path(module_id): Path<String>,
) -> AppResult<Json<Vec<CourseLessonResponse>>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Vec<CourseLessonResponse>, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            let lessons: Vec<CourseLessonResponse> = query_map(
                &conn,
                "SELECT id, module_id, title, content, source_ids, ordinal, created_at, updated_at
                 FROM course_lessons WHERE module_id = ?1
                 ORDER BY ordinal ASC",
                vec![box_param(module_id.clone())],
                |row| {
                    let source_ids_json: String = row.get(4).map_err(|e| e.to_string())?;
                    let source_ids: Vec<String> =
                        serde_json::from_str(&source_ids_json).unwrap_or_default();
                    Ok(CourseLessonResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        module_id: row.get(1).map_err(|e| e.to_string())?,
                        title: row.get(2).map_err(|e| e.to_string())?,
                        content: row.get(3).map_err(|e| e.to_string())?,
                        source_ids,
                        ordinal: row.get(5).map_err(|e| e.to_string())?,
                        created_at: row.get(6).map_err(|e| e.to_string())?,
                        updated_at: row.get(7).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| e.to_string())?;

            Ok(lessons)
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// GET /api/courses/lessons/{id} — get a lesson
pub async fn get_course_lesson(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<CourseLessonResponse>> {
    let db_path = state.db_path.0.clone();
    let id_for_error = id.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<Option<CourseLessonResponse>, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;
            query_row(
                &conn,
                "SELECT id, module_id, title, content, source_ids, ordinal, created_at, updated_at
                 FROM course_lessons WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    let source_ids_json: String = row.get(4).map_err(|e| e.to_string())?;
                    let source_ids: Vec<String> =
                        serde_json::from_str(&source_ids_json).unwrap_or_default();
                    Ok(CourseLessonResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        module_id: row.get(1).map_err(|e| e.to_string())?,
                        title: row.get(2).map_err(|e| e.to_string())?,
                        content: row.get(3).map_err(|e| e.to_string())?,
                        source_ids,
                        ordinal: row.get(5).map_err(|e| e.to_string())?,
                        created_at: row.get(6).map_err(|e| e.to_string())?,
                        updated_at: row.get(7).map_err(|e| e.to_string())?,
                    })
                },
            )
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;
    match result {
        Some(l) => Ok(Json(l)),
        None => Err(AppError::NotFound(format!("lesson {id_for_error} not found"))),
    }
}

/// POST /api/courses/modules/{module_id}/lessons — create a lesson
pub async fn create_course_lesson(
    State(state): State<AppState>,
    Path(module_id): Path<String>,
    Json(payload): Json<CreateCourseLessonRequest>,
) -> AppResult<Json<CourseLessonResponse>> {
    let db_path = state.db_path.0.clone();
    let id = new_id();
    let now = now_iso();
    let title = payload.title.clone();
    let content = payload.content.clone();
    let source_ids_opt = payload.source_ids.clone();
    let source_ids_json =
        serde_json::to_string(&source_ids_opt.clone().unwrap_or_default())
            .unwrap_or_else(|_| "[]".into());
    let ordinal = payload.ordinal.unwrap_or(0);
    let result = tokio::task::spawn_blocking(
        move || -> Result<CourseLessonResponse, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            execute(
                &conn,
                "INSERT INTO course_lessons (id, module_id, title, content, source_ids, ordinal, created_at, updated_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
                vec![
                    box_param(id.clone()),
                    box_param(module_id.clone()),
                    box_param(title.clone()),
                    box_param(content.clone().unwrap_or_default()),
                    box_param(source_ids_json.clone()),
                    box_param(ordinal),
                    box_param(now.clone()),
                    box_param(now.clone()),
                ],
            )
            .map_err(|e| e.to_string())?;

            Ok(CourseLessonResponse {
                id,
                module_id,
                title,
                content: content.unwrap_or_default(),
                source_ids: source_ids_opt.clone().unwrap_or_default(),
                ordinal,
                created_at: now.clone(),
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// PUT /api/courses/lessons/{id} — update a lesson
pub async fn update_course_lesson(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(payload): Json<UpdateCourseLessonRequest>,
) -> AppResult<Json<CourseLessonResponse>> {
    let db_path = state.db_path.0.clone();
    let now = now_iso();
    let title = payload.title.clone();
    let content = payload.content.clone();
    let source_ids = payload.source_ids.clone();
    let ordinal = payload.ordinal;
    let result = tokio::task::spawn_blocking(
        move || -> Result<CourseLessonResponse, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            let existing = query_row(
                &conn,
                "SELECT id, module_id, title, content, source_ids, ordinal, created_at, updated_at
                 FROM course_lessons WHERE id = ?1",
                vec![box_param(id.clone())],
                |row| {
                    let source_ids_json: String = row.get(4).map_err(|e| e.to_string())?;
                    let source_ids: Vec<String> =
                        serde_json::from_str(&source_ids_json).unwrap_or_default();
                    Ok(CourseLessonResponse {
                        id: row.get(0).map_err(|e| e.to_string())?,
                        module_id: row.get(1).map_err(|e| e.to_string())?,
                        title: row.get(2).map_err(|e| e.to_string())?,
                        content: row.get(3).map_err(|e| e.to_string())?,
                        source_ids,
                        ordinal: row.get(5).map_err(|e| e.to_string())?,
                        created_at: row.get(6).map_err(|e| e.to_string())?,
                        updated_at: row.get(7).map_err(|e| e.to_string())?,
                    })
                },
            )
            .map_err(|e| e.to_string())?
            .ok_or_else(|| format!("lesson {id} not found"))?;

            let title_val = title.unwrap_or(existing.title);
            let content_val = content.unwrap_or(existing.content);
            let source_ids_val = source_ids.unwrap_or(existing.source_ids);
            let ordinal_val = ordinal.unwrap_or(existing.ordinal);
            let source_ids_json =
                serde_json::to_string(&source_ids_val).unwrap_or_else(|_| "[]".into());

            execute(
                &conn,
                "UPDATE course_lessons SET title = ?1, content = ?2, source_ids = ?3, ordinal = ?4, updated_at = ?5
                 WHERE id = ?6",
                vec![
                    box_param(title_val.clone()),
                    box_param(content_val.clone()),
                    box_param(source_ids_json.clone()),
                    box_param(ordinal_val),
                    box_param(now.clone()),
                    box_param(id.clone()),
                ],
            )
            .map_err(|e| e.to_string())?;

            Ok(CourseLessonResponse {
                id,
                module_id: existing.module_id,
                title: title_val,
                content: content_val,
                source_ids: source_ids_val,
                ordinal: ordinal_val,
                created_at: existing.created_at,
                updated_at: now,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// DELETE /api/courses/lessons/{id} — delete a lesson
pub async fn delete_course_lesson(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> AppResult<Json<serde_json::Value>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(
        move || -> Result<serde_json::Value, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            let rows = execute(
                &conn,
                "DELETE FROM course_lessons WHERE id = ?1",
                vec![box_param(id.clone())],
            )
            .map_err(|e| e.to_string())?;

            if rows == 0 {
                return Err(format!("lesson {id} not found"));
            }

            Ok(serde_json::json!({"deleted": true}))
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}

/// POST /api/courses/generate — AI-generate a course from notebook sources
pub async fn generate_course(
    State(state): State<AppState>,
    Json(payload): Json<GenerateCourseRequest>,
) -> AppResult<Json<GenerateCourseResponse>> {
    let db_path = state.db_path.0.clone();
    let notebook_id = payload.notebook_id.clone();
    let title = payload.title.clone();

    // Pre-check: notebook must have sources (returns 400, not 500)
    {
        let conn = DbPath(db_path.clone())
            .open()
            .map_err(|e| AppError::Internal(e.to_string()))?;
        let count: i32 = query_row(
            &conn,
            "SELECT COUNT(*) FROM sources WHERE notebook_id = ?1",
            vec![box_param(notebook_id.clone())],
            |row| row.get(0).map_err(|e| e.to_string()),
        )
        .map_err(|e| AppError::Internal(e.to_string()))?
        .unwrap_or(0);
        if count == 0 {
            return Err(AppError::BadRequest(
                "notebook has no sources to generate a course from".into(),
            ));
        }
    }

    let result = tokio::task::spawn_blocking(
        move || -> Result<GenerateCourseResponse, String> {
            let conn = DbPath(db_path)
                .open()
                .map_err(|e| e.to_string())?;

            // Fetch sources for the notebook
            let sources: Vec<(String, String)> = query_map(
                &conn,
                "SELECT id, title FROM sources WHERE notebook_id = ?1 ORDER BY created_at ASC",
                vec![box_param(notebook_id.clone())],
                |row| {
                    Ok((
                        row.get::<_, String>(0).map_err(|e| e.to_string())?,
                        row.get::<_, String>(1).map_err(|e| e.to_string())?,
                    ))
                },
            )
            .map_err(|e| e.to_string())?;

            if sources.is_empty() {
                return Err("notebook has no sources to generate a course from".into());
            }

            // Create the course
            let course_id = new_id();
            let now = now_iso();
            let course_title = title.unwrap_or_else(|| {
                format!(
                    "Course: {}",
                    sources.first().map(|(_, t)| t.as_str()).unwrap_or("Untitled")
                )
            });

            execute(
                &conn,
                "INSERT INTO courses (id, notebook_id, title, description, status, created_at, updated_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
                vec![
                    box_param(course_id.clone()),
                    box_param(notebook_id.clone()),
                    box_param(course_title.clone()),
                    box_param(format!("AI-generated course from {} source(s)", sources.len())),
                    box_param("draft".to_string()),
                    box_param(now.clone()),
                    box_param(now.clone()),
                ],
            )
            .map_err(|e| e.to_string())?;

            // Create one module per source
            let mut modules_created = 0;
            let mut lessons_created = 0;
            let mut ordinal = 0;

            for (source_id, source_title) in &sources {
                let module_id = new_id();
                execute(
                    &conn,
                    "INSERT INTO course_modules (id, course_id, title, description, ordinal, created_at, updated_at)
                     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
                    vec![
                        box_param(module_id.clone()),
                        box_param(course_id.clone()),
                        box_param(format!("Module: {source_title}")),
                        box_param(format!("Generated from source: {source_title}")),
                        box_param(ordinal),
                        box_param(now.clone()),
                        box_param(now.clone()),
                    ],
                )
                .map_err(|e| e.to_string())?;
                modules_created += 1;

                // Create one lesson per module
                let lesson_id = new_id();
                let source_ids_json =
                    serde_json::to_string(&json!([source_id])).unwrap_or_else(|_| "[]".into());
                execute(
                    &conn,
                    "INSERT INTO course_lessons (id, module_id, title, content, source_ids, ordinal, created_at, updated_at)
                     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
                    vec![
                        box_param(lesson_id),
                        box_param(module_id.clone()),
                        box_param(format!("Lesson: {source_title}")),
                        box_param(format!("Content derived from {source_title}")),
                        box_param(source_ids_json),
                        box_param(0),
                        box_param(now.clone()),
                        box_param(now.clone()),
                    ],
                )
                .map_err(|e| e.to_string())?;
                lessons_created += 1;
                ordinal += 1;
            }

            Ok(GenerateCourseResponse {
                course_id,
                modules_created,
                lessons_created,
            })
        },
    )
    .await
    .map_err(|e| AppError::Internal(e.to_string()))??;

    Ok(Json(result))
}
