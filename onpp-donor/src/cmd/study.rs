//! Study dashboard commands — aggregated study statistics.
//! Ported from Tauri cmd/study.rs

use axum::extract::State;
use axum::Json;
use crate::db::{box_param, query_map, query_row, DbPath};
use crate::state::AppState;
use crate::AppError;
use chrono::NaiveDate;
use serde::Serialize;

/// Study dashboard summary response.
#[derive(Serialize)]
pub struct StudyDashboardResponse {
    /// Cards due for review now (state in new/learning/relearning OR next_review_date <= now)
    pub due: i32,
    /// Cards never reviewed (state = "new")
    pub new: i32,
    /// Cards reviewed today (count of review events in `reviews` table today)
    pub reviewed_today: i32,
    /// Consecutive calendar days with at least one review, from today backwards
    pub streak_days: i32,
}

pub async fn study_dashboard(
    State(state): State<AppState>,
) -> crate::AppResult<Json<StudyDashboardResponse>> {
    let db_path = state.db_path.0.clone();
    let result = tokio::task::spawn_blocking(move || -> Result<StudyDashboardResponse, String> {
        let conn = DbPath(db_path).open().map_err(|e| e.to_string())?;
        let now = chrono::Utc::now().to_rfc3339();
        let today_str = now[..10].to_string();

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

        // Reviewed today: count of review events in `reviews` table today
        let reviewed_today: i32 = query_row(
            &conn,
            "SELECT COUNT(*) FROM reviews
             WHERE substr(reviewed_at, 1, 10) = ?1",
            vec![box_param(today_str.clone())],
            |row| row.get::<_, i32>(0).map_err(|e| e.to_string()),
        )?
        .unwrap_or(0);

        // Streak days: consecutive calendar days with at least one review,
        // counting backwards from today. Historical reviews before migration
        // are not backfilled, so streak starts at 0 for existing users.
        let streak_days: i32 = {
            let dates: Vec<String> = query_map(
                &conn,
                "SELECT DISTINCT substr(reviewed_at, 1, 10) as d
                 FROM reviews
                 ORDER BY d DESC",
                vec![],
                |row| row.get::<_, String>(0).map_err(|e| e.to_string()),
            )?;

            let mut streak: i32 = 0;
            let mut expected: Option<NaiveDate> = None;
            for d in dates {
                let Ok(review_date) = NaiveDate::parse_from_str(&d, "%Y-%m-%d") else {
                    break;
                };
                match expected {
                    None => {
                        // Most recent review date starts the streak (Duolingo-style:
                        // reviewing yesterday keeps the streak alive even before today's first review).
                        streak = 1;
                        expected = Some(review_date.pred_opt().unwrap_or(review_date));
                    }
                    Some(exp) if review_date == exp => {
                        streak += 1;
                        expected = Some(exp.pred_opt().unwrap_or(exp));
                    }
                    _ => break,
                }
            }
            streak
        };

        Ok(StudyDashboardResponse {
            due,
            new,
            reviewed_today,
            streak_days,
        })
    }).await
    .map_err(|e| AppError::Internal(e.to_string()))?
    .map_err(|e| AppError::Internal(e.to_string()))?;
    Ok(Json(result))
}
