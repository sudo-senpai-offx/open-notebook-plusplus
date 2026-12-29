//! Integration tests for the PseudoMedusa gateway integration.
//!
//! Uses tower::ServiceExt::oneshot against `build_app(state)` — no TCP port is
//! opened for ON++. Tests that need a live gateway point
//! `PSEUDOMEDUSA_GATEWAY_URL` at `http://127.0.0.1:8080`, where the
//! PseudoMedusa gateway (from the PseudoMedusa repo) must be started
//! separately with `PSEUDOMEDUSA_AUTH_TOKEN` set to the token in
//! `/tmp/oc-verify/medusa-token`. Degradation tests point the client at a
//! closed local port instead.
//!
//! `PSEUDOMEDUSA_GATEWAY_URL` / `PSEUDOMEDUSA_GATEWAY_API_KEY` are read once
//! when `AppState` is constructed, so each test sets them before building the
//! app. All env mutation is serialized on `ENV_LOCK` (shared with
//! `tests/api_smoke.rs`) because `std::env::set_var` is process-global.

use axum::{
    body::Body,
    http::{header, Method, Request, StatusCode},
};
use http_body_util::BodyExt;
use onpp_donor::{build_app, db::DbPath, state::AppState};
use serde_json::{json, Value};
use std::sync::Mutex;
use tempfile::TempDir;
use tower::ServiceExt;

static ENV_LOCK: Mutex<()> = Mutex::new(());

/// Well-known gateway address and bearer token (ground truth for this sprint).
const GATEWAY_URL: &str = "http://127.0.0.1:8080";
const GATEWAY_TOKEN: &str = "194d8def1630d232cd5dc88c68e9554178901a599e3262f9";
/// Closed local port: nothing listens, so the gateway client times out fast.
const DEAD_URL: &str = "http://127.0.0.1:59999";

/// Returns `true` if the PseudoMedusa gateway appears reachable on port 8080.
/// Used to skip gateway-dependent integration tests when the sidecar isn't running.
fn gateway_reachable() -> bool {
    std::net::TcpStream::connect("127.0.0.1:8080").is_ok()
}

/// Skips the test if the PseudoMedusa gateway is not running.
macro_rules! skip_unless_gateway {
    () => {
        if !gateway_reachable() {
            eprintln!("skipping: PseudoMedusa gateway not reachable at {}", GATEWAY_URL);
            return;
        }
    };
}

