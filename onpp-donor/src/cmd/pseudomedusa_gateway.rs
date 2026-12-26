//! PseudoMedusa gateway command handlers.
//!
//! Exposes the gateway surface as Axum routes, all auth-gated via the
//! existing `bearer_auth_middleware`:
//!   GET    /api/pseudomedusa/health
//!   GET    /api/pseudomedusa/manifests
//!   POST   /api/pseudomedusa/run/{capability}
//!   POST   /api/pseudomedusa/pipeline
//!
//! Every handler proxies to the gateway and degrades gracefully when the
//! gateway is unreachable — never crashes.

use axum::{
    extract::{Path, State},
    Json,
};
use crate::state::AppState;
use crate::AppError;
use crate::pseudomedusa_gateway::PipelineStep;
use serde_json::json;

/// GET /api/pseudomedusa/health — proxy to gateway /health.
pub async fn gateway_health(
    State(state): State<AppState>,
) -> crate::AppResult<Json<serde_json::Value>> {
    let caps = state.pseudomedusa_gateway.capabilities().await;
    Ok(Json(json!({
        "status": caps.as_ref().map(|_| "ok").unwrap_or("unavailable"),
        "service": "pseudomedusa-gateway",
        "configured": state.pseudomedusa_gateway.is_configured(),
        "capabilities": caps,
    })))
}

/// GET /api/pseudomedusa/manifests — proxy to gateway /manifests.
pub async fn gateway_manifests(
    State(state): State<AppState>,
) -> crate::AppResult<Json<serde_json::Value>> {
    let manifests = state.pseudomedusa_gateway.manifests().await;
    Ok(Json(json!({
        "configured": state.pseudomedusa_gateway.is_configured(),
        "providers": manifests.unwrap_or_default(),
    })))
}

/// POST /api/pseudomedusa/run/{capability} — proxy to gateway /run/{capability},
/// forwarding the JSON request body.
pub async fn gateway_run(
    State(state): State<AppState>,
    Path(capability): Path<String>,
    Json(body): Json<serde_json::Value>,
) -> crate::AppResult<Json<serde_json::Value>> {
    match state
        .pseudomedusa_gateway
        .run_capability(&capability, &body)
        .await
    {
        Some(value) => Ok(Json(value)),
        None => Err(AppError::ProviderUnavailable(format!(
            "PseudoMedusa gateway unreachable for capability '{capability}'"
        ))),
    }
}

/// POST /api/pseudomedusa/pipeline — proxy to gateway /pipeline,
/// forwarding the JSON request body.
pub async fn gateway_pipeline(
    State(state): State<AppState>,
    Json(steps): Json<Vec<PipelineStep>>,
) -> crate::AppResult<Json<serde_json::Value>> {
    match state.pseudomedusa_gateway.run_pipeline(&steps).await {
        Some(value) => Ok(Json(value)),
        None => Err(AppError::ProviderUnavailable(
            "PseudoMedusa gateway unreachable for pipeline".to_string(),
        )),
    }
}
