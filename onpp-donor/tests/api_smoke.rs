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
use http_body_util::BodyExt;
use onpp_donor::{build_app, db::DbPath, state::AppState};
use rusqlite::Connection;
use serde_json::{json, Value};
use std::sync::Mutex;
use tempfile::TempDir;
use tower::ServiceExt;

static ENV_LOCK: Mutex<()> = Mutex::new(());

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

    let state = AppState::new(&db_path.0).expect("init app state");
    let app = build_app(state);
    (dir, db_path, app)
}

async fn body_json(res: axum::response::Response) -> Value {
    let bytes = res.into_body().collect().await.unwrap().to_bytes();
    serde_json::from_slice(&bytes).unwrap_or(Value::Null)
}

#[tokio::test]
async fn smoke_health_and_config_are_public() {
    let _guard = ENV_LOCK.lock().unwrap();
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
    let _guard = ENV_LOCK.lock().unwrap();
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
    let _guard = ENV_LOCK.lock().unwrap();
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
                .header("Origin", "https://malicious.invalid")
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
    let _guard = ENV_LOCK.lock().unwrap();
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

    // 3. Explicit clear via Some("") sets column back to NULL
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
    let _guard = ENV_LOCK.lock().unwrap();
    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // 1. Create notebook
    let nb_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/notebooks")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({"title": "Bio 101", "description": "Cell bio"}).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb = body_json(nb_res).await;
    let nb_id = nb["id"].as_str().unwrap();

    // 2. Add source
    let src_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/sources")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({
                        "notebook_id": nb_id,
                        "title": "Mitochondria",
                        "full_text": "Complex I, III, and IV pump protons across the inner mitochondrial membrane."
                    })
                    .to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(src_res.status(), StatusCode::OK);
    let src = body_json(src_res).await;
    let src_id = src["id"].as_str().unwrap();

    // 3. Retrieve chat context
    let ctx_res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/chat/context")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({
                        "notebook_id": nb_id,
                        "query": "proton pump",
                        "context_config": {
                            "sources": { src_id: "full" },
                            "notes": {}
                        }
                    })
                    .to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ctx_res.status(), StatusCode::OK);
    let ctx = body_json(ctx_res).await;
    assert!(ctx["token_count"].as_u64().unwrap_or(0) > 0);
    assert_eq!(ctx["context"]["sources"].as_array().unwrap().len(), 1);
}

#[tokio::test]
async fn smoke_pseudomedusa_graceful_fallback_when_unreachable() {
    let _guard = ENV_LOCK.lock().unwrap();
    // Point PseudoMedusa at a closed local port — it should never be reachable
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_URL", "http://127.0.0.1:59999");
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), Some("0123456789abcdef0123456789abcdef"));

    // 1. GET /api/config completes fast (< 600ms) with 200 OK and features.podcasts == false
    let start = std::time::Instant::now();
    let config_res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/config")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let elapsed = start.elapsed();

    assert_eq!(config_res.status(), StatusCode::OK);
    assert!(
        elapsed < std::time::Duration::from_millis(600),
        "GET /api/config took {:?} — PseudoMedusa health probe should not block",
        elapsed
    );

    let config: Value = body_json(config_res).await;
    assert_eq!(config["features"]["podcasts"], false);
    assert_eq!(config["features"]["courses"], false);

    // 2. POST /api/chat/context still retrieves source chunks via SQLite keyword fallback
    // Create notebook
    let nb_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/notebooks")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "PM Test"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb_val = body_json(nb_res).await;
    let nb_id = nb_val["id"].as_str().unwrap();

    // Add source
    let src_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/sources")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({
                        "notebook_id": nb_id,
                        "title": "PM Source",
                        "full_text": "The mitochondrial membrane potential is maintained by Complex I, III, and IV proton pumping."
                    })
                    .to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(src_res.status(), StatusCode::OK);
    let src_val = body_json(src_res).await;
    let src_id = src_val["id"].as_str().unwrap();

    // Retrieve chat context — should work via SQLite keyword fallback
    let ctx_res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/chat/context")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({
                        "notebook_id": nb_id,
                        "query": "membrane potential",
                        "context_config": {
                            "sources": { src_id: "full" },
                            "notes": {}
                        }
                    })
                    .to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ctx_res.status(), StatusCode::OK);
    let ctx = body_json(ctx_res).await;
    assert_eq!(ctx["context"]["sources"].as_array().unwrap().len(), 1);
    assert_eq!(ctx["context"]["sources"][0]["id"], src_id);
}

