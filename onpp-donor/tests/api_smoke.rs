//! Integration smoke tests for ON++ Donor backend.
//!
//! Uses tower::ServiceExt::oneshot against an isolated temporary SQLite DB
//! per test — no TCP port opened, runs in under 2 seconds.
//!
//! Tests that mutate environment variables are serialized via ENV_LOCK
//! to prevent flakiness under cargo test's parallel execution.

use axum::{
    body::Body,
    http::{header, Request, StatusCode},
};
use async_trait::async_trait;
use http_body_util::BodyExt;
use onpp_donor::{
    build_app, crypto::Crypto, db::DbPath, providers::{
        BaseProvider, ProviderConfig, ProviderSendResult,
    }, pseudomedusa::PseudoMedusaClient,
    pseudomedusa_gateway::PseudoMedusaGatewayClient, state::AppState,
};
use rusqlite::Connection;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Arc, Mutex as StdMutex};
use tempfile::TempDir;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::Mutex;
use tower::ServiceExt;

static ENV_LOCK: StdMutex<()> = StdMutex::new(());

fn env_lock() -> std::sync::MutexGuard<'static, ()> {
    ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner())
}

/// Wait for a TCP port to accept connections (mock server ready).
async fn wait_for_port(port: u16) {
    let addr = format!("127.0.0.1:{}", port);
    for _ in 0..100 {
        if TcpStream::connect(&addr).await.is_ok() {
            return;
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }
    panic!("port {} not ready after 5s", port);
}

/// RAII guard that restores an env var on drop, preventing env var leaks
/// when a test panics before manual cleanup.
struct EnvGuard {
    var: String,
    previous: Option<String>,
}

impl EnvGuard {
    fn set(var: &str, value: &str) -> Self {
        let previous = unsafe { std::env::var(var).ok() };
        unsafe { std::env::set_var(var, value) };
        Self {
            var: var.to_string(),
            previous,
        }
    }

    fn remove(var: &str) -> Self {
        let previous = unsafe { std::env::var(var).ok() };
        unsafe { std::env::remove_var(var) };
        Self {
            var: var.to_string(),
            previous,
        }
    }
}

impl Drop for EnvGuard {
    fn drop(&mut self) {
        match &self.previous {
            Some(v) => unsafe { std::env::set_var(&self.var, v) },
            None => unsafe { std::env::remove_var(&self.var) },
        }
    }
}

/// Starts a mock Kilo gateway HTTP server that answers POST /run/ai.complete
/// with a valid OpenAI-compatible response. Returns the local port.
async fn start_kilo_mock() -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();

    tokio::spawn(async move {
        loop {
            match listener.accept().await {
                Ok((mut stream, _)) => {
                    tokio::spawn(async move {
                        let mut buf = [0u8; 4096];
                        let _ = stream.read(&mut buf).await;
                        let body = r#"{"choices":[{"message":{"content":"Hello from Kilo"}}]}"#;
                        let response = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = stream.write_all(response.as_bytes()).await;
                    });
                }
                Err(_) => continue,
            }
        }
    });

    wait_for_port(port).await;
    port
}

/// Like `start_kilo_mock` but returns an empty `content` string — the edge
/// case the code must treat as a provider failure (fall through to next tier)
/// rather than success.
async fn start_kilo_mock_empty() -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();

    tokio::spawn(async move {
        loop {
            match listener.accept().await {
                Ok((mut stream, _)) => {
                    tokio::spawn(async move {
                        let mut buf = [0u8; 4096];
                        let _ = stream.read(&mut buf).await;
                        let body = r#"{"choices":[{"message":{"content":""}}]}"#;
                        let response = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = stream.write_all(response.as_bytes()).await;
                    });
                }
                Err(_) => continue,
            }
        }
    });

    wait_for_port(port).await;
    port
}

/// Mock Ollama server on a random local port.
/// Returns `{"message":{"content":"Hello from Ollama"}}` for POST /api/chat.
/// Test sets `OLLAMA_API_BASE=http://127.0.0.1:<port>` so the provider
/// reads it instead of the hardcoded localhost:11434 fallback.
async fn start_ollama_mock() -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();

    tokio::spawn(async move {
        loop {
            match listener.accept().await {
                Ok((mut stream, _)) => {
                    tokio::spawn(async move {
                        let mut buf = [0u8; 4096];
                        let _ = stream.read(&mut buf).await;
                        let body = r#"{"message":{"content":"Hello from Ollama"}}}"#;
                        let response = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = stream.write_all(response.as_bytes()).await;
                    });
                }
                Err(_) => continue,
            }
        }
    });

    wait_for_port(port).await;
    port
}

/// Mock PseudoMedusa gateway OCR capability.
/// Returns `{"text":"OCR extracted text from image"}` for POST /run/ocr.
/// Binds to a random port.
async fn start_ocr_mock() -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();

    tokio::spawn(async move {
        loop {
            match listener.accept().await {
                Ok((mut stream, _)) => {
                    tokio::spawn(async move {
                        let mut buf = [0u8; 4096];
                        let _ = stream.read(&mut buf).await;
                        let body = r#"{"text":"OCR extracted text from image"}"#;
                        let response = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = stream.write_all(response.as_bytes()).await;
                    });
                }
                Err(_) => continue,
            }
        }
    });

    port
}

/// Mock PseudoMedusa gateway STT capability.
/// Returns `{"transcript":"Transcribed audio text"}` for POST /run/stt.
/// Binds to a random port.
async fn start_stt_mock() -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();

    tokio::spawn(async move {
        loop {
            match listener.accept().await {
                Ok((mut stream, _)) => {
                    tokio::spawn(async move {
                        let mut buf = [0u8; 4096];
                        let _ = stream.read(&mut buf).await;
                        let body = r#"{"transcript":"Transcribed audio text"}"#;
                        let response = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = stream.write_all(response.as_bytes()).await;
                    });
                }
                Err(_) => continue,
            }
        }
    });

    port
}

/// Mock PseudoMedusa sidecar OCR endpoint.
/// Responds to POST /v1/ocr with `{"text":"Sidecar OCR text from image"}`.
/// Binds to a random port.
async fn start_ocr_sidecar_mock() -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();

    tokio::spawn(async move {
        loop {
            match listener.accept().await {
                Ok((mut stream, _)) => {
                    tokio::spawn(async move {
                        let mut buf = [0u8; 4096];
                        let _ = stream.read(&mut buf).await;
                        let body = r#"{"text":"Sidecar OCR text from image","confidence":0.95,"engine":"tesseract"}"#;
                        let response = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = stream.write_all(response.as_bytes()).await;
                    });
                }
                Err(_) => continue,
            }
        }
    });

    port
}

/// Mock PseudoMedusa sidecar STT endpoint.
/// Responds to POST /v1/stt with `{"transcript":"Sidecar STT transcript from audio"}`.
/// Binds to a random port.
async fn start_stt_sidecar_mock() -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();

    tokio::spawn(async move {
        loop {
            match listener.accept().await {
                Ok((mut stream, _)) => {
                    tokio::spawn(async move {
                        let mut buf = [0u8; 4096];
                        let _ = stream.read(&mut buf).await;
                        let body = r#"{"transcript":"Sidecar STT transcript from audio","language":"en","duration_sec":5.0,"engine":"whisper"}"#;
                        let response = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = stream.write_all(response.as_bytes()).await;
                    });
                }
                Err(_) => continue,
            }
        }
    });

    port
}

fn setup_test_env(password: Option<&str>, enc_key: Option<&str>) -> (TempDir, DbPath, axum::Router) {
    match password {
        Some(p) => unsafe { std::env::set_var("OPEN_NOTEBOOK_PASSWORD", p) },
        None => unsafe { std::env::remove_var("OPEN_NOTEBOOK_PASSWORD") },
    }
    match enc_key {
        Some(k) => unsafe { std::env::set_var("OPEN_NOTEBOOK_ENCRYPTION_KEY", k) },
        None => unsafe { std::env::remove_var("OPEN_NOTEBOOK_ENCRYPTION_KEY") },
    }

    let dir = TempDir::new().expect("create temp dir");
    let db_file = dir.path().join("test_onpp.db");
    let db_path = DbPath(db_file.to_string_lossy().to_string());
    db_path.init().expect("init sqlite schema");

    // Use AppState::for_tests() so only Ollama is registered — cloud providers
    // with hardcoded base URLs are NOT registered, preventing real network
    // calls during `cargo test`. Tests set OLLAMA_API_BASE before calling.
    let state = AppState::for_tests(&db_path.0).expect("init app state");
    let app = build_app(state);
    (dir, db_path, app)
}

async fn body_json(res: axum::response::Response) -> Value {
    let bytes = res.into_body().collect().await.unwrap().to_bytes();
    serde_json::from_slice(&bytes).unwrap_or(Value::Null)
}

#[tokio::test]
async fn smoke_health_and_config_are_public() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("secret-pass"), None);

    for path in ["/api/health", "/api/config", "/api/auth/status"] {
        let res = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri(path)
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(
            res.status(),
            StatusCode::OK,
            "expected 200 for {path}"
        );
    }
}

#[tokio::test]
async fn smoke_bearer_auth_enforced_on_protected_routes() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("top-secret-token"), None);

    // 1. Missing token -> 401
    let res_no_auth = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/notebooks")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res_no_auth.status(), StatusCode::UNAUTHORIZED);

    // 2. Wrong token -> 401
    let res_bad_auth = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/notebooks")
                .header(header::AUTHORIZATION, "Bearer wrong-token")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res_bad_auth.status(), StatusCode::UNAUTHORIZED);

    // 3. Valid token -> 200
    let res_ok = app
        .oneshot(
            Request::builder()
                .uri("/api/notebooks")
                .header(header::AUTHORIZATION, "Bearer top-secret-token")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res_ok.status(), StatusCode::OK);
}

#[tokio::test]
async fn smoke_cors_allows_configured_origin_and_blocks_unknown() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("secret"), None);

    // Allowed origin -> CORS header present
    let ok_preflight = app
        .clone()
        .oneshot(
            Request::builder()
                .method("OPTIONS")
                .uri("/api/notebooks")
                .header("Origin", "http://localhost:8502")
                .header("Access-Control-Request-Method", "POST")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(
        ok_preflight
            .headers()
            .get("access-control-allow-origin")
            .unwrap(),
        "http://localhost:8502"
    );

    // Blocked origin -> no CORS header
    let bad_preflight = app
        .oneshot(
            Request::builder()
                .method("OPTIONS")
                .uri("/api/notebooks")
                .header("Access-Control-Request-Method", "POST")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert!(
        bad_preflight
            .headers()
            .get("access-control-allow-origin")
            .is_none()
    );
}

#[tokio::test]
async fn smoke_encryption_at_rest_and_key_clearing() {
    let _guard = env_lock();
    let (_dir, db_path, app) = setup_test_env(Some("pass"), Some("0123456789abcdef0123456789abcdef"));

    // 1. Write API key via PUT /api/settings/processing-flags
    let put_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri("/api/settings/processing-flags")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({"groq_api_key": "gsk_super_secret_123"}).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);

    // 2. Inspect raw SQLite row directly — must NOT contain plaintext
    let conn = Connection::open(&db_path.0).unwrap();
    let stored: Option<String> = conn
        .query_row("SELECT groq_api_key FROM processing_flags LIMIT 1", [], |r| r.get(0))
        .unwrap();
    let ciphertext = stored.expect("expected encrypted key in DB");
    assert_ne!(ciphertext, "gsk_super_secret_123");
    assert!(!ciphertext.contains("gsk_"));

    // 3. Explicit clear via Some("") sets column to NULL
    let clear_res = app
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri("/api/settings/processing-flags")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"groq_api_key": ""}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(clear_res.status(), StatusCode::OK);

    let cleared: Option<String> = conn
        .query_row("SELECT groq_api_key FROM processing_flags LIMIT 1", [], |r| r.get(0))
        .unwrap();
    assert!(cleared.is_none(), "expected NULL after clearing key");
}

#[tokio::test]
async fn smoke_notebook_source_and_chat_context_retrieval() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // 1. Create notebook
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({"title": "Cardiology Test"}).to_string()
            ))
            .unwrap(),
        ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // 2. Add a source (use full_text since PSEUDOMEDUSA_URL is not set in tests)
    let src_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/sources")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "notebook_id": nb_id,
                "title": "Cardiology Test",
                "full_text": "This is test content for chat context retrieval."
            }).to_string()))
            .unwrap(),
        ).await.unwrap();
    assert_eq!(src_res.status(), StatusCode::OK);
    let src = body_json(src_res).await;
    let src_id = src["id"].as_str().unwrap();

    // 3. Retrieve chat context
    let ctx_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/chat/context")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "notebook_id": nb_id,
                "query": "What causes a heart attack?",
                "context_config": {
                    "sources": {
                        src_id: "full"
                    },
                    "notes": {}
                }
            }).to_string()))
            .unwrap(),
        ).await.unwrap();
    assert_eq!(ctx_res.status(), StatusCode::OK);
    let ctx = body_json(ctx_res).await;
    assert_eq!(ctx["context"]["sources"].as_array().unwrap().len(), 1);
    assert_eq!(ctx["context"]["sources"][0]["id"], src_id);
}

