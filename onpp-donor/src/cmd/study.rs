//! Study dashboard commands — aggregated study statistics.
//! Ported from Tauri cmd/study.rs

use axum::extract::State;
use axum::Json;
use crate::db::{box_param, query_row, DbPath};
use crate::state::AppState;
use crate::AppError;
use serde::Serialize;

/// Study dashboard summary response.
#[derive(Serialize)]
pub struct StudyDashboardResponse {
    /// Cards due for review now (state in new/learning/relearning OR next_review_date <= now)
    pub due: i32,
    /// Cards never reviewed (state = "new")
    pub new: i32,
    /// Cards reviewed today (state != "new" AND updated_at is today)
    pub reviewed_today: i32,
    /// Cards that have been reviewed at least once (state != "new")
    pub streak_days: i32,
}

pub async fn study_dashboard(
    State(state): State<AppState>,
) -> crate::AppResult<Json<StudyDashboardResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<StudyDashboardResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let now = chrono::Utc::now().to_rfc3339();

        // Due cards: state in (new, learning, relearning) OR next_review_date <= now
        let due: i32 = query_row(
            &conn,
            "SELECT COUNT(*) FROM flashcards
             WHERE state IN ('new', 'learning', 'relearning')
                OR (next_review_date IS NOT NULL AND next_review_date <= ?1)",
            vec![box_param(now.clone())],
            |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
        )?
        .unwrap_or(0);

        // New cards: state = "new"
        let new: i32 = query_row(
            &conn,
            "SELECT COUNT(*) FROM flashcards WHERE state = 'new'",
            vec![],
            |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
        )?
        .unwrap_or(0);

        // Reviewed today: state != "new" AND updated_at is today
        let reviewed_today: i32 = query_row(
            &conn,
            "SELECT COUNT(*) FROM flashcards
             WHERE state != 'new' AND substr(updated_at, 1, 10) = substr(?1, 1, 10)",
            vec![box_param(now.clone())],
            |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
        )?
        .unwrap_or(0);

        // Streak days: cards that have been reviewed at least once (state != "new")
        let streak_days: i32 = query_row(
            &conn,
            "SELECT COUNT(*) FROM flashcards WHERE state != 'new'",
            vec![],
            |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
        )?
        .unwrap_or(0);

        Ok(StudyDashboardResponse {
            due,
            new,
            reviewed_today,
            streak_days,
        })
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?  // unwraps JoinError -> Result<StudyDashboardResponse, String>
    .map_err(|e| AppError::Internal(e.to_string()))?;  // unwraps String -> StudyDashboardResponse
    Ok(Json(result))
}