#[tokio::test]
async fn smoke_url_ingest_requires_pseudomedusa() {
    let _guard = ENV_LOCK.lock().unwrap();
    // Ensure PSEUDOMEDUSA_URL and PSEUDOMEDUSA_GATEWAY_URL are NOT set ->
    // URL ingestion must return 400 (no PseudoMedusa backend available)
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_URL");
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook first
    let nb_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/notebooks")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "URL Ingest Test"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb_val = body_json(nb_res).await;
    let nb_id = nb_val["id"].as_str().unwrap();

    // POST /api/sources with a URL but no PSEUDOMEDUSA_URL -> 400 Bad Request
    let src_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/sources")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({
                        "notebook_id": nb_id,
                        "title": "URL Source",
                        "url": "https://example.com/article"
                    })
                    .to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(
        src_res.status(),
        StatusCode::BAD_REQUEST,
        "URL ingestion without PSEUDOMEDUSA_URL must return 400"
    );
}

#[tokio::test]
async fn smoke_multipart_upload_requires_pseudomedusa() {
    let _guard = ENV_LOCK.lock().unwrap();
    // Ensure PSEUDOMEDUSA_URL is NOT set -> file upload must return 400
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_URL");
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook first
    let nb_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/notebooks")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Multipart Test"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb_val = body_json(nb_res).await;
    let nb_id = nb_val["id"].as_str().unwrap();

    // POST /api/sources with a file but no PSEUDOMEDUSA_URL -> 400 Bad Request
    let boundary = "----TestBoundary12345";
    let body = format!(
        "--{boundary}\r\nContent-Disposition: form-data; name=\"notebook_id\"\r\n\r\n{nb_id}\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.txt\"\r\nContent-Type: text/plain\r\n\r\nhello world\r\n--{boundary}--\r\n"
    );

    let src_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/sources")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(
                    header::CONTENT_TYPE,
                    format!("multipart/form-data; boundary={boundary}"),
                )
                .body(Body::from(body))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(
        src_res.status(),
        StatusCode::BAD_REQUEST,
        "File upload without PSEUDOMEDUSA_URL must return 400"
    );
}

#[tokio::test]
async fn smoke_multipart_unsupported_file_type() {
    let _guard = ENV_LOCK.lock().unwrap();
    // Set PSEUDOMEDUSA_URL so the client is "configured" but the file type is unsupported
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_URL", "http://127.0.0.1:1");
        std::env::set_var("PSEUDOMEDUSA_API_KEY", "test-key");
    }

    let (_dir, _db, app) = setup_test_env(Some("pass"), None);

    // Create a notebook first
    let nb_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/notebooks")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(json!({"title": "Unsupported Type Test"}).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(nb_res.status(), StatusCode::OK);
    let nb_val = body_json(nb_res).await;
    let nb_id = nb_val["id"].as_str().unwrap();

    // POST /api/sources with an unsupported binary file -> 400 Bad Request
    let boundary = "----TestBoundary67890";
    let body = format!(
        "--{boundary}\r\nContent-Disposition: form-data; name=\"notebook_id\"\r\n\r\n{nb_id}\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.xyz\"\r\nContent-Type: application/octet-stream\r\n\r\nbinarydata\r\n--{boundary}--\r\n"
    );

    let src_res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/sources")
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(
                    header::CONTENT_TYPE,
                    format!("multipart/form-data; boundary={boundary}"),
                )
                .body(Body::from(body))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(
        src_res.status(),
        StatusCode::BAD_REQUEST,
        "Unsupported file type must return 400"
    );

    // Clean up env
    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_URL");
        std::env::remove_var("PSEUDOMEDUSA_API_KEY");
    }
}
