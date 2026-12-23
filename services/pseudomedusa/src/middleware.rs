//! Request middleware: service-token auth (constant-time) and
//! X-Request-Id correlation echoed on every response.

use axum::extract::{Request, State};
use axum::http::{HeaderName, HeaderValue, StatusCode};
use axum::middleware::Next;
use axum::response::Response;
use crate::state::AppState;

static SERVICE_TOKEN_HEADER: HeaderName = HeaderName::from_static("x-service-token");
static REQUEST_ID_HEADER: HeaderName = HeaderName::from_static("x-request-id");

/// Constant-time equality for the shared service token.
fn constant_time_eq(a: &str, b: &str) -> bool {
    let a_bytes = a.as_bytes();
    let b_bytes = b.as_bytes();
    let len = a_bytes.len().min(b_bytes.len());
    let mut result: u8 = 0;
    for i in 0..len {
        result |= a_bytes[i] ^ b_bytes[i];
    }
    // Fold in length difference so length-based timing doesn't leak.
    result |= (a_bytes.len() ^ b_bytes.len()) as u8;
    result == 0
}

/// Auth + correlation middleware applied to every route.
pub async fn auth_middleware(
    State(state): State<AppState>,
    request: Request,
    next: Next,
) -> Result<Response, StatusCode> {
    // --- Service token validation ---------------------------------------
    if let Some(ref expected_key) = state.api_key {
        let token = request
            .headers()
            .get(&SERVICE_TOKEN_HEADER)
            .and_then(|v| v.to_str().ok())
            .unwrap_or("");
        if !constant_time_eq(token, expected_key) {
            return Err(StatusCode::UNAUTHORIZED);
        }
    }

    // --- Request id (correlation, echoed on response) --------------------
    let request_id = request
        .headers()
        .get(&REQUEST_ID_HEADER)
        .and_then(|v| v.to_str().ok())
        .map(|s| s.to_string())
        .unwrap_or_else(|| uuid::Uuid::new_v4().to_string());

    let mut response = next.run(request).await;
    if let Ok(val) = HeaderValue::from_str(&request_id) {
        response.headers_mut().insert(&REQUEST_ID_HEADER, val);
    }
    Ok(response)
}
