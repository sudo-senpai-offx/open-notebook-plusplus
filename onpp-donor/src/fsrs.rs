//! FSRS-6 spaced repetition scheduler.
//!
//! Uses the `fsrs` crate v7 with FSRS-6 default parameters for parity with
//! the source fullstack's Python `fsrs 6.3.2` library and Anki.
//!
//! Rating mapping (FSRS convention):
//!   1 = Again (forgot)   2 = Hard   3 = Good   4 = Easy

use fsrs::{FSRS, FSRS6_DEFAULT_PARAMETERS, MemoryState, NextStates};
use std::sync::OnceLock;

static FSRS_INSTANCE: OnceLock<FSRS> = OnceLock::new();

fn fsrs() -> &'static FSRS {
    FSRS_INSTANCE.get_or_init(|| {
        FSRS::new(&FSRS6_DEFAULT_PARAMETERS).expect("FSRS-6 default parameters should be valid")
    })
}

/// Result of scheduling a review.
#[derive(Debug, Clone)]
pub struct ReviewResult {
    /// New stability value
    pub stability: f64,
    /// New difficulty value
    pub difficulty: f64,
    /// Interval in days until next review
    pub interval_days: u32,
    /// New card state: "new", "learning", "review", "relearning"
    pub state: String,
    /// Number of lapses (incremented on `Again`)
    pub lapses: i32,
    /// ISO timestamp when the card is due
    pub next_review_date: String,
}

/// Schedule a review for a card.
///
/// # Arguments
/// * `previous_state` — `None` for a brand-new card, `Some((stability, difficulty, state, elapsed_days))` for a card being reviewed again.
/// * `rating` — 1=Again, 2=Hard, 3=Good, 4=Easy
/// * `desired_retention` — target retention (default 0.9)
///
/// Returns the new FSRS state after applying the rating.
pub fn schedule_review(
    previous_state: Option<(f64, f64, String, f64)>,
    rating: u32,
    desired_retention: Option<f32>,
) -> ReviewResult {
    let fsrs = fsrs();
    let desired_retention = desired_retention.unwrap_or(0.9);

    let (prev_memory, nth, elapsed_days) = match previous_state {
        Some((stability, difficulty, state, elapsed_days)) => {
            let memory = MemoryState {
                stability: stability as f32,
                difficulty: difficulty as f32,
                stability_fast: stability as f32,
            };
            let nth = match state.as_str() {
                "new" => 0,
                "learning" | "relearning" => 1,
                "review" => 2,
                _ => 1,
            };
            (Some(memory), nth, elapsed_days.max(0.0))
        }
        None => (
            Some(MemoryState {
                stability: 0.0,
                difficulty: 0.0,
                stability_fast: 0.0,
            }),
            0,
            0.0,
        ),
    };

    let next_states = fsrs
        .next_states_with_elapsed_days(prev_memory, desired_retention, elapsed_days as f32)
        .expect("FSRS next_states should succeed");

    let item_state = match rating {
        1 => &next_states.again,
        2 => &next_states.hard,
        3 => &next_states.good,
        4 => &next_states.easy,
        _ => &next_states.good,
    };

    let interval_days = item_state.interval.round().max(1.0) as u32;
    let next_review_date = chrono::Utc::now()
        .checked_add_signed(chrono::Duration::days(interval_days as i64))
        .map(|dt| dt.to_rfc3339())
        .unwrap_or_else(|| chrono::Utc::now().to_rfc3339());

    let state = match rating {
        1 => "relearning".to_string(),
        _ if nth == 0 => "learning".to_string(),
        _ => "review".to_string(),
    };

    let lapses = if rating == 1 { 1 } else { 0 };

    ReviewResult {
        stability: item_state.memory.stability as f64,
        difficulty: item_state.memory.difficulty as f64,
        interval_days,
        state,
        lapses,
        next_review_date,
    }
}

/// Compute the next review states for all four ratings, useful for previewing
/// what would happen with each rating choice.
pub fn preview_states(
    previous_state: Option<(f64, f64, String, f64)>,
    desired_retention: Option<f32>,
) -> Vec<(u32, ReviewResult)> {
    let fsrs = fsrs();
    let desired_retention = desired_retention.unwrap_or(0.9);

    let (prev_memory, _, elapsed_days) = match previous_state {
        Some((stability, difficulty, state, elapsed_days)) => {
            let memory = MemoryState {
                stability: stability as f32,
                difficulty: difficulty as f32,
                stability_fast: stability as f32,
            };
            let _nth = match state.as_str() {
                "new" => 0,
                "learning" | "relearning" => 1,
                "review" => 2,
                _ => 1,
            };
            (Some(memory), 0, elapsed_days.max(0.0))
        }
        None => (
            Some(MemoryState {
                stability: 0.0,
                difficulty: 0.0,
                stability_fast: 0.0,
            }),
            0,
            0.0,
        ),
    };

    let next_states = fsrs
        .next_states_with_elapsed_days(prev_memory, desired_retention, elapsed_days as f32)
        .expect("FSRS next_states should succeed");

    vec![
        (
            1,
            ReviewResult {
                stability: next_states.again.memory.stability as f64,
                difficulty: next_states.again.memory.difficulty as f64,
                interval_days: next_states.again.interval.round().max(1.0) as u32,
                state: "relearning".to_string(),
                lapses: 1,
                next_review_date: due_date(next_states.again.interval),
            },
        ),
        (
            2,
            ReviewResult {
                stability: next_states.hard.memory.stability as f64,
                difficulty: next_states.hard.memory.difficulty as f64,
                interval_days: next_states.hard.interval.round().max(1.0) as u32,
                state: "review".to_string(),
                lapses: 0,
                next_review_date: due_date(next_states.hard.interval),
            },
        ),
        (
            3,
            ReviewResult {
                stability: next_states.good.memory.stability as f64,
                difficulty: next_states.good.memory.difficulty as f64,
                interval_days: next_states.good.interval.round().max(1.0) as u32,
                state: "review".to_string(),
                lapses: 0,
                next_review_date: due_date(next_states.good.interval),
            },
        ),
        (
            4,
            ReviewResult {
                stability: next_states.easy.memory.stability as f64,
                difficulty: next_states.easy.memory.difficulty as f64,
                interval_days: next_states.easy.interval.round().max(1.0) as u32,
                state: "review".to_string(),
                lapses: 0,
                next_review_date: due_date(next_states.easy.interval),
            },
        ),
    ]
}