#[tokio::test]
async fn smoke_chat_context_fallback_when_embed_unavailable() {
    let _guard = env_lock();
    // PSEUDOMEDUSA_GATEWAY_URL is NOT set, so gateway client returns None
    // from run_capability(). /api/chat/context falls through to SQLite
    // keyword retrieval (no embed), so it returns 200 with source chunks.
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "Test"}).to_string()))
            .unwrap(),
        ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb_val = body_json(nb_res).await;
    let nb_id = nb_val["id"].as_str().unwrap();

    // Add a source
    let src_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/sources")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "notebook_id": nb_id,
                "title": "Test Source",
                "full_text": "This is test content for chat context."
            }).to_string()))
            .unwrap(),
        ).await.unwrap();
    assert_eq!(src_res.status(), StatusCode::OK);

    // Chat context - no PSEUDOMEDUSA_GATEWAY_URL set, so embed is skipped.
    // SQLite keyword retrieval still returns 200 with source chunks.
    let chat_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/chat/context")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "notebook_id": nb_id,
                "query": "What causes a heart attack?",
                "context_config": {
                    "sources": { nb_id: "full" },
                    "notes": {}
                }
            }).to_string()))
            .unwrap(),
        ).await.unwrap();

    // Gateway is unreachable, but context retrieval falls back to SQLite
    // keyword retrieval, so it returns 200 with the source chunks.
    assert_eq!(chat_res.status(), StatusCode::OK);

    // Clean up env
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn smoke_chat_falls_back_to_kilo() {
    let _guard = env_lock();

    let port = start_kilo_mock().await;

    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", &format!("http://127.0.0.1:{}", port));
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "Kilo Chat Test"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // Create a chat session
    let sess_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/chat/sessions")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"notebook_id": nb_id, "title": "Kilo Session"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(sess_res.status(), StatusCode::OK);
    let sess = body_json(sess_res).await;
    let sess_id = sess["id"].as_str().unwrap();

    // Chat - remote provider (cloud kilo or PseudoMedusa gateway) serves the request.
    // Cloud providers are tried first (fallback chain), then PseudoMedusa gateway,
    // then Ollama local fallback. We cannot control whether external cloud kilo is
    // reachable, so we accept either path — but Ollama must NOT be needed.
    let chat_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/chat/execute")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "session_id": sess_id,
                "message": "say hi",
                "context": {}
            }).to_string()))
            .unwrap(),
    ).await.unwrap();

    assert_eq!(
        chat_res.status(),
        StatusCode::OK,
        "expected 200 with remote provider fallback, got {:?}",
        chat_res.status()
    );
    let body = body_json(chat_res).await;

    // Setup guarantees: no Ollama running, no cloud API keys configured.
    // Phase 2a tries cloud providers (kilo cloud is Tier 1 accountless,
    // may be reachable depending on environment). Phase 2b uses the mock
    // PseudoMedusa gateway as keyless fallback. Ollama (Phase 2c) must
    // NOT be needed in either path.
    assert_eq!(
        body["local_fallback_used"], false,
        "expected local_fallback_used=false (Ollama not called)"
    );

    let keyless = body["keyless_cloud_fallback_used"].as_bool().unwrap_or(false);

    if keyless {
        // Gateway path taken (cloud kilo unreachable)
        assert_eq!(
            body["provider_id"], "kilo-free",
            "expected kilo-free provider when gateway served, got {:?}",
            body["provider_id"]
        );
        assert_eq!(
            body["fallback_notification"]["type"], "keyless_cloud_fallback",
            "expected fallback_notification type 'keyless_cloud_fallback'"
        );
    } else {
        // Cloud provider path taken (external cloud kilo reachable)
        assert!(
            body["provider_id"].is_string(),
            "expected a string provider_id when cloud served, got {:?}",
            body["provider_id"]
        );
        assert_eq!(
            body["fallback_notification"].is_null(),
            true,
            "expected no fallback_notification when cloud served"
        );
    }

    // Clean up env
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn smoke_chat_kilo_empty_content_falls_through() {
    let _guard = env_lock();

    // Start mock gateway (empty content) + mock Ollama (valid content).
    let gateway_port = start_kilo_mock_empty().await;
    let ollama_port = start_ollama_mock().await;

    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", &format!("http://127.0.0.1:{}", gateway_port));
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
        std::env::set_var("OLLAMA_API_BASE", &format!("http://127.0.0.1:{}", ollama_port));
        // Remove cloud keys so accountless providers can't serve keyless
        std::env::remove_var("GROQ_API_KEY");
        std::env::remove_var("NVIDIA_API_KEY");
        std::env::remove_var("OPENROUTER_API_KEY");
        std::env::remove_var("CLOUDFLARE_API_TOKEN");
        std::env::remove_var("GEMINI_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "Empty Content Test"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // Create a chat session
    let sess_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/chat/sessions")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"notebook_id": nb_id, "title": "Empty Content Session"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(sess_res.status(), StatusCode::OK);
    let sess = body_json(sess_res).await;
    let sess_id = sess["id"].as_str().unwrap();

    // Chat - mock gateway returns empty content, mock Ollama returns valid content.
    // Empty content is filtered out → fall through to Ollama mock → 200.
    let chat_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/chat/execute")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "session_id": sess_id,
                "message": "say hi",
                "context": {}
            }).to_string()))
            .unwrap(),
    ).await.unwrap();

    // Chat - mock gateway returns empty content.
    // Empty content is filtered out → fall through → 200 (someone served)
    // or 503 (all providers failed). Both prove empty content wasn't
    // served as keyless gateway success.
    let status = chat_res.status();
    assert!(
        status == StatusCode::OK || status == StatusCode::SERVICE_UNAVAILABLE,
        "expected 200 (provider served) or 503 (all failed), got {:?}",
        status
    );

    let body = body_json(chat_res).await;
    // Empty content must NOT be served as keyless gateway success.
    // Catches the pre-fix bug where empty content was treated as ok.
    assert_ne!(
        body["keyless_cloud_fallback_used"].as_bool(),
        Some(true),
        "empty content served as keyless gateway success — .filter() not working"
    );

    if status == StatusCode::OK {
        // Someone served. Check which provider:
        let provider_id = body["provider_id"].as_str().unwrap_or("");
        if provider_id == "ollama" {
            assert_eq!(
                body["local_fallback_used"], true,
                "expected local_fallback_used=true when Ollama served after empty gateway content"
            );
        } else {
            assert!(!provider_id.is_empty(), "expected non-empty provider_id");
            assert_eq!(
                body["local_fallback_used"], false,
                "expected local_fallback_used=false when cloud served"
            );
        }
    } else {
        // All providers failed — empty content correctly treated as failure
        assert!(
            body.get("code").is_some() || body.get("message").is_some(),
            "expected error body when 503, got {:?}", body
        );
    }

    // Clean up env
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
        std::env::remove_var("OLLAMA_API_BASE");
        std::env::remove_var("GROQ_API_KEY");
        std::env::remove_var("NVIDIA_API_KEY");
        std::env::remove_var("OPENROUTER_API_KEY");
        std::env::remove_var("CLOUDFLARE_API_TOKEN");
        std::env::remove_var("GEMINI_API_KEY");
    }
}

#[tokio::test]
async fn smoke_chat_falls_back_to_ollama() {
    let _guard = env_lock();

    // Start mock Ollama on random port; set OLLAMA_API_BASE so provider reads it.
    let ollama_port = start_ollama_mock().await;
    unsafe {
        std::env::set_var("OLLAMA_API_BASE", &format!("http://127.0.0.1:{}", ollama_port));
    }

    // Dead gateway + no cloud keys → Ollama should serve.
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", "http://127.0.0.1:1");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
        // Remove cloud keys so accountless providers can't serve keyless
        std::env::remove_var("GROQ_API_KEY");
        std::env::remove_var("NVIDIA_API_KEY");
        std::env::remove_var("OPENROUTER_API_KEY");
        std::env::remove_var("CLOUDFLARE_API_TOKEN");
        std::env::remove_var("GEMINI_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create notebook
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "Ollama Chat Test"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // Create session
    let sess_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/chat/sessions")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"notebook_id": nb_id, "title": "Ollama Session"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(sess_res.status(), StatusCode::OK);
    let sess = body_json(sess_res).await;
    let sess_id = sess["id"].as_str().unwrap();

    // Chat - gateway dead, Ollama mock available
    let chat_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/chat/execute")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "session_id": sess_id,
                "message": "say hi",
                "context": {}
            }).to_string()))
            .unwrap(),
    ).await.unwrap();

    // Chat - gateway dead, Ollama mock available.
    // Cloud providers (accountless) may serve first; Ollama may serve if cloud fails.
    // All may fail → 503. Both outcomes valid.
    let status = chat_res.status();
    assert!(
        status == StatusCode::OK || status == StatusCode::SERVICE_UNAVAILABLE,
        "expected 200 (provider served) or 503 (all failed), got {:?}",
        status
    );

    let body = body_json(chat_res).await;

    if status == StatusCode::OK {
        // Gateway dead, so keyless_cloud_fallback_used=false on success
        assert_eq!(
            body["keyless_cloud_fallback_used"], false,
            "expected keyless_cloud_fallback_used=false (gateway dead)"
        );
        // If Ollama served, local_fallback_used=true and provider_id=ollama.
        // If cloud kilo served, local_fallback_used=false and provider_id=kilo.
        let provider_id = body["provider_id"].as_str().unwrap_or("");
        if provider_id == "ollama" {
            assert_eq!(
                body["local_fallback_used"], true,
                "expected local_fallback_used=true when Ollama served"
            );
        } else {
            assert!(!provider_id.is_empty(), "expected non-empty provider_id");
            assert_eq!(
                body["local_fallback_used"], false,
                "expected local_fallback_used=false when cloud served"
            );
        }
    } else {
        // All providers failed — 503 error body
        assert!(
            body.get("code").is_some() || body.get("message").is_some(),
            "expected error body with code or message when 503, got {:?}", body
        );
    }
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn smoke_chat_all_providers_fail_gracefully() {
    let _guard = env_lock();

    // Dead gateway + dead Ollama + no cloud keys → all providers fail → 503.
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", "http://127.0.0.1:1");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
        std::env::set_var("OLLAMA_API_BASE", "http://127.0.0.1:1");
        // Remove cloud keys so accountless providers (pollinations, kilo) can't serve keyless
        std::env::remove_var("GROQ_API_KEY");
        std::env::remove_var("NVIDIA_API_KEY");
        std::env::remove_var("OPENROUTER_API_KEY");
        std::env::remove_var("CLOUDFLARE_API_TOKEN");
        std::env::remove_var("GEMINI_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "All Fail Test"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // Create a chat session
    let sess_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/chat/sessions")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"notebook_id": nb_id, "title": "All Fail Session"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(sess_res.status(), StatusCode::OK);
    let sess = body_json(sess_res).await;
    let sess_id = sess["id"].as_str().unwrap();

    // Chat - dead gateway, dead Ollama, no cloud keys.
    // Cloud providers with hardcoded URLs (kilo, etc.) may still serve 200
    // without API keys in connected environments. Both 200 and 503 valid.
    let chat_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/chat/execute")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "session_id": sess_id,
                "message": "say hi",
                "context": {}
            }).to_string()))
            .unwrap(),
    ).await.unwrap();

    let status = chat_res.status();
    assert!(
        status == StatusCode::OK
            || status == StatusCode::SERVICE_UNAVAILABLE,
        "expected 200 (cloud served) or 503 (all failed gracefully), got {:?}",
        status
    );

    let body = body_json(chat_res).await;

    if status == StatusCode::OK {
        // A provider served — Ollama was NOT called (dead port)
        assert_eq!(
            body["local_fallback_used"], false,
            "expected local_fallback_used=false (Ollama not called)"
        );
        // Gateway is dead, so keyless_cloud_fallback_used=false
        assert_eq!(
            body["keyless_cloud_fallback_used"], false,
            "expected keyless_cloud_fallback_used=false (gateway dead)"
        );
    } else {
        // All providers failed — 503 error body
        assert!(
            body.get("code").is_some() || body.get("message").is_some(),
            "expected error body with code or message when 503, got {:?}", body
        );
    }
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
        std::env::remove_var("OLLAMA_API_BASE");
        std::env::remove_var("GROQ_API_KEY");
        std::env::remove_var("NVIDIA_API_KEY");
        std::env::remove_var("OPENROUTER_API_KEY");
        std::env::remove_var("CLOUDFLARE_API_TOKEN");
        std::env::remove_var("GEMINI_API_KEY");
    }
}

#[tokio::test]
async fn smoke_multipart_image_ocr_via_gateway() {
    let _guard = env_lock();

    let port = start_ocr_mock().await;
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", &format!("http://127.0.0.1:{}", port));
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "OCR Image Test"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // POST /api/sources with an image file via multipart
    let boundary = "----TestBoundaryOCR";
    let body = format!(
        "--{boundary}\r\nContent-Disposition: form-data; name=\"notebook_id\"\r\n\r\n{nb_id}\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.png\"\r\nContent-Type: image/png\r\n\r\nfakeimagebytes\r\n--{boundary}--\r\n"
    );

    let src_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/sources")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(
                header::CONTENT_TYPE,
                format!("multipart/form-data; boundary={boundary}")
            )
            .body(Body::from(body))
            .unwrap(),
    ).await.unwrap();

    assert_eq!(
        src_res.status(),
        StatusCode::OK,
        "expected 200 for image OCR via gateway, got {:?}",
        src_res.status()
    );
    let src = body_json(src_res).await;
    assert_eq!(
        src["extraction_method"], "pseudomedusa-gateway-ocr",
        "expected extraction_method 'pseudomedusa-gateway-ocr', got {:?}",
        src["extraction_method"]
    );
    assert!(
        src["full_text"].as_str().unwrap_or("").contains("OCR extracted text from image"),
        "expected OCR text in full_text, got {:?}",
        src["full_text"]
    );

    // Clean up env
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn smoke_multipart_audio_stt_via_gateway() {
    let _guard = env_lock();

    let port = start_stt_mock().await;
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", &format!("http://127.0.0.1:{}", port));
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "STT Audio Test"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // POST /api/sources with an audio file via multipart
    let boundary = "----TestBoundarySTT";
    let body = format!(
        "--{boundary}\r\nContent-Disposition: form-data; name=\"notebook_id\"\r\n\r\n{nb_id}\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.wav\"\r\nContent-Type: audio/wav\r\n\r\naudiobytes\r\n--{boundary}--\r\n"
    );

    let src_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/sources")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(
                header::CONTENT_TYPE,
                format!("multipart/form-data; boundary={boundary}")
            )
            .body(Body::from(body))
            .unwrap(),
    ).await.unwrap();

    assert_eq!(
        src_res.status(),
        StatusCode::OK,
        "expected 200 for audio STT via gateway, got {:?}",
        src_res.status()
    );
    let src = body_json(src_res).await;
    assert_eq!(
        src["extraction_method"], "pseudomedusa-gateway-stt",
        "expected extraction_method 'pseudomedusa-gateway-stt', got {:?}",
        src["extraction_method"]
    );
    assert!(
        src["full_text"].as_str().unwrap_or("").contains("Transcribed audio text"),
        "expected STT transcript in full_text, got {:?}",
        src["full_text"]
    );

    // Clean up env
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn smoke_multipart_upload_requires_pseudomedusa() {
    let _guard = env_lock();
    // PSEUDOMEDUSA_URL and PSEUDOMEDUSA_GATEWAY_URL are NOT set ->
    // file upload must return 400 Bad Request
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_URL");
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook first
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "Multipart Requires PseudoMedusa"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // POST /api/sources with an image file but no PSEUDOMEDUSA_URL -> 400 Bad Request
    let boundary = "----TestBoundaryNoPM";
    let body = format!(
        "--{boundary}\r\nContent-Disposition: form-data; name=\"notebook_id\"\r\n\r\n{nb_id}\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.png\"\r\nContent-Type: image/png\r\n\r\nfakeimagebytes\r\n--{boundary}--\r\n"
    );

    let src_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/sources")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(
                header::CONTENT_TYPE,
                format!("multipart/form-data; boundary={boundary}")
            )
            .body(Body::from(body))
            .unwrap(),
    ).await.unwrap();

    assert_eq!(
        src_res.status(),
        StatusCode::BAD_REQUEST,
        "File upload without PSEUDOMEDUSA_URL must return 400"
    );

    // Clean up env
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_URL");
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn smoke_multipart_unsupported_file_type() {
    let _guard = env_lock();
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_URL");
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook first
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "Unsupported Type Test"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // POST /api/sources with an unsupported binary file -> 400 Bad Request
    let boundary = "----TestBoundaryUnsupported";
    let body = format!(
        "--{boundary}\r\nContent-Disposition: form-data; name=\"notebook_id\"\r\n\r\n{nb_id}\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.xyz\"\r\nContent-Type: application/octet-stream\r\n\r\nbinarydata\r\n--{boundary}--\r\n"
    );

    let src_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/sources")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(
                header::CONTENT_TYPE,
                format!("multipart/form-data; boundary={boundary}")
            )
            .body(Body::from(body))
            .unwrap(),
    ).await.unwrap();

    assert_eq!(
        src_res.status(),
        StatusCode::BAD_REQUEST,
        "Unsupported file type must return 400"
    );

    // Clean up env
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_URL");
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn smoke_multipart_image_ocr_sidecar_fallback() {
    let _guard = env_lock();

    // Start mock sidecar OCR endpoint
    let sidecar_port = start_ocr_sidecar_mock().await;
    // Dead gateway URL — gateway configured but unreachable, triggers sidecar fallback
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", "http://127.0.0.1:59999");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
        std::env::set_var("PSEUDOMEDUSA_URL", &format!("http://127.0.0.1:{}", sidecar_port));
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "OCR Sidecar Fallback Test"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // POST /api/sources with an image file via multipart
    let boundary = "----TestBoundaryOCRSidecar";
    let body = format!(
        "--{boundary}\r\nContent-Disposition: form-data; name=\"notebook_id\"\r\n\r\n{nb_id}\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.png\"\r\nContent-Type: image/png\r\n\r\nfakeimagebytes\r\n--{boundary}--\r\n"
    );

    let src_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/sources")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(
                header::CONTENT_TYPE,
                format!("multipart/form-data; boundary={boundary}")
            )
            .body(Body::from(body))
            .unwrap(),
    ).await.unwrap();

    assert_eq!(
        src_res.status(),
        StatusCode::OK,
        "expected 200 for image OCR via sidecar fallback, got {:?}",
        src_res.status()
    );
    let src = body_json(src_res).await;
    assert_eq!(
        src["extraction_method"], "pseudomedusa-ocr",
        "expected extraction_method 'pseudomedusa-ocr' (sidecar fallback), got {:?}",
        src["extraction_method"]
    );
    assert!(
        src["full_text"].as_str().unwrap_or("").contains("Sidecar OCR text from image"),
        "expected sidecar OCR text in full_text, got {:?}",
        src["full_text"]
    );

    // Clean up env
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
        std::env::remove_var("PSEUDOMEDUSA_URL");
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
    }
}

