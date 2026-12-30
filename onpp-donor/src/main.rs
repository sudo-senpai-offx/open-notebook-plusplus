//! Donor fullstack entry point.
//!
//! Starts Axum HTTP server, initializes SQLite schema, registers all routes,
//! and runs the health-check loop.
//! Optimized for 3GB SDM439 devices: minimal memory, fast startup.

use anyhow::Result;
use onpp_donor::{build_app, crypto::Crypto, db::{box_param, execute, now_iso, query_row, DbPath}, state::AppState};
use std::net::SocketAddr;
use tower::ServiceBuilder;
use tower_http::trace::TraceLayer;
use tracing::{info, warn};
use tracing_subscriber::{layer::SubscriberExt, util::SubscriberInitExt};

#[tokio::main]
async fn main() -> Result<()> {
    // ── Minimal logging for low-RAM devices ─────────────────────────────
    tracing_subscriber::registry()
        .with(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("onpp_donor=info,tower_http=warn")),
        )
        .with(tracing_subscriber::fmt::layer().with_ansi(false))
        .init();

    info!("Starting ON++ Donor Backend");

    // ── Load .env file (auto-loads API keys and config) ─────────────────
    let _ = dotenvy::dotenv();

    // ── Load configuration from environment ──────────────────────────
    let db_path = std::env::var("ONPP_DB_PATH")
        .unwrap_or_else(|_| {
            std::env::home_dir()
                .map(|h| h.join(".local/share/onpp/onpp.db").to_string_lossy().to_string())
                .unwrap_or_else(|| "/tmp/onpp.db".to_string())
        });
    let bind_addr = std::env::var("ONPP_BIND_ADDR")
        .unwrap_or_else(|_| "127.0.0.1:5055".to_string());

    // Ensure data directory exists
    if let Some(parent) = std::path::Path::new(&db_path).parent() {
        std::fs::create_dir_all(parent).map_err(|e| anyhow::anyhow!("Failed to create data dir: {e}"))?;
    }

    // ── Initialize application state ─────────────────────────────────
    let state = AppState::new(&db_path)?;
    info!("SQLite database initialized at {}", db_path);

    // ── Startup migration: encrypt any legacy plaintext API keys ──
    let crypto = state.crypto.clone();
    let db_path_for_migration = db_path.clone();
    tokio::task::spawn_blocking(move || -> Result<(), String> {
        let conn = DbPath(db_path_for_migration).open().map_err(|e| e.to_string())?;

        let key_row: Option<(Option<String>, Option<String>, Option<String>, Option<String>, Option<String>)> =
            query_row(
                &conn,
                "SELECT groq_api_key, nvidia_api_key, openrouter_api_key, gemini_api_key, cloudflare_api_key
                 FROM processing_flags WHERE id = 'open_notebook:processing_flags'",
                vec![],
                |row| {
                    Ok((
                        row.get(0).map_err(|e| e.to_string())?,
                        row.get(1).map_err(|e| e.to_string())?,
                        row.get(2).map_err(|e| e.to_string())?,
                        row.get(3).map_err(|e| e.to_string())?,
                        row.get(4).map_err(|e| e.to_string())?,
                    ))
                },
            )?;
        let (groq, nvidia, openrouter, gemini, cloudflare) = key_row.unwrap_or_default();

        let key_cols = [
            ("groq_api_key", groq),
            ("nvidia_api_key", nvidia),
            ("openrouter_api_key", openrouter),
            ("gemini_api_key", gemini),
            ("cloudflare_api_key", cloudflare),
        ];

        let mut updates = Vec::new();
        let mut params: Vec<Box<dyn rusqlite::ToSql + Send>> = Vec::new();

        for (col_name, key_val) in key_cols {
            if let Some(ref val) = key_val {
                if !val.is_empty() && !crypto.is_ciphertext(val) {
                    warn!("Found legacy plaintext key in {} — encrypting at rest", col_name);
                    updates.push(format!("{} = COALESCE(NULLIF(?, ''), {})", col_name, col_name));
                    params.push(box_param(crypto.encrypt(val)));
                }
            }
        }

        if !updates.is_empty() {
            updates.push("updated_at = ?".to_string());
            params.push(box_param(now_iso()));
            let sql = format!(
                "UPDATE processing_flags SET {} WHERE id = 'open_notebook:processing_flags'",
                updates.join(", ")
            );
            execute(&conn, &sql, params)?;
            info!("Encrypted {} legacy plaintext API key(s) at rest", updates.len() - 1);
        }

        Ok(())
    }).await.map_err(|e| anyhow::anyhow!("Startup encryption migration failed: {e}"))?;


    let addr: SocketAddr = bind_addr.parse().map_err(|e| anyhow::anyhow!("Invalid bind address: {e}"))?;
    // ── Startup security check ──
    let password = std::env::var("OPEN_NOTEBOOK_PASSWORD").unwrap_or_default();
    let require_auth = std::env::var("OPEN_NOTEBOOK_REQUIRE_AUTH")
        .map(|v| v == "1" || v.eq_ignore_ascii_case("true"))
        .unwrap_or(false);
    let binds_loopback = addr.ip().is_loopback();
    if require_auth && password.trim().is_empty() {
        warn!("═══════════════════════════════════════════════════════════════════════");
        warn!("SECURITY WARNING: OPEN_NOTEBOOK_REQUIRE_AUTH=true but");
        warn!("OPEN_NOTEBOOK_PASSWORD is unset — ALL requests will receive 401.");
        warn!("Set OPEN_NOTEBOOK_PASSWORD in .env or unset OPEN_NOTEBOOK_REQUIRE_AUTH.");
        warn!("═══════════════════════════════════════════════════════════════════════");
    }
    if password.trim().is_empty() && !binds_loopback {
        warn!("═══════════════════════════════════════════════════════════════════════");
        warn!("SECURITY WARNING: OPEN_NOTEBOOK_PASSWORD is unset and server is bound");
        warn!("to a non-loopback address ({}). Anyone on the network can access", addr);
        warn!("all endpoints without authentication. Set OPEN_NOTEBOOK_PASSWORD in .env");
        warn!("or bind to 127.0.0.1 for local-only use.");
        warn!("═══════════════════════════════════════════════════════════════════════");
    }
    info!("HTTP server listening on http://{}", addr);

    // ── Build Axum application ──
    // build_app() assembles CORS + bearer auth + trace layers (see src/lib.rs).
    let app = build_app(state.clone())
        .layer(ServiceBuilder::new().layer(TraceLayer::new_for_http()));

    // ── TCP listener with low-RAM optimizations ──────────────────────
    let listener = tokio::net::TcpListener::bind(addr).await?;

    // ── Serve with axum (hyper defaults are reasonable for low-RAM) ──
    axum::serve(listener, app).await.map_err(|e| anyhow::anyhow!("Server error: {e}"))?;

    Ok(())
}