fn due_date(interval_days: f32) -> String {
    let days = interval_days.round().max(1.0) as i64;
    chrono::Utc::now()
        .checked_add_signed(chrono::Duration::days(days))
        .map(|dt| dt.to_rfc3339())
        .unwrap_or_else(|| chrono::Utc::now().to_rfc3339())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fsrs_new_card_good_rating_gets_interval() {
        let result = schedule_review(None, 3, Some(0.9));
        assert!(result.interval_days >= 1);
        assert_eq!(result.state, "learning");
        assert_eq!(result.lapses, 0);
        assert!(!result.next_review_date.is_empty());
    }

    #[test]
    fn fsrs_again_increments_lapses() {
        let result = schedule_review(None, 1, Some(0.9));
        assert_eq!(result.lapses, 1);
        assert_eq!(result.state, "relearning");
        // Again should have a short interval (relearning step)
        assert!(result.interval_days <= 3);
    }

    #[test]
    fn fsrs_easy_gets_longer_interval_than_good() {
        let good = schedule_review(None, 3, Some(0.9));
        let easy = schedule_review(None, 4, Some(0.9));
        assert!(easy.interval_days >= good.interval_days);
    }

    #[test]
    fn fsrs_reviewing_existing_card_uses_elapsed_days() {
        // First review: Good
        let first = schedule_review(None, 3, Some(0.9));
        assert!(first.interval_days >= 1);

        // Second review after the interval: Good again
        let second = schedule_review(
            Some((first.stability, first.difficulty, first.state.clone(), first.interval_days as f64)),
            3,
            Some(0.9),
        );
        // Interval should grow on successful review
        assert!(second.interval_days >= first.interval_days);
    }

    #[test]
    fn fsrs_again_resets_to_short_interval() {
        // Build up a card with Good reviews
        let mut state = schedule_review(None, 3, Some(0.9));
        state = schedule_review(
            Some((state.stability, state.difficulty, state.state.clone(), state.interval_days as f64)),
            3,
            Some(0.9),
        );
        assert!(state.interval_days >= 1);

        // Now fail with Again — should set lapses=1 and state="relearning"
        let again = schedule_review(
            Some((state.stability, state.difficulty, state.state.clone(), state.interval_days as f64)),
            1,
            Some(0.9),
        );
        assert_eq!(again.lapses, 1);
        assert_eq!(again.state, "relearning");
        // Again should have a short interval (relearning step)
        assert!(again.interval_days <= 3);
    }

    #[test]
    fn fsrs_preview_returns_all_four_ratings() {
        let previews = preview_states(None, Some(0.9));
        assert_eq!(previews.len(), 4);
        let ratings: Vec<u32> = previews.iter().map(|(r, _)| *r).collect();
        assert_eq!(ratings, vec![1, 2, 3, 4]);
        // Easy should have the longest interval
        let easy = previews.iter().find(|(r, _)| *r == 4).unwrap().1.clone();
        let again = previews.iter().find(|(r, _)| *r == 1).unwrap().1.clone();
        assert!(easy.interval_days >= again.interval_days);
    }

    #[test]
    fn fsrs_hard_transition_is_between_again_and_good() {
        // Build an established card in review state
        let mut state = schedule_review(None, 3, Some(0.9));
        state = schedule_review(
            Some((state.stability, state.difficulty, state.state.clone(), state.interval_days as f64)),
            3,
            Some(0.9),
        );
        assert!(state.state == "review");

        // Hard vs Again: Hard should have a longer interval and fewer lapses
        let hard = schedule_review(
            Some((state.stability, state.difficulty, state.state.clone(), state.interval_days as f64)),
            2,
            Some(0.9),
        );
        let again = schedule_review(
            Some((state.stability, state.difficulty, state.state.clone(), state.interval_days as f64)),
            1,
            Some(0.9),
        );
        assert_eq!(hard.lapses, 0);
        assert_eq!(again.lapses, 1);
        assert!(hard.interval_days >= again.interval_days);

        // Hard vs Good: Hard should have a shorter interval than Good
        let good = schedule_review(
            Some((state.stability, state.difficulty, state.state.clone(), state.interval_days as f64)),
            3,
            Some(0.9),
        );
        assert!(hard.interval_days <= good.interval_days);
    }

    #[test]
    fn fsrs_easy_multiplies_in_review_state() {
        // Build an established card in review state with two Good reviews
        let mut state = schedule_review(None, 3, Some(0.9));
        state = schedule_review(
            Some((state.stability, state.difficulty, state.state.clone(), state.interval_days as f64)),
            3,
            Some(0.9),
        );
        assert!(state.state == "review");

        // Good vs Easy on a review card: Easy should extend much further
        let good = schedule_review(
            Some((state.stability, state.difficulty, state.state.clone(), state.interval_days as f64)),
            3,
            Some(0.9),
        );
        let easy = schedule_review(
            Some((state.stability, state.difficulty, state.state.clone(), state.interval_days as f64)),
            4,
            Some(0.9),
        );
        assert!(easy.interval_days > good.interval_days);
    }
}