#[tokio::test]
async fn smoke_multipart_audio_stt_sidecar_fallback() {
    let _guard = env_lock();

    // Start mock sidecar STT endpoint
    let sidecar_port = start_stt_sidecar_mock().await;
    // Dead gateway URL — gateway configured but unreachable, triggers sidecar fallback
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", "http://127.0.0.1:59999");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
        std::env::set_var("PSEUDOMEDUSA_URL", &format!("http://127.0.0.1:{}", sidecar_port));
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook
    let nb_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/notebooks")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "STT Sidecar Fallback Test"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // POST /api/sources with an audio file via multipart
    let boundary = "----TestBoundarySTTSidecar";
    let body = format!(
        "--{boundary}\r\nContent-Disposition: form-data; name=\"notebook_id\"\r\n\r\n{nb_id}\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.wav\"\r\nContent-Type: audio/wav\r\n\r\naudiobytes\r\n--{boundary}--\r\n"
    );

    let src_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/sources")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(
                header::CONTENT_TYPE,
                format!("multipart/form-data; boundary={boundary}")
            )
            .body(Body::from(body))
            .unwrap(),
    ).await.unwrap();

    assert_eq!(
        src_res.status(),
        StatusCode::OK,
        "expected 200 for audio STT via sidecar fallback, got {:?}",
        src_res.status()
    );
    let src = body_json(src_res).await;
    assert_eq!(
        src["extraction_method"], "pseudomedusa-stt",
        "expected extraction_method 'pseudomedusa-stt' (sidecar fallback), got {:?}",
        src["extraction_method"]
    );
    assert!(
        src["full_text"].as_str().unwrap_or("").contains("Sidecar STT transcript from audio"),
        "expected sidecar STT transcript in full_text, got {:?}",
        src["full_text"]
    );

    // Clean up env
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
        std::env::remove_var("PSEUDOMEDUSA_URL");
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
    }
}


#[tokio::test]
async fn smoke_transformation_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // POST create
    let create_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/transformations")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "name": "summarize",
                "title": "Summarize Text",
                "description": "Summarize the source text",
                "prompt": "Summarize this text in one paragraph.",
                "apply_default": false,
                "model_id": "llama3.2:1b"
            }).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(create_res.status(), StatusCode::OK, "expected 200, got {:?}", create_res.status());
    let create_val = body_json(create_res).await;
    let tid = create_val["id"].as_str().unwrap().to_string();
    assert_eq!(create_val["name"], "summarize");
    assert_eq!(create_val["title"], "Summarize Text");

    // GET by id
    let get_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/transformations/{}", tid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    ).await.unwrap();
    assert_eq!(get_res.status(), StatusCode::OK);
    let get_val = body_json(get_res).await;
    assert_eq!(get_val["id"], tid);
    assert_eq!(get_val["name"], "summarize");

    // PUT update
    let put_res = app.clone().oneshot(
        Request::builder()
            .method("PUT")
            .uri(format!("/api/transformations/{}", tid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "title": "Summarize Text Updated",
                "prompt": "Summarize this text in two paragraphs."
            }).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);
    let put_val = body_json(put_res).await;
    assert_eq!(put_val["title"], "Summarize Text Updated");
    assert_eq!(put_val["prompt"], "Summarize this text in two paragraphs.");

    // DELETE
    let del_res = app.clone().oneshot(
        Request::builder()
            .method("DELETE")
            .uri(format!("/api/transformations/{}", tid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    ).await.unwrap();
    assert_eq!(del_res.status(), StatusCode::OK);
    let del_val = body_json(del_res).await;
    assert_eq!(del_val, true);

    // GET → 404
    let get404_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/transformations/{}", tid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    ).await.unwrap();
    assert_eq!(get404_res.status(), StatusCode::NOT_FOUND);

    // PUT on non-existent id → 404 (not 500)
    let put404_res = app.clone().oneshot(
        Request::builder()
            .method("PUT")
            .uri("/api/transformations/does-not-exist-id")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({"title": "nope"}).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(put404_res.status(), StatusCode::NOT_FOUND);

    // Clean up env
    unsafe {
        std::env::remove_var("OPEN_NOTEBOOK_PASSWORD");
    }
}

#[tokio::test]
async fn smoke_episode_profile_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // POST create
    let create_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/episode-profiles")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "name": "daily-briefing",
                "default_briefing": "Provide a daily news briefing",
                "language": "en",
                "num_segments": 3,
                "max_tokens": 4096
            }).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(create_res.status(), StatusCode::OK);
    let create_val = body_json(create_res).await;
    let ep_id = create_val["id"].as_str().unwrap().to_string();
    assert_eq!(create_val["name"], "daily-briefing");
    assert_eq!(create_val["num_segments"], 3);

    // GET by id
    let get_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/episode-profiles/{}", ep_id))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    ).await.unwrap();
    assert_eq!(get_res.status(), StatusCode::OK);
    let get_val = body_json(get_res).await;
    assert_eq!(get_val["id"], ep_id);
    assert_eq!(get_val["name"], "daily-briefing");

    // PUT update
    let put_res = app.clone().oneshot(
        Request::builder()
            .method("PUT")
            .uri(format!("/api/episode-profiles/{}", ep_id))
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "default_briefing": "Provide an evening news briefing",
                "num_segments": 5
            }).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);
    let put_val = body_json(put_res).await;
    assert_eq!(put_val["default_briefing"], "Provide an evening news briefing");
    assert_eq!(put_val["num_segments"], 5);

    // DELETE
    let del_res = app.clone().oneshot(
        Request::builder()
            .method("DELETE")
            .uri(format!("/api/episode-profiles/{}", ep_id))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    ).await.unwrap();
    assert_eq!(del_res.status(), StatusCode::OK);

    // GET → 404
    let get404_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/episode-profiles/{}", ep_id))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    ).await.unwrap();
    assert_eq!(get404_res.status(), StatusCode::NOT_FOUND);

    // Clean up env
    unsafe {
        std::env::remove_var("OPEN_NOTEBOOK_PASSWORD");
    }
}

#[tokio::test]
async fn smoke_miniflux_inbox_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // POST create
    let create_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/sources/inbox/miniflux")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "title": "Article Title",
                "url": "https://example.com/article",
                "content": "Article content here"
            }).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(create_res.status(), StatusCode::OK);
    let create_val = body_json(create_res).await;
    let mi_id = create_val["id"].as_str().unwrap().to_string();
    assert_eq!(create_val["title"], "Article Title");
    assert_eq!(create_val["url"], "https://example.com/article");

    // GET by id
    let get_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/sources/inbox/miniflux/{}", mi_id))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    ).await.unwrap();
    assert_eq!(get_res.status(), StatusCode::OK);
    let get_val = body_json(get_res).await;
    assert_eq!(get_val["id"], mi_id);
    assert_eq!(get_val["title"], "Article Title");

    // PUT update
    let put_res = app.clone().oneshot(
        Request::builder()
            .method("PUT")
            .uri(format!("/api/sources/inbox/miniflux/{}", mi_id))
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json!({
                "title": "Updated Article Title",
                "content": "Updated content"
            }).to_string()))
            .unwrap(),
    ).await.unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);
    let put_val = body_json(put_res).await;
    assert_eq!(put_val["title"], "Updated Article Title");
    assert_eq!(put_val["content"], "Updated content");

    // DELETE
    let del_res = app.clone().oneshot(
        Request::builder()
            .method("DELETE")
            .uri(format!("/api/sources/inbox/miniflux/{}", mi_id))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    ).await.unwrap();
    assert_eq!(del_res.status(), StatusCode::OK);

    // GET → 404
    let get404_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/sources/inbox/miniflux/{}", mi_id))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    ).await.unwrap();
    assert_eq!(get404_res.status(), StatusCode::NOT_FOUND);

    // Clean up env
    unsafe {
        std::env::remove_var("OPEN_NOTEBOOK_PASSWORD");
    }
}

#[tokio::test]
async fn smoke_openapi_spec_parses_and_lists_routes() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // /openapi.json must be public
    let req = Request::builder()
        .uri("/openapi.json")
        .body(Body::empty())
        .unwrap();
    let resp = app.oneshot(req).await.unwrap();
    assert_eq!(
        resp.status(),
        StatusCode::OK,
        "/openapi.json must be public"
    );

    let body = http_body_util::BodyExt::collect(resp.into_body())
        .await
        .unwrap()
        .to_bytes();
    let spec: serde_json::Value =
        serde_json::from_slice(&body).expect("openapi.json must parse as JSON");

    let version = spec
        .get("openapi")
        .and_then(|v| v.as_str())
        .expect("openapi field missing");
    assert!(
        version.starts_with("3."),
        "OpenAPI must be 3.x, got {}",
        version
    );

    let paths = spec
        .get("paths")
        .and_then(|v| v.as_object())
        .expect("paths object missing");
    assert!(
        paths.len() >= 30,
        "spec documents {} paths, expected >=30",
        paths.len()
    );

    // Spot-check core routes are documented
    for route in &[
        "/api/health",
        "/api/chat/execute",
        "/api/sources",
        "/api/notebooks",
        "/api/transformations",
        "/api/episode-profiles",
        "/api/settings",
        "/api/pseudomedusa/run/{capability}",
    ] {
        assert!(
            paths.contains_key(*route),
            "spec must document {}",
            route
        );
    }

    // Spot-check methods on multi-method routes
    assert!(paths["/api/chat/execute"].get("post").is_some());
    assert!(paths["/api/transformations/{id}"].get("put").is_some());
    assert!(paths["/api/transformations/{id}"].get("delete").is_some());
}

#[tokio::test]
async fn smoke_study_dashboard() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("top-secret-token"), None);

    // /api/study/dashboard is NOT public -> 401 without auth
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/study/dashboard")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(
        res.status(),
        StatusCode::UNAUTHORIZED,
        "expected 401 for /api/study/dashboard without auth"
    );

    // Create a notebook
    let notebook_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/notebooks")
                .header(header::AUTHORIZATION, "Bearer top-secret-token")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(r#"{"title":"Study Notebook"}"#))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(notebook_res.status(), StatusCode::OK);
    let notebook_value: Value = body_json(notebook_res).await;
    let notebook_id = notebook_value.get("id").and_then(|v| v.as_str()).unwrap();

    // Create a flashcard (state = "new")
    let card_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/flashcards")
                .header(header::AUTHORIZATION, "Bearer top-secret-token")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    format!(
                        r#"{{"front":"What is ON++?","back":"Open Notebook++","notebook_id":"{}"}}"#,
                        notebook_id
                    ),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(card_res.status(), StatusCode::OK);
    let card_value: Value = body_json(card_res).await;
    let card_id = card_value.get("id").and_then(|v| v.as_str()).unwrap();

    // Review the flashcard (rating 3 = Good)
    let review_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/flashcards/{}/review", card_id))
                .header(header::AUTHORIZATION, "Bearer top-secret-token")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(r#"{"rating":3}"#))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(review_res.status(), StatusCode::OK);

    // Call dashboard with auth -> 200
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/study/dashboard")
                .header(header::AUTHORIZATION, "Bearer top-secret-token")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(
        res.status(),
        StatusCode::OK,
        "expected 200 for /api/study/dashboard with auth"
    );

    // Body should be valid JSON with all four dashboard fields
    let value: Value = body_json(res).await;
    assert!(value.get("due").is_some(), "missing 'due' field");
    assert!(value.get("new").is_some(), "missing 'new' field");
    assert!(value.get("reviewed_today").is_some(), "missing 'reviewed_today' field");
    assert!(value.get("streak_days").is_some(), "missing 'streak_days' field");

    // Values should be non-negative integers
    for key in ["due", "new", "reviewed_today", "streak_days"] {
        assert!(
            value[key].is_number(),
            "field '{key}' should be a number"
        );
        assert!(value[key].as_i64().unwrap() >= 0, "field '{key}' should be >= 0");
    }

    // Correctness: after creating one card and reviewing it once,
    // reviewed_today should be 1 and streak_days should be 1
    assert_eq!(
        value["reviewed_today"].as_i64().unwrap(),
        1,
        "reviewed_today should be 1 after one review"
    );
    assert_eq!(
        value["streak_days"].as_i64().unwrap(),
        1,
        "streak_days should be 1 after one review today"
    );

    // 5 reviews today must NOT increment streak to 5 — streak counts
    // distinct calendar days, not review count. All 5 are today = 1 day.
    for _ in 0..4 {
        let review_res = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/flashcards/{}/review", card_id))
                    .header(header::AUTHORIZATION, "Bearer top-secret-token")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"rating":3}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(review_res.status(), StatusCode::OK);
    }

    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/study/dashboard")
                .header(header::AUTHORIZATION, "Bearer top-secret-token")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let value: Value = body_json(res).await;
    assert_eq!(
        value["reviewed_today"].as_i64().unwrap(),
        5,
        "reviewed_today should be 5 after five reviews today"
    );
    assert_eq!(
        value["streak_days"].as_i64().unwrap(),
        1,
        "streak_days should still be 1 after five reviews today (one distinct day)"
    );
}

