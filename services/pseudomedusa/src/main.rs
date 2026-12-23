//! PseudoMedusa entry point — Axum HTTP service on 127.0.0.1:8090 (default).

use axum::{
    routing::{get, post},
    Router,
};
use crate::middleware::auth_middleware;
use crate::state::AppState;
use crate::handlers::{health, ingest_url, embed};
use std::net::SocketAddr;

mod embed;
mod handlers;
mod middleware;
mod state;

#[tokio::main]
async fn main() {
    // --- Env config ------------------------------------------------------
    let api_key = std::env::var("PSEUDOMEDUSA_API_KEY")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .map(|s| s.trim().to_string());

    let bind_addr: SocketAddr = std::env::var("PSEUDOMEDUSA_BIND_ADDR")
        .ok()
        .and_then(|s| s.parse::<SocketAddr>().ok())
        .unwrap_or_else(|| "127.0.0.1:8090".parse().expect("default bind addr"));

    let state = AppState::new(api_key);

    // --- Background embedder init (lazy, non-blocking) -------------------
    // Probe Ollama /api/embed in the background so GET /v1/health reports
    // embeddings: true as soon as Ollama is reachable, without delaying boot.
    let embedder = state.embedder.clone();
    tokio::spawn(async move {
        let _ = embedder.is_ready().await;
        eprintln!(
            "[pseudomedusa] embeddings engine init complete (ready={})",
            embedder.is_ready().await
        );
    });

    // --- Router ----------------------------------------------------------
    let app = Router::new()
        .route("/v1/health", get(health))
        .route("/v1/ingest", post(ingest_url))
        .route("/v1/embed", post(embed))
        .layer(axum::middleware::from_fn_with_state(state.clone(), auth_middleware))
        .with_state(state);

    let listener = tokio::net::TcpListener::bind(bind_addr)
        .await
        .expect("failed to bind PseudoMedusa listen address");

    eprintln!(
        "[pseudomedusa] listening on http://{} (PSEUDOMEDUSA_BIND_ADDR env={:?})",
        bind_addr,
        std::env::var("PSEUDOMEDUSA_BIND_ADDR").ok()
    );
    eprintln!(
        "[pseudomedusa] capabilities: ingest_url=true embeddings=lazy(init background) ocr=false stt=false tts=false ingest_documents=false"
    );

    axum::serve(listener, app.into_make_service())
        .await
        .expect("PseudoMedusa server error");
}