fn setup_test_env(password: Option<&str>) -> (TempDir, DbPath, axum::Router) {
    match password {
        Some(p) => unsafe { std::env::set_var("OPEN_NOTEBOOK_PASSWORD", p) },
        None => unsafe { std::env::remove_var("OPEN_NOTEBOOK_PASSWORD") },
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

/// POST with a JSON body and the ON++ bearer token.
async fn post_json(app: &axum::Router, path: &str, body: &Value) -> axum::response::Response {
    app.clone()
        .oneshot(
            Request::builder()
                .method(Method::POST)
                .uri(path)
                .header(header::AUTHORIZATION, "Bearer pass")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(body.to_string()))
                .unwrap(),
        )
        .await
        .unwrap()
}

#[tokio::test]
async fn test_pseudomedusa_gateway_health_when_running() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    skip_unless_gateway!();
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", GATEWAY_URL);
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_API_KEY", GATEWAY_TOKEN);
    }
    let (_dir, _db, app) = setup_test_env(Some("pass"));

    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/pseudomedusa/health")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    let body = body_json(res).await;
    assert_eq!(body["status"].as_str(), Some("ok"));
    assert_eq!(body["service"].as_str(), Some("pseudomedusa-gateway"));
    assert!(body["configured"].as_bool().unwrap_or(false));
    assert!(body["capabilities"].is_object());

    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn test_pseudomedusa_gateway_health_when_stopped() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", DEAD_URL);
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_API_KEY", GATEWAY_TOKEN);
    }
    let (_dir, _db, app) = setup_test_env(Some("pass"));

    // 1. The probe times out quickly (PROBE_TIMEOUT = 500ms) and the endpoint
    //    still answers 200 with status "unavailable" — never crashes.
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/pseudomedusa/health")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    let body = body_json(res).await;
    assert_eq!(body["status"].as_str(), Some("unavailable"));
    assert!(body["configured"].as_bool().unwrap_or(false));

    // 2. A capability run against a dead gateway degrades to 503 instead of
    //    crashing or leaking.
    let run_res = post_json(&app, "/api/pseudomedusa/run/wiki.summary", &json!({"topic": "Artificial_intelligence"})).await;
    assert_eq!(run_res.status(), StatusCode::SERVICE_UNAVAILABLE);
    let run_body = body_json(run_res).await;
    assert_eq!(run_body["code"].as_str(), Some("PROVIDER_UNAVAILABLE"));

    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn test_pseudomedusa_gateway_run_capability() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    skip_unless_gateway!();
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", GATEWAY_URL);
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_API_KEY", GATEWAY_TOKEN);
    }
    let (_dir, _db, app) = setup_test_env(Some("pass"));

    let res = post_json(&app, "/api/pseudomedusa/run/web2md", &json!({"url": "https://example.com"})).await;
    assert_eq!(res.status(), StatusCode::OK);

    let bytes = res.into_body().collect().await.unwrap().to_bytes();
    let text = String::from_utf8_lossy(&bytes);
    assert!(
        !text.trim().is_empty(),
        "expected non-empty text response from web2md, got {:?}",
        text.trim()
    );

    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn test_pseudomedusa_gateway_pipeline() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    skip_unless_gateway!();
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", GATEWAY_URL);
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_API_KEY", GATEWAY_TOKEN);
    }
    let (_dir, _db, app) = setup_test_env(Some("pass"));

    // 2-step chain: wiki.summary → burner.paste through the gateway's /pipeline engine.
    let res = post_json(
        &app,
        "/api/pseudomedusa/pipeline",
        &json!([
            {"capability": "wiki.summary", "input": {"topic": "Artificial intelligence"}},
            {"capability": "burner.paste", "input": {"content": "{{step.0.output}}"}}
        ]),
    )
    .await;
    assert_eq!(res.status(), StatusCode::OK);

    let body = body_json(res).await;
    assert_eq!(body["steps"], 2);
    assert_eq!(body["output"]["type"].as_str(), Some("file"));
    assert!(
        body["output"]["path"]
            .as_str()
            .unwrap_or("")
            .starts_with("/tmp/pseudomedusa/pipeline/"),
        "expected a pipeline output path, got {:?}",
        body["output"]["path"]
    );

    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn test_pseudomedusa_gateway_manifests() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    skip_unless_gateway!();
    unsafe {
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_URL", GATEWAY_URL);
        std::env::set_var("PSEUDOMEDUSA_GATEWAY_API_KEY", GATEWAY_TOKEN);
    }
    let (_dir, _db, app) = setup_test_env(Some("pass"));

    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/pseudomedusa/manifests")
                .header(header::AUTHORIZATION, "Bearer pass")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    let body = body_json(res).await;
    assert!(body["configured"].as_bool().unwrap_or(false));
    assert!(body["providers"].is_array());
    assert!(
        body["providers"].as_array().unwrap().len() > 0,
        "expected a non-empty provider list from GET /manifests"
    );
    let first = &body["providers"][0];
    assert!(first["id"].is_string());
    assert!(first["capability"].is_string());
    assert!(first["driver"].is_string());

    unsafe {
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_URL");
        std::env::remove_var("PSEUDOMEDUSA_GATEWAY_API_KEY");
    }
}

#[tokio::test]
async fn test_cors_preflight_allows_8502() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let (_dir, _db, app) = setup_test_env(Some("pass"));

    // OPTIONS preflight from the frontend origin is allowed (CORS preflight is
    // always let through by the auth middleware and answered by the CORS
    // layer — no bearer token needed). Port 8502 is the default frontend dev
    // port; port 3000 was intentionally removed from the CORS allowlist.
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method(Method::OPTIONS)
                .uri("/api/pseudomedusa/health")
                .header("Origin", "http://localhost:8502")
                .header("Access-Control-Request-Method", "GET")
                .header("Access-Control-Request-Headers", "authorization,content-type")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();

    assert_eq!(
        res.headers().get("access-control-allow-origin").unwrap(),
        "http://localhost:8502"
    );
    assert!(
        res.headers().get("access-control-allow-methods").is_some(),
        "preflight should advertise allowed methods"
    );
}