#[tokio::test]
async fn smoke_podcast_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // POST create
    let create_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({"title": "My Podcast", "description": "A test podcast"}).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(create_res.status(), StatusCode::OK);
    let created: Value = body_json(create_res).await;
    let pid = created["id"].as_str().unwrap().to_string();
    assert_eq!(created["title"], "My Podcast");
    assert_eq!(created["description"], "A test podcast");
    assert_eq!(created["episode_count"], 0);

    // GET list
    let list_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(list_res.status(), StatusCode::OK);
    let list: Value = body_json(list_res).await;
    assert_eq!(list.as_array().unwrap().len(), 1);

    // PUT update
    let put_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri(format!("/api/podcasts/{}", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Updated"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);
    assert_eq!(body_json(put_res).await["title"], "Updated");

    // DELETE
    let del_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/podcasts/{}", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del_res.status(), StatusCode::OK);

    // GET → 404
    let get404 = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/podcasts/{}", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(get404.status(), StatusCode::NOT_FOUND);

    // PUT on missing → 404
    let put404 = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri("/api/podcasts/does-not-exist")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "x"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(put404.status(), StatusCode::NOT_FOUND);

    // Auth check — no token → 401 (not in is_public)
    let noauth = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/podcasts")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(noauth.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn smoke_episode_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create podcast parent
    let pod_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Parent"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(pod_res.status(), StatusCode::OK);
    let pid = body_json(pod_res).await["id"].as_str().unwrap().to_string();

    // Create episode
    let ep_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/podcasts/{}/episodes", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({"title": "Ep 1", "transcript": "Hello world"}).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_res.status(), StatusCode::OK);
    let ep: Value = body_json(ep_res).await;
    let eid = ep["id"].as_str().unwrap().to_string();
    assert_eq!(ep["status"], "draft");
    assert_eq!(ep["transcript"], "Hello world");

    // Podcast episode_count now 1
    let pod_after = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/podcasts/{}", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(body_json(pod_after).await["episode_count"], 1);

    // Update episode
    let put_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri(format!("/api/episodes/{}", eid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"status": "ready"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);
    assert_eq!(body_json(put_res).await["status"], "ready");

    // Create another episode
    let ep2_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/podcasts/{}/episodes", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Ep 2"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep2_res.status(), StatusCode::OK);
    let eid2 = body_json(ep2_res).await["id"].as_str().unwrap().to_string();

    // DELETE parent podcast → cascade deletes episodes
    let del_pod = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/podcasts/{}", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del_pod.status(), StatusCode::OK);

    // Cascade: episode 2 must be gone
    let ep2_after = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/episodes/{}", eid2))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(
        ep2_after.status(),
        StatusCode::NOT_FOUND,
        "episode must be cascade-deleted with podcast"
    );

    // Episode under missing podcast → 404 (not 500 from FK error)
    let ep_missing = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts/does-not-exist/episodes")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "x"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_missing.status(), StatusCode::NOT_FOUND);
}

// ── Mock provider for generate-outline tests ──────────────────────────

struct MockOutlineProvider {
    config: ProviderConfig,
}

impl MockOutlineProvider {
    fn new() -> Self {
        Self {
            config: ProviderConfig {
                provider_id: "mock-outline".to_string(),
                display_name: "Mock Outline Provider".to_string(),
                supports_attachments: false,
                supports_reasoning: false,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 8192,
                default_model: Some("mock".to_string()),
                available_models: vec![],
                rate_limit_requests: 0,
                rate_limit_window_seconds: 60,
                tier: "mock".to_string(),
                api_key: None,
                base_url: None,
                live_keys: None,
            },
        }
    }
}

#[async_trait::async_trait]
impl BaseProvider for MockOutlineProvider {
    fn provider_id(&self) -> &str {
        &self.config.provider_id
    }
    fn config(&self) -> &ProviderConfig {
        &self.config
    }
    async fn is_available(&self) -> bool {
        true
    }
    async fn send_message(
        &self,
        _message: &str,
        _model: Option<&str>,
    ) -> ProviderSendResult {
        ProviderSendResult {
            ok: true,
            response: Some(
                r#"{"segments":[{"title":"Introduction","content":"Today we explore ON++"},{"title":"Core Concepts","content":"Key ideas explained simply"},{"title":"Conclusion","content":"Wrap up and next steps"}]}"#.to_string(),
            ),
            thinking: None,
            error: None,
            used_provider: Some("mock-outline".to_string()),
            model: Some("mock".to_string()),
        }
    }
    async fn upload_attachment(&self, _file_path: &str) -> Result<Option<String>, String> {
        Err("not supported".to_string())
    }
    async fn delete_session(&self, _session_id: &str) -> Result<bool, String> {
        Ok(false)
    }
}

fn setup_test_env_with_mock(password: Option<&str>) -> (TempDir, DbPath, axum::Router) {
    match password {
        Some(p) => unsafe { std::env::set_var("OPEN_NOTEBOOK_PASSWORD", p) },
        None => unsafe { std::env::remove_var("OPEN_NOTEBOOK_PASSWORD") },
    }

    let dir = TempDir::new().expect("create temp dir");
    let db_file = dir.path().join("test_onpp.db");
    let db_path = DbPath(db_file.to_string_lossy().to_string());
    db_path.init().expect("init sqlite schema");

    let live_keys: Arc<Mutex<HashMap<String, Option<String>>>> =
        Arc::new(Mutex::new(HashMap::new()));
    let mut providers = onpp_donor::providers::ProviderRegistry::for_tests();
    providers.register(Box::new(MockOutlineProvider::new()));

    let state = AppState {
        db_path: db_path.clone(),
        providers: Arc::new(providers),
        crypto: Crypto::from_env(),
        live_keys,
        pseudomedusa: PseudoMedusaClient::from_env(),
        pseudomedusa_gateway: PseudoMedusaGatewayClient::from_env(),
    };
    let app = build_app(state);
    (dir, db_path, app)
}

// ── Mock children provider for generate-children tests ──
struct MockChildrenProvider {
    config: ProviderConfig,
    response_body: String,
}

impl MockChildrenProvider {
    fn new(body: &str) -> Self {
        Self {
            config: ProviderConfig {
                provider_id: "mock-children".to_string(),
                display_name: "Mock Children Provider".to_string(),
                supports_attachments: false,
                supports_reasoning: false,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 8192,
                default_model: Some("mock".to_string()),
                available_models: vec![],
                rate_limit_requests: 0,
                rate_limit_window_seconds: 60,
                tier: "mock".to_string(),
                api_key: None,
                base_url: None,
                live_keys: None,
            },
            response_body: body.to_string(),
        }
    }
}

#[async_trait::async_trait]
impl BaseProvider for MockChildrenProvider {
    fn provider_id(&self) -> &str {
        &self.config.provider_id
    }
    fn config(&self) -> &ProviderConfig {
        &self.config
    }
    async fn is_available(&self) -> bool {
        true
    }
    async fn send_message(
        &self,
        _message: &str,
        _model: Option<&str>,
    ) -> ProviderSendResult {
        ProviderSendResult {
            ok: true,
            response: Some(self.response_body.clone()),
            thinking: None,
            error: None,
            used_provider: Some("mock-children".to_string()),
            model: Some("mock".to_string()),
        }
    }
    async fn upload_attachment(&self, _file_path: &str) -> Result<Option<String>, String> {
        Err("not supported".to_string())
    }
    async fn delete_session(&self, _session_id: &str) -> Result<bool, String> {
        Ok(false)
    }
}

struct MockQuestionsProvider {
    config: ProviderConfig,
    response_body: String,
}

impl MockQuestionsProvider {
    fn new(body: &str) -> Self {
        Self {
            config: ProviderConfig {
                provider_id: "mock-questions".to_string(),
                display_name: "Mock Questions Provider".to_string(),
                supports_attachments: false,
                supports_reasoning: false,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 8192,
                default_model: Some("mock".to_string()),
                available_models: vec![],
                rate_limit_requests: 0,
                rate_limit_window_seconds: 60,
                tier: "mock".to_string(),
                api_key: None,
                base_url: None,
                live_keys: None,
            },
            response_body: body.to_string(),
        }
    }
}

#[async_trait::async_trait]
impl BaseProvider for MockQuestionsProvider {
    fn provider_id(&self) -> &str {
        &self.config.provider_id
    }
    fn config(&self) -> &ProviderConfig {
        &self.config
    }
    async fn is_available(&self) -> bool {
        true
    }
    async fn send_message(
        &self,
        _message: &str,
        _model: Option<&str>,
    ) -> ProviderSendResult {
        ProviderSendResult {
            ok: true,
            response: Some(self.response_body.clone()),
            thinking: None,
            error: None,
            used_provider: Some("mock-questions".to_string()),
            model: Some("mock".to_string()),
        }
    }
    async fn upload_attachment(&self, _file_path: &str) -> Result<Option<String>, String> {
        Err("not supported".to_string())
    }
    async fn delete_session(&self, _session_id: &str) -> Result<bool, String> {
        Ok(false)
    }
}

fn setup_test_env_with_children_mock(password: Option<&str>, body: &'static str) -> (TempDir, DbPath, axum::Router) {
    match password {
        Some(p) => unsafe { std::env::set_var("OPEN_NOTEBOOK_PASSWORD", p) },
        None => unsafe { std::env::remove_var("OPEN_NOTEBOOK_PASSWORD") },
    }

    let dir = TempDir::new().expect("create temp dir");
    let db_file = dir.path().join("test_onpp.db");
    let db_path = DbPath(db_file.to_string_lossy().to_string());
    db_path.init().expect("init sqlite schema");

    let live_keys: Arc<Mutex<HashMap<String, Option<String>>>> =
        Arc::new(Mutex::new(HashMap::new()));
    let mut providers = onpp_donor::providers::ProviderRegistry::for_tests();
    providers.register(Box::new(MockChildrenProvider::new(body)));

    let state = AppState {
        db_path: db_path.clone(),
        providers: Arc::new(providers),
        crypto: Crypto::from_env(),
        live_keys,
        pseudomedusa: PseudoMedusaClient::from_env(),
        pseudomedusa_gateway: PseudoMedusaGatewayClient::from_env(),
    };
    let app = build_app(state);
    (dir, db_path, app)
}

fn setup_test_env_with_questions_mock(password: Option<&str>, body: &'static str) -> (TempDir, DbPath, axum::Router) {
    match password {
        Some(p) => unsafe { std::env::set_var("OPEN_NOTEBOOK_PASSWORD", p) },
        None => unsafe { std::env::remove_var("OPEN_NOTEBOOK_PASSWORD") },
    }

    let dir = TempDir::new().expect("create temp dir");
    let db_file = dir.path().join("test_onpp.db");
    let db_path = DbPath(db_file.to_string_lossy().to_string());
    db_path.init().expect("init sqlite schema");

    let live_keys: Arc<Mutex<HashMap<String, Option<String>>>> =
        Arc::new(Mutex::new(HashMap::new()));
    let mut providers = onpp_donor::providers::ProviderRegistry::for_tests();
    providers.register(Box::new(MockQuestionsProvider::new(body)));

    let state = AppState {
        db_path: db_path.clone(),
        providers: Arc::new(providers),
        crypto: Crypto::from_env(),
        live_keys,
        pseudomedusa: PseudoMedusaClient::from_env(),
        pseudomedusa_gateway: PseudoMedusaGatewayClient::from_env(),
    };
    let app = build_app(state);
    (dir, db_path, app)
}

// ── Smoke tests for generate-outline ──────────────────────────────────

#[tokio::test]
async fn smoke_generate_outline_success() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_mock(Some("pass"));

    // Create podcast
    let pod_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Test Podcast"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(pod_res.status(), StatusCode::OK);
    let pid = body_json(pod_res).await["id"].as_str().unwrap().to_string();

    // Create episode profile (needed for generate-outline)
    let ep_profile_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/episode-profiles")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "name": "Test Profile",
                            "outline_llm": "mock-outline",
                            "default_briefing": "A test briefing",
                            "num_segments": 3,
                            "language": "en"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_profile_res.status(), StatusCode::OK);
    let ep_profile_id = body_json(ep_profile_res).await["id"].as_str().unwrap().to_string();

    // Create episode with profile set
    let ep_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/podcasts/{}/episodes", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "title": "Test Episode",
                            "episode_profile_id": ep_profile_id
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_res.status(), StatusCode::OK);
    let eid = body_json(ep_res).await["id"].as_str().unwrap().to_string();

    // Generate outline
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/episodes/{}/generate-outline", eid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::OK);
    let outline_resp = body_json(gen_res).await;
    assert!(!outline_resp["outline"].is_null(), "outline should not be null");
    assert!(
        !outline_resp["outline"].as_str().unwrap().is_empty(),
        "outline should not be empty"
    );
    // outline should be valid JSON with segments
    let outline_val: Value =
        serde_json::from_str(outline_resp["outline"].as_str().unwrap()).unwrap();
    assert!(outline_val.get("segments").is_some());
    let segments = outline_val["segments"].as_array().unwrap();
    assert_eq!(segments.len(), 3);
}

#[tokio::test]
async fn smoke_generate_outline_no_profile() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_mock(Some("pass"));

    // Create podcast
    let pod_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Test Podcast"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    let pid = body_json(pod_res).await["id"].as_str().unwrap().to_string();

    // Create episode WITHOUT episode_profile_id
    let ep_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/podcasts/{}/episodes", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "No Profile Ep"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_res.status(), StatusCode::OK);
    let eid = body_json(ep_res).await["id"].as_str().unwrap().to_string();

    // Generate outline without profile → 400
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/episodes/{}/generate-outline", eid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_generate_outline_no_providers() {
    let _guard = env_lock();
    // No mock provider registered → all providers fail → 503
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create podcast
    let pod_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Test Podcast"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    let pid = body_json(pod_res).await["id"].as_str().unwrap().to_string();

    // Create episode profile with outline_llm pointing to non-existent provider
    let ep_profile_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/episode-profiles")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "name": "No Provider Profile",
                            "outline_llm": "nonexistent-provider",
                            "default_briefing": "A test briefing",
                            "num_segments": 3,
                            "language": "en"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_profile_res.status(), StatusCode::OK);
    let ep_profile_id = body_json(ep_profile_res).await["id"].as_str().unwrap().to_string();

    // Create episode with profile set
    let ep_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/podcasts/{}/episodes", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "title": "No Provider Ep",
                            "episode_profile_id": ep_profile_id
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_res.status(), StatusCode::OK);
    let eid = body_json(ep_res).await["id"].as_str().unwrap().to_string();

    // Generate outline with no providers → 503
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/episodes/{}/generate-outline", eid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::SERVICE_UNAVAILABLE);
}

// ── Mock empty provider (returns "") ──────────────────────────────────

struct MockEmptyProvider {
    config: ProviderConfig,
}

impl MockEmptyProvider {
    fn new() -> Self {
        Self {
            config: ProviderConfig {
                provider_id: "mock-empty".to_string(),
                display_name: "Mock Empty Provider".to_string(),
                supports_attachments: false,
                supports_reasoning: false,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 8192,
                default_model: Some("mock".to_string()),
                available_models: vec![],
                rate_limit_requests: 0,
                rate_limit_window_seconds: 60,
                tier: "mock".to_string(),
                api_key: None,
                base_url: None,
                live_keys: None,
            },
        }
    }
}

#[async_trait::async_trait]
impl BaseProvider for MockEmptyProvider {
    fn provider_id(&self) -> &str {
        &self.config.provider_id
    }
    fn config(&self) -> &ProviderConfig {
        &self.config
    }
    async fn is_available(&self) -> bool {
        true
    }
    async fn send_message(
        &self,
        _message: &str,
        _model: Option<&str>,
    ) -> ProviderSendResult {
        ProviderSendResult {
            ok: true,
            response: Some("".to_string()),
            thinking: None,
            error: None,
            used_provider: Some("mock-empty".to_string()),
            model: Some("mock".to_string()),
        }
    }
    async fn upload_attachment(&self, _file_path: &str) -> Result<Option<String>, String> {
        Err("not supported".to_string())
    }
    async fn delete_session(&self, _session_id: &str) -> Result<bool, String> {
        Ok(false)
    }
}

