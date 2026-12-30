//! ON++ Donor Fullstack — Rust + Axum + rusqlite + SQLite + embedded React
//!
//! Single-binary fullstack for 3GB SDM439 devices.
//! Transliterated from source fullstack (Tauri GUI + FastAPI backend).
//!
//! Layers:
//!   - Axum HTTP server (port 5055) with embedded React frontend
//!   - rusqlite + SQLite (embedded, no server process)
//!   - 15 LLM providers with cloud-first fallback chain
//!   - Circuit breaker, session continuity, flashcards, quota, attachments

use axum::response::{IntoResponse, Response};
use axum::http::StatusCode;
use serde::Serialize;

// ── Error Types ──
// Proper HTTP error differentiation instead of mapping everything to 500.

#[derive(Debug)]
pub enum AppError {
    NotFound(String),
    BadRequest(String),
    Unauthorized(String),
    Forbidden(String),
    TooManyRequests(String),
    ProviderUnavailable(String),
    Internal(String),
}

impl From<String> for AppError {
    fn from(s: String) -> Self {
        AppError::Internal(s)
    }
}

impl From<&str> for AppError {
    fn from(s: &str) -> Self {
        AppError::Internal(s.to_string())
    }
}

#[derive(Serialize)]
struct ErrorResponse {
    error: String,
    code: &'static str,
    status: u16
}

impl AppError {
    fn status_code(&self) -> StatusCode {
        match self {
            AppError::NotFound(_) => StatusCode::NOT_FOUND,
            AppError::BadRequest(_) => StatusCode::BAD_REQUEST,
            AppError::Unauthorized(_) => StatusCode::UNAUTHORIZED,
            AppError::Forbidden(_) => StatusCode::FORBIDDEN,
            AppError::TooManyRequests(_) => StatusCode::TOO_MANY_REQUESTS,
            AppError::ProviderUnavailable(_) => StatusCode::SERVICE_UNAVAILABLE,
            AppError::Internal(_) => StatusCode::INTERNAL_SERVER_ERROR,
        }
    }

    fn error_code(&self) -> &'static str {
        match self {
            AppError::NotFound(_) => "NOT_FOUND",
            AppError::BadRequest(_) => "BAD_REQUEST",
            AppError::Unauthorized(_) => "UNAUTHORIZED",
            AppError::Forbidden(_) => "FORBIDDEN",
            AppError::TooManyRequests(_) => "TOO_MANY_REQUESTS",
            AppError::ProviderUnavailable(_) => "PROVIDER_UNAVAILABLE",
            AppError::Internal(_) => "INTERNAL_SERVER_ERROR",
        }
    }

    fn message(&self) -> String {
        match self {
            AppError::NotFound(s) => s.clone(),
            AppError::BadRequest(s) => s.clone(),
            AppError::Unauthorized(s) => s.clone(),
            AppError::Forbidden(s) => s.clone(),
            AppError::TooManyRequests(s) => s.clone(),
            AppError::ProviderUnavailable(s) => s.clone(),
            AppError::Internal(s) => s.clone(),
        }
    }
}

impl IntoResponse for AppError {
    fn into_response(self) -> Response {
        let body = serde_json::to_string(&ErrorResponse {
            error: self.message(),
            code: self.error_code(),
            status: self.status_code().as_u16()
        }).unwrap_or_else(|_| r#"{"error":"unknown","code":"INTERNAL_SERVER_ERROR","status":500}"#.to_string());

        (self.status_code(), [("content-type", "application/json")], body).into_response()
    }
}

pub type AppResult<T> = Result<T, AppError>;

pub mod cmd;
pub mod crypto;
pub mod db;
pub mod fsrs;
pub mod pseudomedusa;
pub mod pseudomedusa_gateway;
pub mod providers;
pub mod state;

pub use state::AppState;

/// Build the Axum application with all middleware (CORS + bearer auth).
/// Used by both main.rs (production server) and tests/api_smoke.rs (integration tests).
pub fn build_app(state: state::AppState) -> axum::Router {
    use axum::http::{header, HeaderName, HeaderValue, Method};
    use tower_http::cors::CorsLayer;

    let allowed_origins_raw = std::env::var("ALLOWED_ORIGINS")
        .unwrap_or_else(|_| "http://localhost:8502,http://127.0.0.1:8502,http://localhost:3000,http://127.0.0.1:3000".to_string());

    let allowed_origins: Vec<HeaderValue> = allowed_origins_raw
        .split(',')
        .filter_map(|origin| origin.trim().parse::<HeaderValue>().ok())
        .collect();

    let cors = CorsLayer::new()
        .allow_origin(allowed_origins)
        .allow_methods([
            Method::GET,
            Method::POST,
            Method::PUT,
            Method::DELETE,
            Method::OPTIONS,
        ])
        .allow_headers([
            header::AUTHORIZATION,
            header::CONTENT_TYPE,
            header::ACCEPT,
            HeaderName::from_static("x-medusa-token"),
            HeaderName::from_static("x-request-id"),
        ]);

    cmd::build_router(state)
        .layer(axum::middleware::from_fn(cmd::bearer_auth_middleware))
        .layer(cors)
}
