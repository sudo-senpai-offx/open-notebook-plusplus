//! Tauri-style command module — all HTTP handlers exposed as Axum routes.
//!
//! Each sub-module contains handlers for a domain (chat, providers, sources, etc.).
//! Handlers receive `State<AppState>` and return JSON.
//!
//! Error pattern: all handlers return `Result<T, String>`. Use `.map_err(|e| e.to_string())`
//! instead of `?` on anyhow errors, since `String` doesn't implement `StdError`.

use axum::{
    extract::Request,
    http::{header, Method, StatusCode},
    middleware::Next,
    response::Response,
    routing::{get, post, put, delete},
    Router,
};
use crate::state::AppState;

/// Constant-time byte comparison to avoid timing side-channels.
fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff = 0u8;
    for (&x, &y) in a.iter().zip(b.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

/// Bearer auth middleware applied to all routes.
/// Always allows CORS preflight (OPTIONS) and public status endpoints
/// so the frontend can probe health without a token.
/// If OPEN_NOTEBOOK_PASSWORD is unset, all requests pass through (dev mode).
pub async fn bearer_auth_middleware(req: Request, next: Next) -> Result<Response, StatusCode> {
    let path = req.uri().path();

    // Always allow CORS preflight and public endpoints.
    // Public shell paths (/, /sw.js, /manifest.webmanifest, /icons/*, /_next/*)
    // must load without auth so the PWA service worker can register.
    let is_public = matches!(
        path,
        "/" | "/index.html" | "/manifest.webmanifest" | "/sw.js" | "/favicon.ico"
            | "/api/health" | "/api/config" | "/api/auth/status" | "/api/providers"
            | "/openapi.json"
    ) || path.starts_with("/icons/") || path.starts_with("/_next/");

    if req.method() == Method::OPTIONS || is_public {
        return Ok(next.run(req).await);
    }

    let require_auth = std::env::var("OPEN_NOTEBOOK_REQUIRE_AUTH")
        .map(|v| v == "1" || v.eq_ignore_ascii_case("true"))
        .unwrap_or(false);

    if !require_auth {
        let expected = std::env::var("OPEN_NOTEBOOK_PASSWORD").unwrap_or_default();
        if expected.trim().is_empty() {
            // Dev mode (unauthenticated): let everything through
            return Ok(next.run(req).await);
        }
    }

    let expected = std::env::var("OPEN_NOTEBOOK_PASSWORD").unwrap_or_default();
    if expected.trim().is_empty() {
        // Auth required but no password configured — fail closed
        return Err(StatusCode::UNAUTHORIZED);
    }

    let auth_header = req
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");

    let provided = auth_header.strip_prefix("Bearer ").unwrap_or("");

    if constant_time_eq(provided.as_bytes(), expected.trim().as_bytes()) {
        Ok(next.run(req).await)
    } else {
        Err(StatusCode::UNAUTHORIZED)
    }
}

/// Serve the embedded OpenAPI spec. Public — it's a discovery document
/// (routes + metadata only, no secrets).
async fn serve_openapi() -> impl axum::response::IntoResponse {
    let spec = include_str!("../../openapi.json");
    ([(axum::http::header::CONTENT_TYPE, "application/json")], spec)
}

mod chat;

mod providers;
mod sources;
mod settings;
mod flashcards;
mod study;
mod attachments;
mod system;
mod notebooks;
mod quotas;
mod notes;
mod pseudomedusa_gateway;
mod podcasts;
mod storytelling;
mod style;
mod assessments;
mod timetable;
mod training;
mod course;
mod voice_packs;

/// Build the Axum router with all routes and shared state.
pub fn build_router(state: AppState) -> Router {
    Router::new()
        // ── System ───────────────────────────────────────────────────
        .route("/api/health", get(system::health_check))
        .route("/api/system/probe-internet", get(system::probe_internet))
        .route("/api/config", get(system::get_runtime_config))
        .route("/api/auth/status", get(system::auth_status))
        .route("/api/credentials/status", get(system::credentials_status))
        .route("/api/credentials/env-status", get(system::credentials_env_status))
        .route("/api/recently-viewed", get(system::recently_viewed))
        .route("/openapi.json", get(serve_openapi))
        .route("/api/settings", get(system::settings_get))
        .route("/api/transformations", get(system::transformations_list))
        .route(
            "/api/transformations/{id}",
            get(system::get_transformation)
                .put(system::update_transformation)
                .delete(system::delete_transformation),
        )
        .route("/api/transformations", post(system::create_transformation))
        .route("/api/episode-profiles", get(system::episode_profiles))
        .route(
            "/api/episode-profiles/{id}",
            get(system::get_episode_profile)
                .put(system::update_episode_profile)
                .delete(system::delete_episode_profile),
        )
        .route("/api/episode-profiles", post(system::create_episode_profile))

        // ── Providers ────────────────────────────────────────────────
        .route("/api/providers", get(providers::list_providers))
        .route("/api/providers/status", get(providers::get_provider_status))
        .route(
            "/api/providers/circuit-breakers",
            get(providers::list_circuit_breakers),
        )
        .route(
            "/api/providers/circuit-breakers/{provider_id}/reset",
            post(providers::reset_circuit_breaker),
        )

        // ── Quotas ────────────────────────────────────────────────────
        .route("/api/services/quota", get(quotas::get_quota_status))
        .route(
            "/api/services/quota/{provider}",
            put(quotas::set_quota_limit),
        )

        // ── Notes ─────────────────────────────────────────────────────
        .route("/api/notes", get(notes::list_notes).post(notes::create_note))
        .route(
            "/api/notes/{note_id}",
            get(notes::get_note)
                .put(notes::update_note)
                .delete(notes::delete_note),
        )

        // ── Session Continuity ────────────────────────────────────────
        .route(
            "/api/sessions/{session_id}/series",
            get(chat::get_session_series),
        )
        .route(
            "/api/sessions/{session_id}/counters",
            get(chat::get_session_counters),
        )

        // ── Flashcards CRUD ───────────────────────────────────────────
        .route("/api/flashcards", get(flashcards::list_flashcards).post(flashcards::create_flashcard))
        .route(
            "/api/flashcards/{card_id}",
            get(flashcards::get_flashcard)
                .put(flashcards::update_flashcard)
                .delete(flashcards::delete_flashcard),
        )

        // ── Chat ─────────────────────────────────────────────────────
        .route("/api/chat/sessions", get(chat::get_sessions).post(chat::create_session))
        .route(
            "/api/chat/sessions/{id}",
            get(chat::get_session)
                .put(chat::update_session)
                .delete(chat::delete_session),
        )
        .route("/api/chat/context", post(chat::build_context))
        .route("/api/chat/execute", post(chat::execute_chat))

        // ── Sources ──────────────────────────────────────────────────
        .route("/api/sources", get(sources::list_sources).post(sources::create_source))
        .route("/api/sources/{source_id}", get(sources::get_source))
        .route("/api/sources/inbox/miniflux", get(sources::miniflux_inbox))
        .route(
            "/api/sources/inbox/miniflux/{id}",
            get(sources::get_miniflux_inbox_item)
                .put(sources::update_miniflux_inbox_item)
                .delete(sources::delete_miniflux_inbox_item),
        )
        .route("/api/sources/inbox/miniflux", post(sources::create_miniflux_inbox_item))

        // ── Notebooks ────────────────────────────────────────────────
        .route("/api/notebooks", get(notebooks::list_notebooks).post(notebooks::create_notebook))
        .route(
            "/api/notebooks/{id}",
            get(notebooks::get_notebook)
                .put(notebooks::update_notebook)
                .delete(notebooks::delete_notebook),
        )

        // ── Settings ─────────────────────────────────────────────────
        .route(
            "/api/settings/processing-flags",
            get(settings::get_processing_flags).put(settings::update_processing_flags),
        )

        // ── Flashcards ───────────────────────────────────────────────
        .route("/api/flashcards/generate", post(flashcards::generate_flashcards))
        .route("/api/flashcards/{id}/review", post(flashcards::review_flashcard))
        .route("/api/flashcards/due", get(flashcards::due_flashcards))
        .route("/api/study/dashboard", get(study::study_dashboard))

        // ── Attachments ──────────────────────────────────────────────
        .route("/api/attachments/upload", post(attachments::upload_attachment))

        // ── PseudoMedusa Gateway ─────────────────────────────────────
        .route("/api/pseudomedusa/health", get(pseudomedusa_gateway::gateway_health))
        .route(
            "/api/pseudomedusa/manifests",
            get(pseudomedusa_gateway::gateway_manifests),
        )
        .route(
            "/api/pseudomedusa/run/{capability}",
            post(pseudomedusa_gateway::gateway_run),
        )
        .route(
            "/api/pseudomedusa/pipeline",
            post(pseudomedusa_gateway::gateway_pipeline),
        )

        // ── Podcasts ─────────────────────────────────────────────────
        .route("/api/podcasts", get(podcasts::list_podcasts).post(podcasts::create_podcast))
        .route(
            "/api/podcasts/{id}",
            get(podcasts::get_podcast)
                .put(podcasts::update_podcast)
                .delete(podcasts::delete_podcast),
        )
        .route(
            "/api/podcasts/{podcast_id}/episodes",
            get(podcasts::list_episodes).post(podcasts::create_episode),
        )
        .route(
            "/api/episodes/{id}",
            get(podcasts::get_episode)
                .put(podcasts::update_episode)
                .delete(podcasts::delete_episode),
        )
        .route(
            "/api/episodes/{id}/generate-outline",
            post(podcasts::generate_outline),
        )
        .route(
            "/api/episodes/{id}/generate-transcript",
            post(podcasts::generate_transcript),
        )

        // ── Storytelling ─────────────────────────────────────────────────
        .route("/api/storytelling/sessions", get(storytelling::list_storytelling_sessions).post(storytelling::create_storytelling_session))
        .route(
            "/api/storytelling/sessions/{id}",
            get(storytelling::get_storytelling_session)
                .put(storytelling::update_storytelling_session)
                .delete(storytelling::delete_storytelling_session),
        )
        .route(
            "/api/storytelling/sessions/{id}/tree",
            get(storytelling::get_storytelling_tree),
        )
        .route(
            "/api/storytelling/sessions/{session_id}/beats",
            get(storytelling::list_storytelling_beats).post(storytelling::create_storytelling_beat),
        )
        .route(
            "/api/storytelling/beats/{id}",
            get(storytelling::get_storytelling_beat)
                .put(storytelling::update_storytelling_beat)
                .delete(storytelling::delete_storytelling_beat),
        )
        .route(
            "/api/storytelling/sessions/{id}/generate-root",
            post(storytelling::generate_root),
        )
        .route(
            "/api/storytelling/beats/{id}/generate-children",
            post(storytelling::generate_children),
        )
        .route("/api/style/profiles", get(style::list_profiles).post(style::create_profile))
        .route(
            "/api/style/profiles/{id}",
            get(style::get_profile)
                .put(style::update_profile)
                .delete(style::delete_profile),
        )
        .route("/api/style/scores", get(style::list_scores))
        .route("/api/style/scores/{id}", delete(style::delete_score))
        .route("/api/style/score", post(style::score_content))
        .route("/api/assessments", get(assessments::list_assessments).post(assessments::create_assessment))
        .route(
            "/api/assessments/{id}",
            get(assessments::get_assessment)
                .put(assessments::update_assessment)
                .delete(assessments::delete_assessment),
        )
        .route(
            "/api/assessments/{assessment_id}/questions",
            get(assessments::list_questions).post(assessments::create_question),
        )
        .route(
            "/api/assessment-questions/{id}",
            get(assessments::get_question)
                .put(assessments::update_question)
                .delete(assessments::delete_question),
        )
        .route(
            "/api/assessments/{assessment_id}/generate-questions",
            post(assessments::generate_questions),
        )
        .route(
            "/api/assessments/{assessment_id}/attempts",
            get(assessments::list_attempts).post(assessments::start_attempt),
        )
        .route(
            "/api/assessment-attempts/{id}",
            get(assessments::get_attempt),
        )
        .route(
            "/api/assessment-attempts/{id}/submit",
            post(assessments::submit_attempt),
        )

        // ── Timetable ──────────────────────────────────────────────────
        .route("/api/timetable", get(timetable::list_timetable_blocks).post(timetable::create_timetable_block))
        .route(
            "/api/timetable/{id}",
            get(timetable::get_timetable_block)
                .put(timetable::update_timetable_block)
                .delete(timetable::delete_timetable_block),
        )
        .route(
            "/api/timetable/burnout-check",
            get(timetable::burnout_check),
        )

        // ── Training ───────────────────────────────────────────────────
        .route("/api/training/formats", get(training::formats))
        .route("/api/training/synthetic-data", post(training::synthetic_data))
        .route("/api/training/runs", get(training::list_runs))

        // ── Courses ────────────────────────────────────────────────────
        .route("/api/courses", get(course::list_courses).post(course::create_course))
        .route(
            "/api/courses/{id}",
            get(course::get_course)
                .put(course::update_course)
                .delete(course::delete_course),
        )
        .route(
            "/api/courses/{course_id}/modules",
            get(course::list_course_modules).post(course::create_course_module),
        )
        .route(
            "/api/courses/modules/{id}",
            get(course::get_course_module)
                .put(course::update_course_module)
                .delete(course::delete_course_module),
        )
        .route(
            "/api/courses/modules/{module_id}/lessons",
            get(course::list_course_lessons).post(course::create_course_lesson),
        )
        .route(
            "/api/courses/lessons/{id}",
            get(course::get_course_lesson)
                .put(course::update_course_lesson)
                .delete(course::delete_course_lesson),
        )
        .route("/api/courses/generate", post(course::generate_course))

        // ── Voice packs ────────────────────────────────────────────────
        .route("/api/voice-packs", get(voice_packs::list_voice_packs).post(voice_packs::create_voice_pack))
        .route(
            "/api/voice-packs/{id}",
            get(voice_packs::get_voice_pack)
                .put(voice_packs::update_voice_pack)
                .delete(voice_packs::delete_voice_pack),
        )

        .with_state(state)
}