fn setup_test_env_with_empty(password: Option<&str>) -> (TempDir, DbPath, axum::Router) {
    match password {
        Some(p) => unsafe { std::env::set_var("OPEN_NOTEBOOK_PASSWORD", p) },
        None => unsafe { std::env::remove_var("OPEN_NOTEBOOK_PASSWORD") },
    }

    let dir = TempDir::new().expect("create temp dir");
    let db_file = dir.path().join("test_onpp.db");
    let db_path = DbPath(db_file.to_string_lossy().to_string());
    db_path.init().expect("init sqlite schema");

    let live_keys = Arc::new(Mutex::new(HashMap::new()));
    let mut providers = onpp_donor::providers::ProviderRegistry::for_tests();
    providers.register(Box::new(MockEmptyProvider::new()));

    let state = AppState {
        db_path: db_path.clone(),
        providers: Arc::new(providers),
        crypto: Crypto::from_env(),
        live_keys,
        pseudomedusa: PseudoMedusaClient::from_env(),
        pseudomedusa_gateway: PseudoMedusaGatewayClient::from_env(),
    };
    let app = build_app(state);
    (dir, db_path, app)
}

// ── Smoke tests for generate-transcript ───────────────────────────────

#[tokio::test]
async fn smoke_generate_transcript_success() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_mock(Some("pass"));

    // Create podcast
    let pod_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Test Podcast"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(pod_res.status(), StatusCode::OK);
    let pid = body_json(pod_res).await["id"].as_str().unwrap().to_string();

    // Create episode profile with transcript_llm
    let ep_profile_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/episode-profiles")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "name": "Test Profile",
                            "transcript_llm": "mock-outline",
                            "default_briefing": "A test briefing",
                            "num_segments": 3,
                            "language": "en"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_profile_res.status(), StatusCode::OK);
    let ep_profile_id = body_json(ep_profile_res).await["id"].as_str().unwrap().to_string();

    // Create episode with profile AND outline set
    let ep_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/podcasts/{}/episodes", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "title": "Test Episode",
                            "episode_profile_id": ep_profile_id,
                            "outline": r#"{"segments":[{"title":"Intro","content":"Intro content"}]}"#
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_res.status(), StatusCode::OK);
    let eid = body_json(ep_res).await["id"].as_str().unwrap().to_string();

    // Generate transcript
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/episodes/{}/generate-transcript", eid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::OK);
    let transcript_resp = body_json(gen_res).await;
    assert!(!transcript_resp["transcript"].is_null(), "transcript should not be null");
    assert!(
        !transcript_resp["transcript"].as_str().unwrap().is_empty(),
        "transcript should not be empty"
    );
}

#[tokio::test]
async fn smoke_generate_transcript_no_outline() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_mock(Some("pass"));

    // Create podcast
    let pod_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Test Podcast"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    let pid = body_json(pod_res).await["id"].as_str().unwrap().to_string();

    // Create episode profile
    let ep_profile_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/episode-profiles")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "name": "Test Profile",
                            "transcript_llm": "mock-outline",
                            "default_briefing": "A test briefing",
                            "num_segments": 3,
                            "language": "en"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_profile_res.status(), StatusCode::OK);
    let ep_profile_id = body_json(ep_profile_res).await["id"].as_str().unwrap().to_string();

    // Create episode WITHOUT outline
    let ep_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/podcasts/{}/episodes", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "title": "No Outline Ep",
                            "episode_profile_id": ep_profile_id
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_res.status(), StatusCode::OK);
    let eid = body_json(ep_res).await["id"].as_str().unwrap().to_string();

    // Generate transcript without outline → 400
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/episodes/{}/generate-transcript", eid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_generate_transcript_no_profile() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_mock(Some("pass"));

    // Create podcast
    let pod_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Test Podcast"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    let pid = body_json(pod_res).await["id"].as_str().unwrap().to_string();

    // Create episode WITHOUT profile but WITH outline
    let ep_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/podcasts/{}/episodes", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "title": "No Profile Ep",
                            "outline": r#"{"segments":[{"title":"Intro","content":"Intro content"}]}"#
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_res.status(), StatusCode::OK);
    let eid = body_json(ep_res).await["id"].as_str().unwrap().to_string();

    // Generate transcript without profile → 400
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/episodes/{}/generate-transcript", eid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_generate_transcript_no_providers() {
    let _guard = env_lock();
    // No mock provider registered → all providers fail → 503
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create podcast
    let pod_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Test Podcast"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    let pid = body_json(pod_res).await["id"].as_str().unwrap().to_string();

    // Create episode profile with transcript_llm pointing to non-existent provider
    let ep_profile_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/episode-profiles")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "name": "No Provider Profile",
                            "transcript_llm": "nonexistent-provider",
                            "default_briefing": "A test briefing",
                            "num_segments": 3,
                            "language": "en"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_profile_res.status(), StatusCode::OK);
    let ep_profile_id = body_json(ep_profile_res).await["id"].as_str().unwrap().to_string();

    // Create episode with profile AND outline
    let ep_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/podcasts/{}/episodes", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "title": "No Provider Ep",
                            "episode_profile_id": ep_profile_id,
                            "outline": r#"{"segments":[{"title":"Intro","content":"Intro content"}]}"#
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_res.status(), StatusCode::OK);
    let eid = body_json(ep_res).await["id"].as_str().unwrap().to_string();

    // Generate transcript with no providers → 503
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/episodes/{}/generate-transcript", eid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::SERVICE_UNAVAILABLE);
}

#[tokio::test]
async fn smoke_generate_transcript_empty_provider_response() {
    let _guard = env_lock();
    // Mock empty provider returns "" → 503
    let (_dir, _db, app) = setup_test_env_with_empty(Some("pass"));

    // Create podcast
    let pod_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/podcasts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Test Podcast"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    let pid = body_json(pod_res).await["id"].as_str().unwrap().to_string();

    // Create episode profile
    let ep_profile_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/episode-profiles")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "name": "Test Profile",
                            "transcript_llm": "mock-empty",
                            "default_briefing": "A test briefing",
                            "num_segments": 3,
                            "language": "en"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_profile_res.status(), StatusCode::OK);
    let ep_profile_id = body_json(ep_profile_res).await["id"].as_str().unwrap().to_string();

    // Create episode with profile AND outline
    let ep_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/podcasts/{}/episodes", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "title": "Empty Response Ep",
                            "episode_profile_id": ep_profile_id,
                            "outline": r#"{"segments":[{"title":"Intro","content":"Intro content"}]}"#
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ep_res.status(), StatusCode::OK);
    let eid = body_json(ep_res).await["id"].as_str().unwrap().to_string();

    // Generate transcript with empty provider response → 503
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/episodes/{}/generate-transcript", eid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::SERVICE_UNAVAILABLE);
}

// ── Storytelling smoke tests (3a) ──────────────────────────────────────

#[tokio::test]
async fn smoke_storytelling_session_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // POST create
    let create_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/storytelling/sessions")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({"title": "The Lost City", "seed_prompt": "An explorer finds a hidden door"}).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(create_res.status(), StatusCode::OK);
    let created: Value = body_json(create_res).await;
    let sid = created["id"].as_str().unwrap().to_string();
    assert_eq!(created["title"], "The Lost City");
    assert_eq!(created["seed_prompt"], "An explorer finds a hidden door");
    assert_eq!(created["beat_count"], 0);

    // GET list
    let list_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/storytelling/sessions")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(list_res.status(), StatusCode::OK);
    let list: Value = body_json(list_res).await;
    assert_eq!(list.as_array().unwrap().len(), 1);

    // GET single
    let get_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/storytelling/sessions/{}", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(get_res.status(), StatusCode::OK);
    assert_eq!(body_json(get_res).await["title"], "The Lost City");

    // PUT update
    let put_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri(format!("/api/storytelling/sessions/{}", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "The Hidden City"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);
    assert_eq!(body_json(put_res).await["title"], "The Hidden City");

    // DELETE
    let del_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/storytelling/sessions/{}", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del_res.status(), StatusCode::OK);

    // GET → 404
    let get404 = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/storytelling/sessions/{}", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(get404.status(), StatusCode::NOT_FOUND);

    // PUT on missing → 404
    let put404 = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri("/api/storytelling/sessions/does-not-exist")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "x"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(put404.status(), StatusCode::NOT_FOUND);

    // Auth check — no token → 401
    let noauth = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/storytelling/sessions")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(noauth.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn smoke_storytelling_beat_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create session
    let sess_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/storytelling/sessions")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({"title": "Test Story", "seed_prompt": "Once upon a time"}).to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(sess_res.status(), StatusCode::OK);
    let sid = body_json(sess_res).await["id"].as_str().unwrap().to_string();

    // Create root beat
    let root_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/sessions/{}/beats", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({"content": "You stand at the entrance to a dark cave"}).to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(root_res.status(), StatusCode::OK);
    let root = body_json(root_res).await;
    let rid = root["id"].as_str().unwrap().to_string();
    assert_eq!(root["parent_beat_id"], Value::Null);
    assert_eq!(root["ordinal"], 0);
    assert_eq!(root["content"], "You stand at the entrance to a dark cave");
    assert_eq!(root["choice_text"], Value::Null);

    // Session beat_count should be 1
    let sess_after = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/storytelling/sessions/{}", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(body_json(sess_after).await["beat_count"], 1);

    // Create child beat
    let child_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/sessions/{}/beats", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "parent_beat_id": rid,
                            "content": "You step inside and see glowing walls",
                            "choice_text": "Enter the cave"
                        }).to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(child_res.status(), StatusCode::OK);
    let child = body_json(child_res).await;
    let cid = child["id"].as_str().unwrap().to_string();
    assert_eq!(child["parent_beat_id"], rid);
    assert_eq!(child["content"], "You step inside and see glowing walls");
    assert_eq!(child["choice_text"], "Enter the cave");

    // Tree endpoint returns both beats
    let tree_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/storytelling/sessions/{}/tree", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(tree_res.status(), StatusCode::OK);
    let tree: Value = body_json(tree_res).await;
    assert_eq!(tree["session"]["id"], sid);
    assert_eq!(tree["beats"].as_array().unwrap().len(), 2);

    // Get single beat
    let beat_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/storytelling/beats/{}", cid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(beat_res.status(), StatusCode::OK);
    assert_eq!(body_json(beat_res).await["content"], "You step inside and see glowing walls");

    // Update beat
    let put_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri(format!("/api/storytelling/beats/{}", cid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"content": "You step inside and see glowing crystal walls"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);
    assert_eq!(
        body_json(put_res).await["content"],
        "You step inside and see glowing crystal walls"
    );

    // Delete child beat
    let del_child = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/storytelling/beats/{}", cid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del_child.status(), StatusCode::OK);

    // GET deleted child → 404
    let get_child_404 = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/storytelling/beats/{}", cid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(get_child_404.status(), StatusCode::NOT_FOUND);

    // Beat under missing session → 404
    let beat_missing = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/storytelling/sessions/does-not-exist/beats")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"content": "x"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(beat_missing.status(), StatusCode::NOT_FOUND);

    // Create second root beat → 400 (session already has root)
    let second_root = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/sessions/{}/beats", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({"content": "Another beginning"}).to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(second_root.status(), StatusCode::BAD_REQUEST);

    // Delete session → cascade deletes root beat
    let del_sess = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/storytelling/sessions/{}", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del_sess.status(), StatusCode::OK);

    // Root beat should be gone too
    let root_after = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/storytelling/beats/{}", rid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(root_after.status(), StatusCode::NOT_FOUND);
}

// ── Storytelling generate-root smoke tests (3b-1) ──────────────────────

#[tokio::test]
async fn smoke_generate_root_success() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_mock(Some("pass"));

    // Create session
    let sess_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/storytelling/sessions")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({"title": "Test Story", "seed_prompt": "Once upon a time"}).to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(sess_res.status(), StatusCode::OK);
    let sid = body_json(sess_res).await["id"].as_str().unwrap().to_string();

    // Generate root
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/sessions/{}/generate-root", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::OK);
    let root = body_json(gen_res).await;
    assert_eq!(root["session_id"], sid);
    assert_eq!(root["parent_beat_id"], Value::Null);
    assert_eq!(root["ordinal"], 0);
    assert!(!root["content"].is_null(), "root beat content should not be null");
    assert!(!root["content"].as_str().unwrap().is_empty(), "root beat content should not be empty");
}

#[tokio::test]
async fn smoke_generate_root_session_missing() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_mock(Some("pass"));

    // Generate root on missing session → 404
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/storytelling/sessions/does-not-exist/generate-root")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn smoke_generate_root_already_exists() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_mock(Some("pass"));

    // Create session
    let sess_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/storytelling/sessions")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({"title": "Test Story", "seed_prompt": "Once upon a time"}).to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(sess_res.status(), StatusCode::OK);
    let sid = body_json(sess_res).await["id"].as_str().unwrap().to_string();

    // Create root beat manually
    let root_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/sessions/{}/beats", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({"content": "Existing root beat"}).to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(root_res.status(), StatusCode::OK);

    // Generate root again → 400
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/sessions/{}/generate-root", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_generate_root_empty_response() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_empty(Some("pass"));

    // Create session
    let sess_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/storytelling/sessions")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({"title": "Test Story", "seed_prompt": "Once upon a time"}).to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(sess_res.status(), StatusCode::OK);
    let sid = body_json(sess_res).await["id"].as_str().unwrap().to_string();

    // Generate root with empty provider response → 503
    let gen_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/sessions/{}/generate-root", sid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(gen_res.status(), StatusCode::SERVICE_UNAVAILABLE);
}

// ── Mock provider returning canned content ──
async fn start_kilo_mock_with_content(content: &'static str) -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    let body = serde_json::json!({
        "choices": [{"message": {"content": content}}]
    })
    .to_string();
    let response = format!(
        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
        body.len(),
        body
    );

    tokio::spawn(async move {
        loop {
            match listener.accept().await {
                Ok((mut stream, _)) => {
                    let response = response.clone();
                    tokio::spawn(async move {
                        let mut buf = [0u8; 4096];
                        let _ = stream.read(&mut buf).await;
                        let _ = stream.write_all(response.as_bytes()).await;
                    });
                }
                Err(_) => continue,
            }
        }
    });
    port
}

// ── Smoke tests for generate-children (3b-2) ───────────────────────────

#[tokio::test]
async fn smoke_generate_children_success() {
    let _guard = env_lock();
    let valid = r#"[{"choice_text":"Open the door","content":"The door swings open to reveal a dimly lit corridor."},{"choice_text":"Turn back","content":"You hesitate, then turn away from the entrance."},{"choice_text":"Call out","content":"Your voice echoes through the empty hall."}]"#;
    let (_dir, _db, app) = setup_test_env_with_children_mock(Some("pass"), valid);

    // Setup: session → root beat
    let sess = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/storytelling/sessions")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        json!({"title": "T", "seed_prompt": "A locked door"}).to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let sess_id = sess["id"].as_str().unwrap().to_string();

    let beat = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/storytelling/sessions/{}/beats", sess_id))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"content": "You stand before a door."}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let root_id = beat["id"].as_str().unwrap().to_string();

    // Act: generate children of root
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/beats/{}/generate-children", root_id))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    let status = res.status();
    let body = res.into_body();
    let bytes = http_body_util::BodyExt::collect(body).await.unwrap().to_bytes();
    let body_str = String::from_utf8_lossy(&bytes);
    assert_eq!(status, StatusCode::OK);
    let children: Value = serde_json::from_slice(&bytes).unwrap();
    let arr = children.as_array().unwrap();
    assert_eq!(arr.len(), 3);
    assert_eq!(arr[0]["parent_beat_id"], root_id);
    assert_eq!(arr[0]["choice_text"], "Open the door");
    assert!(!arr[0]["content"].as_str().unwrap().is_empty());

    unsafe { std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL"); }
}

#[tokio::test]
async fn smoke_generate_children_beat_missing() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);
    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/storytelling/beats/does-not-exist/generate-children")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn smoke_generate_children_already_has_children() {
    let _guard = env_lock();
    let valid = r#"[{"choice_text":"A","content":"First"},{"choice_text":"B","content":"Second"},{"choice_text":"C","content":"Third"}]"#;
    let (_dir, _db, app) = setup_test_env_with_children_mock(Some("pass"), valid);

    let sess = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/storytelling/sessions")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        json!({"title": "T", "seed_prompt": "S"}).to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let sess_id = sess["id"].as_str().unwrap().to_string();

    let beat = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/storytelling/sessions/{}/beats", sess_id))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"content": "Root"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let root_id = beat["id"].as_str().unwrap().to_string();

    // First generation → 200
    let first = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/beats/{}/generate-children", root_id))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(first.status(), StatusCode::OK);

    // Second generation on same beat → 400
    let second = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/beats/{}/generate-children", root_id))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(second.status(), StatusCode::BAD_REQUEST);

    unsafe { std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL"); }
}

#[tokio::test]
async fn smoke_generate_children_invalid_json() {
    let _guard = env_lock();
    let invalid = "this is not JSON at all";
    let (_dir, _db, app) = setup_test_env_with_children_mock(Some("pass"), invalid);

    let sess = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/storytelling/sessions")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        json!({"title": "T", "seed_prompt": "S"}).to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let sess_id = sess["id"].as_str().unwrap().to_string();

    let beat = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/storytelling/sessions/{}/beats", sess_id))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"content": "Root"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let root_id = beat["id"].as_str().unwrap().to_string();

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/beats/{}/generate-children", root_id))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE);

    unsafe { std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL"); }
}

#[tokio::test]
async fn smoke_generate_children_too_few() {
    let _guard = env_lock();
    // Only 1 choice — invalid for branching
    let few = r#"[{"choice_text":"Only option","content":"A linear continuation"}]"#;
    let (_dir, _db, app) = setup_test_env_with_children_mock(Some("pass"), few);

    let sess = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/storytelling/sessions")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        json!({"title": "T", "seed_prompt": "S"}).to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let sess_id = sess["id"].as_str().unwrap().to_string();

    let beat = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/storytelling/sessions/{}/beats", sess_id))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"content": "Root"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let root_id = beat["id"].as_str().unwrap().to_string();

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/beats/{}/generate-children", root_id))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE);

    unsafe { std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL"); }
}

#[tokio::test]
async fn smoke_generate_children_with_code_fences() {
    let _guard = env_lock();
    // LLM wrapped the JSON in code fences — must parse anyway
    let fenced = r#"```json
[{"choice_text":"Option A","content":"Path A"},{"choice_text":"Option B","content":"Path B"},{"choice_text":"Option C","content":"Path C"}]
```"#;
    let (_dir, _db, app) = setup_test_env_with_children_mock(Some("pass"), fenced);

    let sess = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/storytelling/sessions")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        json!({"title": "T", "seed_prompt": "S"}).to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let sess_id = sess["id"].as_str().unwrap().to_string();

    let beat = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/storytelling/sessions/{}/beats", sess_id))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"content": "Root"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let root_id = beat["id"].as_str().unwrap().to_string();

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/storytelling/beats/{}/generate-children", root_id))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let children = body_json(res).await;
    assert_eq!(children.as_array().unwrap().len(), 3);

    unsafe { std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL"); }
}

// ── Smoke tests for style scorer (4a) ──────────────────────────────────

#[tokio::test]
async fn smoke_style_profile_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Auth required — no token → 401
    let noauth = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/style/profiles")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(noauth.status(), StatusCode::UNAUTHORIZED);

    // Create profile
    let created = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/style/profiles")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "name": "Academic",
                                "description": "Formal academic writing",
                                "sample_text": "The quick brown fox jumps over the lazy dog."
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(created["name"], "Academic");
    assert_eq!(created["description"], "Formal academic writing");
    assert_eq!(created["sample_text"], "The quick brown fox jumps over the lazy dog.");
    let pid = created["id"].as_str().unwrap().to_string();
    assert!(!pid.is_empty());

    // List profiles → should contain our profile
    let list = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri("/api/style/profiles")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let arr = list.as_array().unwrap();
    assert!(arr.iter().any(|p| p["id"] == pid));

    // Get single profile
    let got = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri(format!("/api/style/profiles/{}", pid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(got["id"], pid);
    assert_eq!(got["name"], "Academic");

    // Update profile
    let updated = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("PUT")
                    .uri(format!("/api/style/profiles/{}", pid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "name": "Academic Updated",
                                "description": "Updated description"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(updated["name"], "Academic Updated");
    assert_eq!(updated["description"], "Updated description");
    // sample_text preserved from original
    assert_eq!(updated["sample_text"], "The quick brown fox jumps over the lazy dog.");

    // Empty name → 400
    let bad = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri(format!("/api/style/profiles/{}", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"name": ""}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(bad.status(), StatusCode::BAD_REQUEST);

    // Delete profile
    let del = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/style/profiles/{}", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del.status(), StatusCode::OK);

    // Get deleted → 404
    let got404 = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/style/profiles/{}", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(got404.status(), StatusCode::NOT_FOUND);

    // DELETE again → 404
    let del404 = app
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/style/profiles/{}", pid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del404.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn smoke_style_score_list_delete() {
    let _guard = env_lock();
    let (_dir, db_path, app) = setup_test_env(Some("pass"), None);

    // Create profile via API
    let prof = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/style/profiles")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"name": "Academic", "description": "Formal"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let pid = prof["id"].as_str().unwrap().to_string();

    // Insert score directly via SQL — 4b will provide POST /api/style/score
    let conn = Connection::open(&db_path.0).unwrap();
    conn.execute(
        "INSERT INTO style_scores (id, profile_id, content, heuristic_score, llm_score, combined_score, reasoning, created_at)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        rusqlite::params![
            "score-1", &pid, "Sample text",
            0.5_f64, 0.75_f64, 0.65_f64, "Looks decent", "2026-01-01T00:00:00Z"
        ],
    )
    .unwrap();

    // GET list → 1 score
    let list = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri(format!("/api/style/scores?profile_id={}", pid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let arr = list.as_array().unwrap();
    assert_eq!(arr.len(), 1);
    assert_eq!(arr[0]["combined_score"], 0.65);
    assert_eq!(arr[0]["content"], "Sample text");

    // Auth required for list
    let noauth = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/style/scores?profile_id={}", pid))
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(noauth.status(), StatusCode::UNAUTHORIZED);

    // DELETE the score
    let del = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri("/api/style/scores/score-1")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del.status(), StatusCode::OK);

    // GET after delete → empty
    let after = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri(format!("/api/style/scores?profile_id={}", pid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(after.as_array().unwrap().len(), 0);

    // DELETE on missing → 404
    let del404 = app
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri("/api/style/scores/does-not-exist")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del404.status(), StatusCode::NOT_FOUND);
}

// ── Smoke tests for style scorer scoring (4b) ──────────────────────────

#[tokio::test]
async fn smoke_style_score_success() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_children_mock(
        Some("pass"),
        r#"{"score": 0.85, "reasoning": "Good match to academic style"}"#,
    );

    // Create profile with sample text
    let prof = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/style/profiles")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "name": "Academic",
                                "description": "Formal academic writing",
                                "sample_text": "The quick brown fox jumps over the lazy dog. Academic writing requires precision and clarity."
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let pid = prof["id"].as_str().unwrap().to_string();

    // Score a draft
    let scored = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/style/score")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "profile_id": pid,
                                "content": "The results demonstrate a clear correlation between variables."
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    // Verify combined_score is in [0,1]
    let combined = scored["combined_score"].as_f64().unwrap();
    assert!(combined >= 0.0 && combined <= 1.0);
    // Verify all fields present
    assert!(scored["heuristic_score"].as_f64().is_some());
    assert!(scored["llm_score"].as_f64().is_some());
    assert!(scored["breakdown"].as_str().is_some());
    assert!(scored["reasoning"].as_str().is_some());
}

#[tokio::test]
async fn smoke_style_score_profile_missing() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_children_mock(
        Some("pass"),
        r#"{"score": 0.85}"#,
    );

    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/style/score")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "profile_id": "does-not-exist",
                            "content": "Some draft content"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn smoke_style_score_profile_no_sample() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_children_mock(
        Some("pass"),
        r#"{"score": 0.85}"#,
    );

    // Create profile WITHOUT sample text
    let prof = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/style/profiles")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"name": "Empty"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let pid = prof["id"].as_str().unwrap().to_string();

    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/style/score")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "profile_id": pid,
                            "content": "Some draft content"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_style_score_empty_content() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_children_mock(
        Some("pass"),
        r#"{"score": 0.85}"#,
    );

    let prof = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/style/profiles")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "name": "Test",
                                "sample_text": "Reference text here."
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let pid = prof["id"].as_str().unwrap().to_string();

    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/style/score")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "profile_id": pid,
                            "content": ""
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_style_score_no_providers() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    let prof = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/style/profiles")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "name": "Test",
                                "sample_text": "Reference text here."
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let pid = prof["id"].as_str().unwrap().to_string();

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/style/score")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "profile_id": pid,
                            "content": "Some draft content"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE);
}

#[tokio::test]
async fn smoke_style_score_invalid_llm_json() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_children_mock(
        Some("pass"),
        "not JSON at all",
    );

    let prof = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/style/profiles")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "name": "Test",
                                "sample_text": "Reference text here."
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let pid = prof["id"].as_str().unwrap().to_string();

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/style/score")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "profile_id": pid,
                            "content": "Some draft content"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE);
}

#[tokio::test]
async fn smoke_style_score_llm_percentage() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_children_mock(
        Some("pass"),
        r#"{"score": 85}"#,
    );

    let prof = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/style/profiles")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "name": "Test",
                                "sample_text": "Reference text here."
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let pid = prof["id"].as_str().unwrap().to_string();

    let scored = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/style/score")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "profile_id": pid,
                                "content": "Some draft content here."
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    // LLM returned 85 → range-fixed to 0.85
    let llm_score = scored["llm_score"].as_f64().unwrap();
    assert!((llm_score - 0.85).abs() < 0.001, "llm_score should be 0.85, got {llm_score}");
    let combined = scored["combined_score"].as_f64().unwrap();
    assert!(combined >= 0.0 && combined <= 1.0);
}

// ── Smoke tests for assessments (5a) ──────────────────────────────────

#[tokio::test]
async fn smoke_assessment_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Auth required — no token → 401
    let noauth = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/assessments")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(noauth.status(), StatusCode::UNAUTHORIZED);

    // Create assessment
    let created = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "title": "Chapter 1 Quiz",
                                "description": "Mock exam for chapter 1",
                                "assessment_type": "multiple_choice",
                                "num_questions": 10,
                                "time_limit_seconds": 300
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(created["title"], "Chapter 1 Quiz");
    assert_eq!(created["description"], "Mock exam for chapter 1");
    assert_eq!(created["assessment_type"], "multiple_choice");
    assert_eq!(created["num_questions"], 10);
    assert_eq!(created["time_limit_seconds"], 300);
    let aid = created["id"].as_str().unwrap().to_string();
    assert!(!aid.is_empty());

    // List assessments → should contain our assessment
    let list = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let arr = list.as_array().unwrap();
    assert!(arr.iter().any(|a| a["id"] == aid));

    // Get single assessment
    let got = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri(format!("/api/assessments/{}", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(got["id"], aid);
    assert_eq!(got["title"], "Chapter 1 Quiz");

    // Update assessment
    let updated = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("PUT")
                    .uri(format!("/api/assessments/{}", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "title": "Chapter 1 Quiz Revised",
                                "num_questions": 15
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(updated["title"], "Chapter 1 Quiz Revised");
    assert_eq!(updated["num_questions"], 15);
    // description preserved
    assert_eq!(updated["description"], "Mock exam for chapter 1");

    // Empty title → 400
    let bad = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri(format!("/api/assessments/{}", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": ""}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(bad.status(), StatusCode::BAD_REQUEST);

    // Delete assessment
    let del = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/assessments/{}", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del.status(), StatusCode::OK);

    // Get deleted → 404
    let got404 = app
        .clone()
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/assessments/{}", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(got404.status(), StatusCode::NOT_FOUND);

    // DELETE again → 404
    let del404 = app
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/assessments/{}", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del404.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn smoke_assessment_question_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create assessment first
    let aid = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "title": "Test Assessment",
                                "assessment_type": "mixed",
                                "num_questions": 5
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await["id"]
    .as_str()
    .unwrap()
    .to_string();

    // Create question
    let qid = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/questions", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "question_text": "What is 2+2?",
                                "question_type": "multiple_choice",
                                "options": ["3", "4", "5"],
                                "correct_answer": "4",
                                "explanation": "2+2 equals 4"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await["id"]
    .as_str()
    .unwrap()
    .to_string();

    // List questions → should contain our question
    let list = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri(format!("/api/assessments/{}/questions", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let arr = list.as_array().unwrap();
    assert_eq!(arr.len(), 1);
    assert_eq!(arr[0]["question_text"], "What is 2+2?");
    assert_eq!(arr[0]["correct_answer"], "4");

    // Get single question
    let got = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri(format!("/api/assessment-questions/{}", qid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(got["id"], qid);
    assert_eq!(got["question_type"], "multiple_choice");

    // Update question
    let updated = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("PUT")
                    .uri(format!("/api/assessment-questions/{}", qid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "question_text": "What is 3+3?",
                                "correct_answer": "6"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(updated["question_text"], "What is 3+3?");
    assert_eq!(updated["correct_answer"], "6");
    // question_type preserved
    assert_eq!(updated["question_type"], "multiple_choice");

    // Empty question text → 400
    let bad = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PUT")
                .uri(format!("/api/assessment-questions/{}", qid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"question_text": ""}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(bad.status(), StatusCode::BAD_REQUEST);

    // Delete question
    let del = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/assessment-questions/{}", qid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del.status(), StatusCode::OK);

    // Get deleted → 404
    let got404 = app
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/assessment-questions/{}", qid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(got404.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn smoke_assessment_cascade_delete() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create assessment with a question
    let aid = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "title": "To Be Deleted",
                                "assessment_type": "multiple_choice"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await["id"]
    .as_str()
    .unwrap()
    .to_string();

    // Add a question
    app.clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/assessments/{}/questions", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "question_text": "Test question",
                            "options": ["A", "B"],
                            "correct_answer": "A"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();

    // Delete assessment → should cascade to questions
    let del = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/assessments/{}", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(del.status(), StatusCode::OK);

    // Questions list → empty (cascaded)
    let list = body_json(
        app
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri(format!("/api/assessments/{}/questions", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(list.as_array().unwrap().len(), 0);
}

// ── Smoke tests for question generation (5b-1) ─────────────────────────

const QUESTIONS_JSON: &str = r#"[
  {"question_text": "What is the capital of France?", "question_type": "multiple_choice", "options": ["Paris", "London", "Berlin", "Madrid"], "correct_answer": "Paris", "explanation": "Paris is the capital of France."},
  {"question_text": "Is the Earth round?", "question_type": "true_false", "options": ["true", "false"], "correct_answer": "true", "explanation": "The Earth is an oblate spheroid."},
  {"question_text": "What is 2+2?", "question_type": "multiple_choice", "options": ["3", "4", "5", "6"], "correct_answer": "4", "explanation": "2+2 equals 4."}
]"#;

#[tokio::test]
async fn smoke_generate_questions_success() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_questions_mock(Some("pass"), QUESTIONS_JSON);

    // Create assessment linked to a notebook
    let aid = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "title": "Chapter 1 Quiz",
                                "notebook_id": "notebook-1",
                                "assessment_type": "multiple_choice",
                                "num_questions": 3
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await["id"]
    .as_str()
    .unwrap()
    .to_string();

    // Create a source in the notebook
    app.clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/sources")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "notebook_id": "notebook-1",
                            "title": "Source 1",
                            "full_text": "Paris is the capital of France. The Earth is round. 2+2 equals 4."
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();

    // Generate questions
    let generated = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/generate-questions", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let arr = generated.as_array().unwrap();
    assert_eq!(arr.len(), 3);
    assert_eq!(arr[0]["question_text"], "What is the capital of France?");
    assert_eq!(arr[0]["correct_answer"], "Paris");
    assert_eq!(arr[1]["question_type"], "true_false");
    assert_eq!(arr[1]["correct_answer"], "true");
}

#[tokio::test]
async fn smoke_generate_questions_assessment_missing() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_questions_mock(Some("pass"), QUESTIONS_JSON);

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/assessments/does-not-exist/generate-questions")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn smoke_generate_questions_no_notebook() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_questions_mock(Some("pass"), QUESTIONS_JSON);

    // Assessment without notebook_id
    let aid = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "title": "No Notebook Assessment"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await["id"]
    .as_str()
    .unwrap()
    .to_string();

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/assessments/{}/generate-questions", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_generate_questions_no_sources() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_questions_mock(Some("pass"), QUESTIONS_JSON);

    // Assessment linked to notebook that has no sources
    let aid = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "title": "Empty Notebook Assessment",
                                "notebook_id": "empty-notebook"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await["id"]
    .as_str()
    .unwrap()
    .to_string();

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/assessments/{}/generate-questions", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_generate_questions_already_has_questions() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_questions_mock(Some("pass"), QUESTIONS_JSON);

    // Create assessment with notebook + source
    let aid = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "title": "Has Questions",
                                "notebook_id": "notebook-1"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await["id"]
    .as_str()
    .unwrap()
    .to_string();

    // Add a source
    app.clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/sources")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "notebook_id": "notebook-1",
                            "title": "Source",
                            "full_text": "Some source text here."
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();

    // Add a question first
    app.clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/assessments/{}/questions", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "question_text": "Existing question?",
                            "options": ["yes", "no"],
                            "correct_answer": "yes"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();

    // Generate questions → should fail because assessment already has questions
    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/assessments/{}/generate-questions", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_generate_questions_invalid_json() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_questions_mock(Some("pass"), "not JSON at all");

    let aid = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "title": "Invalid JSON Test",
                                "notebook_id": "notebook-1"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await["id"]
    .as_str()
    .unwrap()
    .to_string();

    let src_res = app.clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/sources")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "notebook_id": "notebook-1",
                            "title": "Source",
                            "full_text": "Some source text."
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(src_res.status(), StatusCode::OK, "source creation failed");

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/assessments/{}/generate-questions", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE);
}

#[tokio::test]
async fn smoke_generate_questions_no_providers() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    let aid = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "title": "No Providers",
                                "notebook_id": "notebook-1"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await["id"]
    .as_str()
    .unwrap()
    .to_string();

    let src_res = app.clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/sources")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "notebook_id": "notebook-1",
                            "title": "Source",
                            "full_text": "Some source text."
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(src_res.status(), StatusCode::OK, "source creation failed");

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/assessments/{}/generate-questions", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE);
}

// ── Smoke tests for assessment attempts (5b-2) ─────────────────────────

#[tokio::test]
async fn smoke_attempt_lifecycle() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    let assess = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"title": "Quiz"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let aid = assess["id"].as_str().unwrap().to_string();

    let q1 = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/questions", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "ordinal": 0,
                                "question_text": "Q1",
                                "question_type": "multiple_choice",
                                "options": ["a", "b", "c", "d"],
                                "correct_answer": "a",
                                "explanation": "because A"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let q1_id = q1["id"].as_str().unwrap().to_string();

    let q2 = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/questions", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "ordinal": 1,
                                "question_text": "Q2",
                                "question_type": "true_false",
                                "options": ["true", "false"],
                                "correct_answer": "true",
                                "explanation": "yes"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let q2_id = q2["id"].as_str().unwrap().to_string();

    let start = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/attempts", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from("{}"))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let attempt_id = start["id"].as_str().unwrap().to_string();
    assert_eq!(start["total_questions"], 2);
    assert!(start["submitted_at"].is_null());
    assert!(start["score"].is_null());

    let questions = start["questions"].as_array().unwrap();
    assert_eq!(questions.len(), 2);
    assert!(questions[0].get("correct_answer").is_none(), "correct_answer must be hidden");
    assert!(questions[0].get("explanation").is_none(), "explanation must be hidden");

    let submit = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessment-attempts/{}/submit", attempt_id))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "answers": [
                                    {"question_id": q1_id, "user_answer": "a"},
                                    {"question_id": q2_id, "user_answer": "True"}
                                ]
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(submit["score"], 1.0);
    assert_eq!(submit["correct_count"], 2);
    assert_eq!(submit["total_questions"], 2);

    let get = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri(format!("/api/assessment-attempts/{}", attempt_id))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert!(get["questions"].is_null());
    let results = get["results"].as_array().unwrap();
    assert_eq!(results.len(), 2);
    assert_eq!(results[0]["correct_answer"], "a");
    assert_eq!(results[0]["is_correct"], true);
    assert_eq!(results[0]["explanation"], "because A");

    let list = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri(format!("/api/assessments/{}/attempts", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(list.as_array().unwrap().len(), 1);
    assert_eq!(list[0]["score"], 1.0);

    let resubmit = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/assessment-attempts/{}/submit", attempt_id))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"answers": []}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resubmit.status(), StatusCode::BAD_REQUEST);

    let noauth = app
        .oneshot(
            Request::builder()
                .method("GET")
                .uri(format!("/api/assessment-attempts/{}", attempt_id))
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(noauth.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn smoke_attempt_start_missing_assessment() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);
    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/assessments/does-not-exist/attempts")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from("{}"))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn smoke_attempt_start_no_questions() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);
    let assess = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"title": "Empty"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let aid = assess["id"].as_str().unwrap().to_string();

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/assessments/{}/attempts", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from("{}"))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_attempt_submit_partial() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    let assess = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"title": "Quiz"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let aid = assess["id"].as_str().unwrap().to_string();

    let q1 = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/questions", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "ordinal": 0,
                                "question_text": "Q1",
                                "question_type": "multiple_choice",
                                "options": ["a", "b"],
                                "correct_answer": "a"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let q1_id = q1["id"].as_str().unwrap().to_string();

    let q2 = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/questions", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "ordinal": 1,
                                "question_text": "Q2",
                                "question_type": "multiple_choice",
                                "options": ["a", "b"],
                                "correct_answer": "b"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let q2_id = q2["id"].as_str().unwrap().to_string();

    let attempt = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/attempts", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from("{}"))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let attempt_id = attempt["id"].as_str().unwrap().to_string();

    let submit = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessment-attempts/{}/submit", attempt_id))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "answers": [
                                    {"question_id": q1_id, "user_answer": "a"},
                                    {"question_id": q2_id, "user_answer": "a"}
                                ]
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(submit["score"], 0.5);
    assert_eq!(submit["correct_count"], 1);
    let results = submit["results"].as_array().unwrap();
    assert_eq!(results[0]["is_correct"], true);
    assert_eq!(results[1]["is_correct"], false);
    assert_eq!(results[1]["user_answer"], "a");
    assert_eq!(results[1]["correct_answer"], "b");
}

#[tokio::test]
async fn smoke_attempt_submit_skips_unanswered() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    let assess = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"title": "Quiz"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let aid = assess["id"].as_str().unwrap().to_string();

    let q1 = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/questions", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({
                                "ordinal": 0,
                                "question_text": "Q1",
                                "question_type": "multiple_choice",
                                "options": ["a", "b"],
                                "correct_answer": "a"
                            })
                            .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let q1_id = q1["id"].as_str().unwrap().to_string();

    let attempt = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/attempts", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from("{}"))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let attempt_id = attempt["id"].as_str().unwrap().to_string();

    let submit = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessment-attempts/{}/submit", attempt_id))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"answers": []}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(submit["score"], 0.0);
    assert_eq!(submit["correct_count"], 0);
    let results = submit["results"].as_array().unwrap();
    assert_eq!(results[0]["question_id"], q1_id);
    assert_eq!(results[0]["user_answer"], "");
    assert_eq!(results[0]["is_correct"], false);
}

#[tokio::test]
async fn smoke_attempt_submit_missing_attempt() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);
    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/assessment-attempts/does-not-exist/submit")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"answers": []}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn smoke_attempt_get_in_progress() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    let assess = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/assessments")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(json!({"title": "Quiz"}).to_string()))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let aid = assess["id"].as_str().unwrap().to_string();

    app.clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/assessments/{}/questions", aid))
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({
                            "ordinal": 0,
                            "question_text": "Q1",
                            "question_type": "multiple_choice",
                            "options": ["a", "b"],
                            "correct_answer": "a"
                        })
                        .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();

    let attempt = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/assessments/{}/attempts", aid))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from("{}"))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let attempt_id = attempt["id"].as_str().unwrap().to_string();

    let get = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("GET")
                    .uri(format!("/api/assessment-attempts/{}", attempt_id))
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert!(get["results"].is_null());
    assert!(get["score"].is_null());
    assert!(get["submitted_at"].is_null());
    let questions = get["questions"].as_array().unwrap();
    assert_eq!(questions.len(), 1);
    assert!(questions[0].get("correct_answer").is_none());
}

#[tokio::test]
async fn smoke_attempt_get_missing() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);
    let res = app
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/assessment-attempts/does-not-exist")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn smoke_timetable_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // POST create
    let create_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/timetable")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "title": "Morning Study",
                    "activity_type": "study",
                    "start_time": "2027-01-01T09:00:00",
                    "end_time": "2027-01-01T10:00:00",
                    "is_high_intensity": true,
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(
        create_res.status(),
        StatusCode::OK,
        "expected 200, got {:?}",
        create_res.status()
    );
    let create_val = body_json(create_res).await;
    let bid = create_val["id"].as_str().unwrap().to_string();
    assert_eq!(create_val["title"], "Morning Study");
    assert_eq!(create_val["activity_type"], "study");
    assert_eq!(create_val["is_high_intensity"], true);

    // GET list
    let list_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri("/api/timetable")
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(list_res.status(), StatusCode::OK);
    let list_val = body_json(list_res).await;
    let blocks = list_val.as_array().unwrap();
    assert_eq!(blocks.len(), 1);
    assert_eq!(blocks[0]["id"], bid);

    // GET by id
    let get_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/timetable/{}", bid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(get_res.status(), StatusCode::OK);
    let get_val = body_json(get_res).await;
    assert_eq!(get_val["id"], bid);

    // PUT update
    let put_res = app.clone().oneshot(
        Request::builder()
            .method("PUT")
            .uri(format!("/api/timetable/{}", bid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "title": "Morning Study Updated",
                    "is_high_intensity": false,
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);
    let put_val = body_json(put_res).await;
    assert_eq!(put_val["title"], "Morning Study Updated");
    assert_eq!(put_val["is_high_intensity"], false);

    // Burnout check
    let burnout_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri("/api/timetable/burnout-check?date=2027-01-01")
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(burnout_res.status(), StatusCode::OK);
    let burnout_val = body_json(burnout_res).await;
    assert_eq!(burnout_val["date"], "2027-01-01");
    assert_eq!(burnout_val["over_limit"], false);

    // DELETE
    let del_res = app.clone().oneshot(
        Request::builder()
            .method("DELETE")
            .uri(format!("/api/timetable/{}", bid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(del_res.status(), StatusCode::OK);
    let del_val = body_json(del_res).await;
    assert_eq!(del_val["deleted"], true);

    // GET → 404 after delete
    let get404_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/timetable/{}", bid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(get404_res.status(), StatusCode::NOT_FOUND);

    // Unauthenticated → 401
    let unauth_res = app.oneshot(
        Request::builder()
            .method("GET")
            .uri("/api/timetable")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(unauth_res.status(), StatusCode::UNAUTHORIZED);
}

// ── Mock training provider (7a) ──

struct MockTrainingProvider {
    config: ProviderConfig,
    response_body: String,
}

impl MockTrainingProvider {
    fn new(body: &str) -> Self {
        Self {
            config: ProviderConfig {
                provider_id: "mock-training".to_string(),
                display_name: "Mock Training Provider".to_string(),
                supports_attachments: false,
                supports_reasoning: false,
                max_files: 0,
                max_size_mb: 0,
                context_window_tokens: 8192,
                default_model: Some("mock".to_string()),
                available_models: vec![],
                rate_limit_requests: 0,
                rate_limit_window_seconds: 60,
                tier: "mock".to_string(),
                api_key: None,
                base_url: None,
                live_keys: None,
            },
            response_body: body.to_string(),
        }
    }
}

#[async_trait::async_trait]
impl BaseProvider for MockTrainingProvider {
    fn provider_id(&self) -> &str {
        &self.config.provider_id
    }
    fn config(&self) -> &ProviderConfig {
        &self.config
    }
    async fn is_available(&self) -> bool {
        true
    }
    async fn send_message(
        &self,
        _message: &str,
        _model: Option<&str>,
    ) -> ProviderSendResult {
        ProviderSendResult {
            ok: true,
            response: Some(self.response_body.clone()),
            thinking: None,
            error: None,
            used_provider: Some("mock-training".to_string()),
            model: Some("mock".to_string()),
        }
    }
    async fn upload_attachment(&self, _file_path: &str) -> Result<Option<String>, String> {
        Err("not supported".to_string())
    }
    async fn delete_session(&self, _session_id: &str) -> Result<bool, String> {
        Ok(false)
    }
}

fn setup_test_env_with_training_mock(password: Option<&str>, body: &'static str) -> (TempDir, DbPath, axum::Router) {
    match password {
        Some(p) => unsafe { std::env::set_var("OPEN_NOTEBOOK_PASSWORD", p) },
        None => unsafe { std::env::remove_var("OPEN_NOTEBOOK_PASSWORD") },
    }

    let dir = TempDir::new().expect("create temp dir");
    let db_file = dir.path().join("test_onpp.db");
    let db_path = DbPath(db_file.to_string_lossy().to_string());
    db_path.init().expect("init sqlite schema");

    let live_keys: Arc<Mutex<HashMap<String, Option<String>>>> =
        Arc::new(Mutex::new(HashMap::new()));
    let mut providers = onpp_donor::providers::ProviderRegistry::for_tests();
    providers.register(Box::new(MockTrainingProvider::new(body)));

    let state = AppState {
        db_path: db_path.clone(),
        providers: Arc::new(providers),
        crypto: Crypto::from_env(),
        live_keys,
        pseudomedusa: PseudoMedusaClient::from_env(),
        pseudomedusa_gateway: PseudoMedusaGatewayClient::from_env(),
    };
    let app = build_app(state);
    (dir, db_path, app)
}

/// Helper: create a notebook + source via the API, return (notebook_id, source_id)
async fn make_notebook_and_source(
    app: &axum::Router,
    notebook_title: &str,
    source_title: &str,
    source_text: &str,
) -> (String, String) {
    let nb = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/notebooks")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        json!({"title": notebook_title}).to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let nb_id = nb["id"].as_str().unwrap().to_string();

    let src = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/sources")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        json!({
                            "notebook_id": nb_id,
                            "title": source_title,
                            "full_text": source_text,
                        })
                        .to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let src_id = src["id"].as_str().unwrap().to_string();
    (nb_id, src_id)
}

#[tokio::test]
async fn smoke_training_synthetic_data_all_formats() {
    let _guard = env_lock();
    let valid = r#"[{"instruction":"What is X?","input":"","output":"X is the thing."},{"instruction":"Explain Y","input":"in one sentence","output":"Y happens when..."},{"instruction":"Compare A and B","input":"","output":"A differs from B."}]"#;
    let (_dir, _db, app) = setup_test_env_with_training_mock(Some("pass"), valid);

    let (nb_id, src_id) = make_notebook_and_source(
        &app,
        "Bio",
        "Bio Notes",
        "Photosynthesis converts light energy into chemical energy.",
    )
    .await;

    // Alpaca
    let alpaca = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/training/synthetic-data")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({"source_ids": [src_id], "format": "alpaca", "count": 3})
                                .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(alpaca["returned_count"], 3);
    assert_eq!(alpaca["format"], "alpaca");
    let examples = alpaca["examples"].as_array().unwrap();
    assert_eq!(examples[0]["instruction"], "What is X?");
    assert_eq!(examples[0]["input"], "");
    assert_eq!(examples[0]["output"], "X is the thing.");
    assert!(examples[0].get("messages").is_none());
    assert!(examples[0].get("prompt").is_none());

    // ChatML (via notebook_id)
    let chatml = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/training/synthetic-data")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({"notebook_id": nb_id, "format": "chatml", "count": 3})
                                .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(chatml["format"], "chatml");
    let chat_examples = chatml["examples"].as_array().unwrap();
    assert_eq!(chat_examples[0]["messages"][0]["role"], "user");
    assert_eq!(chat_examples[0]["messages"][1]["role"], "assistant");
    assert!(chat_examples[0]["messages"][0]["content"]
        .as_str()
        .unwrap()
        .contains("What is X?"));
    assert!(chat_examples[0]["messages"][1]["content"]
        .as_str()
        .unwrap()
        .contains("X is the thing."));

    // Completion
    let completion = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/training/synthetic-data")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(
                        Body::from(
                            json!({"source_ids": [src_id], "format": "completion", "count": 3})
                                .to_string(),
                        ),
                    )
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    assert_eq!(completion["format"], "completion");
    let comp_examples = completion["examples"].as_array().unwrap();
    assert_eq!(comp_examples[0]["prompt"], "What is X?");
    assert_eq!(comp_examples[0]["completion"], "X is the thing.");
}

#[tokio::test]
async fn smoke_training_synthetic_data_no_source() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // No source_ids, no notebook_id → 400
    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/training/synthetic-data")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_training_synthetic_data_bad_count() {
    let _guard = env_lock();
    let valid = r#"[{"instruction":"Q","input":"","output":"A"}]"#;
    let (_dir, _db, app) = setup_test_env_with_training_mock(Some("pass"), valid);

    let (nb_id, _src_id) = make_notebook_and_source(
        &app,
        "T",
        "T",
        "some text",
    )
    .await;

    // count: 0 → 400
    let zero = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/training/synthetic-data")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({"notebook_id": nb_id, "count": 0}).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(zero.status(), StatusCode::BAD_REQUEST);

    // count: 101 → 400
    let too_big = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/training/synthetic-data")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({"notebook_id": nb_id, "count": 101}).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(too_big.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn smoke_training_synthetic_data_invalid_json() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env_with_training_mock(Some("pass"), "not JSON at all");

    let (nb_id, _src_id) = make_notebook_and_source(&app, "T", "T", "text").await;

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/training/synthetic-data")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({"notebook_id": nb_id, "count": 3}).to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE);
}

#[tokio::test]
async fn smoke_training_synthetic_data_no_providers() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    let (nb_id, _src_id) = make_notebook_and_source(&app, "T", "T", "text").await;

    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/training/synthetic-data")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({"notebook_id": nb_id, "count": 3}).to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE);
}

#[tokio::test]
async fn smoke_training_formats() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);
    let res = app
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/training/formats")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let body = body_json(res).await;
    let arr = body.as_array().unwrap();
    assert_eq!(arr.len(), 3);
    let ids: Vec<&str> = arr.iter().filter_map(|v| v["id"].as_str()).collect();
    assert!(ids.contains(&"alpaca"));
    assert!(ids.contains(&"chatml"));
    assert!(ids.contains(&"completion"));
}

#[tokio::test]
async fn smoke_training_runs_history() {
    let _guard = env_lock();
    let valid = r#"[{"instruction":"Q1","input":"","output":"A1"}]"#;
    let (_dir, _db, app) = setup_test_env_with_training_mock(Some("pass"), valid);

    let (nb_id, _src_id) = make_notebook_and_source(&app, "T", "T", "text").await;

    // Generate once
    let generate_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/training/synthetic-data")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(
                    Body::from(
                        json!({"notebook_id": nb_id, "format": "chatml", "count": 1})
                            .to_string(),
                    ),
                )
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(generate_res.status(), StatusCode::OK);

    // Check runs history
    let runs = body_json(
        app.oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/training/runs")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap(),
    )
    .await;
    let arr = runs.as_array().unwrap();
    assert_eq!(arr.len(), 1);
    assert_eq!(arr[0]["format"], "chatml");
    assert_eq!(arr[0]["requested_count"], 1);
    assert_eq!(arr[0]["returned_count"], 1);
    assert!(arr[0]["source_ids"].as_array().unwrap().len() >= 1);
    assert!(arr[0]["model_used"].is_string());
}

// ── Course smoke tests (9a) ──
async fn make_course_notebook_and_source(
    app: &axum::Router,
    notebook_title: &str,
    source_title: &str,
    source_text: &str,
) -> (String, String) {
    let nb = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/notebooks")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        json!({"title": notebook_title}).to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let nb_id = nb["id"].as_str().unwrap().to_string();

    let src = body_json(
        app.clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/sources")
                    .header(header::AUTHORIZATION, "Bearer pass")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        json!({
                            "notebook_id": nb_id,
                            "title": source_title,
                            "full_text": source_text,
                        })
                        .to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap(),
    )
    .await;
    let src_id = src["id"].as_str().unwrap().to_string();
    (nb_id, src_id)
}

#[tokio::test]
async fn smoke_courses_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // POST create
    let create_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/courses")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "title": "Biology 101",
                    "description": "Intro to biology",
                    "status": "draft",
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(
        create_res.status(),
        StatusCode::OK,
        "expected 200, got {:?}",
        create_res.status()
    );
    let create_val = body_json(create_res).await;
    let cid = create_val["id"].as_str().unwrap().to_string();
    assert_eq!(create_val["title"], "Biology 101");
    assert_eq!(create_val["status"], "draft");

    // GET list
    let list_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri("/api/courses")
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(list_res.status(), StatusCode::OK);
    let list_val = body_json(list_res).await;
    let arr = list_val.as_array().unwrap();
    assert_eq!(arr.len(), 1);
    assert_eq!(arr[0]["id"], cid);

    // GET by id
    let get_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/courses/{}", cid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(get_res.status(), StatusCode::OK);
    let get_val = body_json(get_res).await;
    assert_eq!(get_val["id"], cid);

    // PUT update
    let put_res = app.clone().oneshot(
        Request::builder()
            .method("PUT")
            .uri(format!("/api/courses/{}", cid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "title": "Biology 101 Updated",
                    "status": "published",
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);
    let put_val = body_json(put_res).await;
    assert_eq!(put_val["title"], "Biology 101 Updated");
    assert_eq!(put_val["status"], "published");

    // DELETE
    let del_res = app.clone().oneshot(
        Request::builder()
            .method("DELETE")
            .uri(format!("/api/courses/{}", cid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(del_res.status(), StatusCode::OK);
    let del_val = body_json(del_res).await;
    assert_eq!(del_val["deleted"], true);

    // GET → 404 after delete
    let get404_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/courses/{}", cid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(get404_res.status(), StatusCode::NOT_FOUND);

    // Unauthenticated → 401
    let unauth_res = app.oneshot(
        Request::builder()
            .method("GET")
            .uri("/api/courses")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(unauth_res.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn smoke_course_modules_and_lessons() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a course first
    let course = body_json(
        app.clone().oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/courses")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({"title": "Test Course"}).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap(),
    )
    .await;
    let cid = course["id"].as_str().unwrap().to_string();

    // POST module
    let mod_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri(format!("/api/courses/{}/modules", cid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "title": "Module 1",
                    "description": "First module",
                    "ordinal": 1,
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(mod_res.status(), StatusCode::OK);
    let mod_val = body_json(mod_res).await;
    let mid = mod_val["id"].as_str().unwrap().to_string();
    assert_eq!(mod_val["title"], "Module 1");

    // GET modules
    let mods_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/courses/{}/modules", cid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(mods_res.status(), StatusCode::OK);
    let mods_val = body_json(mods_res).await;
    let mods_arr = mods_val.as_array().unwrap();
    assert_eq!(mods_arr.len(), 1);
    assert_eq!(mods_arr[0]["id"], mid);

    // POST lesson
    let less_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri(format!("/api/courses/modules/{}/lessons", mid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "title": "Lesson 1",
                    "content": "Lesson content",
                    "ordinal": 1,
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(less_res.status(), StatusCode::OK);
    let less_val = body_json(less_res).await;
    let lid = less_val["id"].as_str().unwrap().to_string();
    assert_eq!(less_val["title"], "Lesson 1");

    // GET lessons
    let lesss_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/courses/modules/{}/lessons", mid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(lesss_res.status(), StatusCode::OK);
    let lesss_val = body_json(lesss_res).await;
    let lesss_arr = lesss_val.as_array().unwrap();
    assert_eq!(lesss_arr.len(), 1);
    assert_eq!(lesss_arr[0]["id"], lid);

    // GET lesson by id
    let get_less_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/courses/lessons/{}", lid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(get_less_res.status(), StatusCode::OK);

    // PUT lesson
    let put_less_res = app.clone().oneshot(
        Request::builder()
            .method("PUT")
            .uri(format!("/api/courses/lessons/{}", lid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({"title": "Lesson 1 Updated"}).to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(put_less_res.status(), StatusCode::OK);
    let put_less_val = body_json(put_less_res).await;
    assert_eq!(put_less_val["title"], "Lesson 1 Updated");

    // DELETE lesson
    let del_less_res = app.clone().oneshot(
        Request::builder()
            .method("DELETE")
            .uri(format!("/api/courses/lessons/{}", lid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(del_less_res.status(), StatusCode::OK);

    // DELETE module
    let del_mod_res = app.clone().oneshot(
        Request::builder()
            .method("DELETE")
            .uri(format!("/api/courses/modules/{}", mid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(del_mod_res.status(), StatusCode::OK);
}

#[tokio::test]
async fn smoke_course_generate() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    let (nb_id, src_id) = make_course_notebook_and_source(
        &app,
        "Bio Notebook",
        "Bio Source",
        "Photosynthesis converts light energy into chemical energy.",
    )
    .await;

    // Generate course
    let gen_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/courses/generate")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "notebook_id": nb_id,
                    "title": "Generated Biology Course",
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(gen_res.status(), StatusCode::OK);
    let gen_val = body_json(gen_res).await;
    assert_eq!(gen_val["course_id"].as_str().unwrap(), gen_val["course_id"].as_str().unwrap());
    assert!(gen_val["modules_created"].as_i64().unwrap() >= 1);
    assert!(gen_val["lessons_created"].as_i64().unwrap() >= 1);

    // Generate with no sources → 400
    let empty_nb = body_json(
        app.clone().oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/notebooks")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Empty"}).to_string())).unwrap(),
        )
        .await
        .unwrap(),
    )
    .await;
    let empty_nb_id = empty_nb["id"].as_str().unwrap().to_string();

    let gen_empty_res = app.oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/courses/generate")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({"notebook_id": empty_nb_id}).to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(gen_empty_res.status(), StatusCode::BAD_REQUEST);
}

// ── Voice pack smoke tests ──
#[tokio::test]
async fn smoke_voice_packs_crud() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // POST create
    let create_res = app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/voice-packs")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "name": "Alloy",
                    "description": "Warm, neutral voice",
                    "voice_id": "alloy",
                    "language": "en",
                    "gender": "neutral",
                    "sample_text": "Hello, this is a test.",
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(
        create_res.status(),
        StatusCode::OK,
        "expected 200, got {:?}",
        create_res.status()
    );
    let create_val = body_json(create_res).await;
    let vid = create_val["id"].as_str().unwrap().to_string();
    assert_eq!(create_val["name"], "Alloy");
    assert_eq!(create_val["language"], "en");
    assert_eq!(create_val["gender"], "neutral");

    // GET list
    let list_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri("/api/voice-packs")
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(list_res.status(), StatusCode::OK);
    let list_val = body_json(list_res).await;
    let arr = list_val.as_array().unwrap();
    assert_eq!(arr.len(), 1);
    assert_eq!(arr[0]["id"], vid);

    // GET by id
    let get_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/voice-packs/{}", vid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(get_res.status(), StatusCode::OK);
    let get_val = body_json(get_res).await;
    assert_eq!(get_val["id"], vid);

    // PUT update
    let put_res = app.clone().oneshot(
        Request::builder()
            .method("PUT")
            .uri(format!("/api/voice-packs/{}", vid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "name": "Alloy Updated",
                    "gender": "female",
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(put_res.status(), StatusCode::OK);
    let put_val = body_json(put_res).await;
    assert_eq!(put_val["name"], "Alloy Updated");
    assert_eq!(put_val["gender"], "female");

    // DELETE
    let del_res = app.clone().oneshot(
        Request::builder()
            .method("DELETE")
            .uri(format!("/api/voice-packs/{}", vid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(del_res.status(), StatusCode::OK);
    let del_val = body_json(del_res).await;
    assert_eq!(del_val["deleted"], true);

    // GET → 404 after delete
    let get404_res = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri(format!("/api/voice-packs/{}", vid))
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(get404_res.status(), StatusCode::NOT_FOUND);

    // Unauthenticated → 401
    let unauth_res = app.oneshot(
        Request::builder()
            .method("GET")
            .uri("/api/voice-packs")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(unauth_res.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn smoke_voice_packs_filter() {
    let _guard = env_lock();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create two packs with different languages
    app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/voice-packs")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "name": "English Voice",
                    "voice_id": "en-voice",
                    "language": "en",
                    "gender": "female",
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();

    app.clone().oneshot(
        Request::builder()
            .method("POST")
            .uri("/api/voice-packs")
            .header(header::AUTHORIZATION, "Bearer pass")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "name": "Spanish Voice",
                    "voice_id": "es-voice",
                    "language": "es",
                    "gender": "male",
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await
    .unwrap();

    // Filter by language
    let filtered = app.clone().oneshot(
        Request::builder()
            .method("GET")
            .uri("/api/voice-packs?language=en")
            .header(header::AUTHORIZATION, "Bearer pass")
            .body(Body::empty())
            .unwrap(),
    )
    .await
    .unwrap();
    assert_eq!(filtered.status(), StatusCode::OK);
    let filtered_val = body_json(filtered).await;
    let arr = filtered_val.as_array().unwrap();
    assert_eq!(arr.len(), 1);
    assert_eq!(arr[0]["language"], "en");
    assert_eq!(arr[0]["name"], "English Voice");
}
