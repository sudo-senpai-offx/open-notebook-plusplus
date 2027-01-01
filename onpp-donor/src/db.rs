//! SQLite database layer — replaces SurRealDB.
//!
//! All tables mirror the SurRealDB schema from the original codebase,
//! adapted for SQLite file-based storage.
//!
//! All operations run inside tokio::task::spawn_blocking to avoid
//! rusqlite's thread-safety restrictions (Connection is !Send + !Sync).

use chrono::Utc;
use rusqlite::{Connection, params};
use serde::{Deserialize, Serialize};
use std::path::Path;
use std::result::Result as StdResult;

// Type alias for consistent error handling
pub type Result<T> = StdResult<T, String>;

// ── Database path ────────────────────────────────────────────────────

#[derive(Clone)]
pub struct DbPath(pub String);

impl DbPath {
    pub fn open(&self) -> Result<Connection> {
        let conn = Connection::open(&self.0).map_err(|e| e.to_string())?;
        // ── Low-RAM SQLite PRAGMA optimizations ──
        // WAL mode: better concurrent read/write, less I/O blocking
        conn.execute_batch("PRAGMA journal_mode = WAL;").map_err(|e| e.to_string())?;
        // NORMAL sync: good balance of safety and speed for single-user device
        conn.execute_batch("PRAGMA synchronous = NORMAL;").map_err(|e| e.to_string())?;
        conn.execute_batch("PRAGMA foreign_keys = ON;").map_err(|e| e.to_string())?;
        // 2MB page cache (negative = KiB)
        conn.execute_batch("PRAGMA cache_size = -2048;").map_err(|e| e.to_string())?;
        // Temp tables in memory, not disk
        conn.execute_batch("PRAGMA temp_store = MEMORY;").map_err(|e| e.to_string())?;
        // 64MB mmap for read-heavy workloads (safe on 3GB device)
        conn.execute_batch("PRAGMA mmap_size = 67108864;").map_err(|e| e.to_string())?;
        // Page size 4096 (default, but explicit)
        conn.execute_batch("PRAGMA page_size = 4096;").map_err(|e| e.to_string())?;
        // Auto-checkpoint WAL every 1000 pages (~4MB)
        conn.execute_batch("PRAGMA wal_autocheckpoint = 1000;").map_err(|e| e.to_string())?;
        Ok(conn)
    }

    pub fn init(&self) -> Result<()> {
        let conn = self.open()?;
        init_schema(&conn)?;
        Ok(())
    }
}

// ── Schema ───────────────────────────────────────────────────────────

pub fn init_schema(conn: &Connection) -> Result<()> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            notebook_id TEXT,
            title TEXT,
            active_provider TEXT,
            deepseek_session_id TEXT,
            deepseek_parent_session_id TEXT,
            browser_ai_session_token TEXT,
            created_at TEXT NOT NULL,
            last_used_at TEXT NOT NULL,
            model_override TEXT
        );",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS turns (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            provider TEXT,
            model TEXT,
            editable INTEGER DEFAULT 1,
            attachments TEXT DEFAULT '[]',
            FOREIGN KEY (session_id) REFERENCES sessions(id)
        );",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_turns_session_id ON turns(session_id);",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_turns_timestamp ON turns(timestamp);",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS sources (
            id TEXT PRIMARY KEY,
            notebook_id TEXT,
            title TEXT,
            full_text TEXT,
            raw_text TEXT,
            artifacts TEXT DEFAULT '{}',
            extraction_method TEXT,
            raw_char_count INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS processing_flags (
            id TEXT PRIMARY KEY DEFAULT 'open_notebook:processing_flags',
            allow_local_processing INTEGER DEFAULT 1,
            local_fallback_by_feature TEXT DEFAULT '{}',
            deepseek_ds_session_id TEXT,
            deepseek_authorization_token TEXT,
            deepseek_pc_url TEXT,
            google_ai_mode_url TEXT,
            lightpanda_cdp_url TEXT,
            gemini_api_key TEXT,
            duck_ai_url TEXT,
            duck_ai_default_model TEXT DEFAULT 'gpt-6-luna',
            groq_api_key TEXT,
            nvidia_api_key TEXT,
            openrouter_api_key TEXT,
            cloudflare_api_key TEXT,
            cloudflare_base_url TEXT,
            ollama_url TEXT DEFAULT 'http://localhost:11434',
            ollama_default_model TEXT DEFAULT 'llama3.2:1b-instruct-q2_k',
            session_cloud_local_switching INTEGER DEFAULT 1,
            session_auto_compaction_threshold REAL DEFAULT 0.7,
            session_auto_compaction_hard_limit REAL DEFAULT 0.95,
            session_high_priority_timeout_days INTEGER DEFAULT 30,
            cloud_parse_enabled INTEGER DEFAULT 1,
            cloud_parse_provider TEXT DEFAULT 'vlm-run',
            sync_dir TEXT,
            sync_token TEXT,
            sync_paired_devices TEXT DEFAULT '[]',
            sync_auto_sync INTEGER DEFAULT 0,
            sync_userspace_only INTEGER DEFAULT 1,
            sync_notebooks INTEGER DEFAULT 0,
            sync_sessions INTEGER DEFAULT 0,
            sync_analytics_enabled INTEGER DEFAULT 0,
            sync_last_sync_at TEXT,
            sync_conflict_resolution TEXT DEFAULT 'last_write_wins',
            provider_configs TEXT DEFAULT '{}',
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;

    conn.execute(
        "INSERT OR IGNORE INTO processing_flags (id, updated_at) VALUES (?1, ?2)",
        params!["open_notebook:processing_flags", Utc::now().to_rfc3339()],
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS quota_counters (
            id TEXT PRIMARY KEY DEFAULT 'open_notebook:quota_counters',
            providers TEXT DEFAULT '{}',
            cumulative_used INTEGER DEFAULT 0,
            cumulative_limit INTEGER DEFAULT 0,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute(
        "INSERT OR IGNORE INTO quota_counters (id, updated_at) VALUES (?1, ?2)",
        params!["open_notebook:quota_counters", Utc::now().to_rfc3339()],
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS circuit_breaker_state (
            provider_id TEXT PRIMARY KEY,
            state TEXT DEFAULT 'closed',
            failure_count INTEGER DEFAULT 0,
            success_count INTEGER DEFAULT 0,
            last_failure_time REAL,
            first_failure_time REAL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS rate_limit_state (
            provider_id TEXT NOT NULL,
            model_id TEXT NOT NULL,
            count INTEGER DEFAULT 0,
            reset_at TEXT,
            rpm INTEGER,
            rpd INTEGER,
            PRIMARY KEY (provider_id, model_id)
        );",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS pending_jobs (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            status TEXT NOT NULL,
            source_id TEXT,
            count INTEGER DEFAULT 0,
            mode TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            retry_count INTEGER DEFAULT 0,
            retry_interval_seconds INTEGER DEFAULT 30,
            next_retry_at TEXT,
            paused_at TEXT,
            retry_after TEXT,
            provider_locked_to TEXT
        );",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS runtime_settings (
            id TEXT PRIMARY KEY DEFAULT 'open_notebook:runtime_settings',
            fallback_chain TEXT,
            provider_rpm_limits TEXT DEFAULT '{}',
            lightpanda_cdp_url TEXT,
            google_ai_mode_url TEXT,
            duck_ai_url TEXT,
            ollama_base_url TEXT,
            deepseek_ds_session_id TEXT,
            deepseek_authorization_token TEXT,
            gemini_api_key TEXT,
            deepseek_max_single_turn_chars INTEGER DEFAULT 38000,
            ack_chunk_chars INTEGER DEFAULT 35000,
            rolling_history_turns INTEGER DEFAULT 4,
            default_artifact_tier TEXT DEFAULT 'dense_facts',
            fsrs_desired_retention REAL DEFAULT 0.90,
            fsrs_new_cards_per_day INTEGER DEFAULT 20,
            fsrs_leech_threshold INTEGER DEFAULT 4,
            storytelling_diversion_budget_max INTEGER DEFAULT 3,
            style_scorer_llm_weight REAL DEFAULT 0.60,
            podcast_tts_priority TEXT,
            source_staleness_threshold_hours INTEGER DEFAULT 24,
            inbox_auto_sync_enabled INTEGER DEFAULT 1,
            processing_mode TEXT DEFAULT 'local_first_escalate',
            tier_1_order TEXT,
            tier_2_enabled INTEGER DEFAULT 1,
            tier_3_enabled INTEGER DEFAULT 1,
            prefer_api_key_providers INTEGER DEFAULT 0,
            cloud_retry_interval_seconds INTEGER DEFAULT 30,
            cloud_retry_max_minutes INTEGER DEFAULT 5,
            vault_retention_days INTEGER DEFAULT 30,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute(
        "INSERT OR IGNORE INTO runtime_settings (id, updated_at) VALUES (?1, ?2)",
        params!["open_notebook:runtime_settings", Utc::now().to_rfc3339()],
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS provider_current_state (
            id TEXT PRIMARY KEY DEFAULT 'open_notebook:provider_current_state',
            mode TEXT,
            current_provider TEXT,
            current_tier TEXT,
            last_switch_at TEXT,
            switch_reason TEXT,
            fallback_count_24h INTEGER DEFAULT 0,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute(
        "INSERT OR IGNORE INTO provider_current_state (id, updated_at) VALUES (?1, ?2)",
        params!["open_notebook:provider_current_state", Utc::now().to_rfc3339()],
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS flashcards (
            id TEXT PRIMARY KEY,
            front TEXT NOT NULL,
            back TEXT NOT NULL,
            cloze_text TEXT,
            hint TEXT,
            tags TEXT DEFAULT '[]',
            source_id TEXT,
            notebook_id TEXT NOT NULL,
            status TEXT DEFAULT 'draft',
            needs_review INTEGER DEFAULT 0,
            stability REAL DEFAULT 0,
            difficulty REAL DEFAULT 0,
            next_review_date TEXT DEFAULT '',
            lapses INTEGER DEFAULT 0,
            state TEXT DEFAULT 'new',
            elapsed_days REAL DEFAULT 0,
            generation_source TEXT,
            generation_prompt_hash TEXT,
            template_id TEXT DEFAULT 'basic',
            guid TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_flashcards_notebook_id ON flashcards(notebook_id);",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS reviews (
            id TEXT PRIMARY KEY,
            card_id TEXT NOT NULL,
            reviewed_at TEXT NOT NULL,
            rating INTEGER NOT NULL,
            duration_ms INTEGER,
            FOREIGN KEY (card_id) REFERENCES flashcards(id) ON DELETE CASCADE
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_reviews_card_reviewed ON reviews(card_id, reviewed_at);",
    ).map_err(|e| e.to_string())?;

    // Add FSRS columns to existing databases (migration from pre-v1.4.0)
    let _ = conn.execute("ALTER TABLE flashcards ADD COLUMN stability REAL DEFAULT 0", []);
    let _ = conn.execute("ALTER TABLE flashcards ADD COLUMN difficulty REAL DEFAULT 0", []);
    let _ = conn.execute("ALTER TABLE flashcards ADD COLUMN next_review_date TEXT DEFAULT ''", []);
    let _ = conn.execute("ALTER TABLE flashcards ADD COLUMN lapses INTEGER DEFAULT 0", []);
    let _ = conn.execute("ALTER TABLE flashcards ADD COLUMN state TEXT DEFAULT 'new'", []);
    let _ = conn.execute("ALTER TABLE flashcards ADD COLUMN elapsed_days REAL DEFAULT 0", []);

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS notebooks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            archived INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            cards_per_source_min INTEGER DEFAULT 20,
            cards_per_source_max INTEGER DEFAULT 50
        );",
    ).map_err(|e| e.to_string())?;

    // Add description and archived columns to existing databases (migration)
    let _ = conn.execute("ALTER TABLE notebooks ADD COLUMN description TEXT DEFAULT ''", []);
    let _ = conn.execute("ALTER TABLE notebooks ADD COLUMN archived INTEGER DEFAULT 0", []);
    let _ = conn.execute("ALTER TABLE turns ADD COLUMN citations TEXT DEFAULT '[]'", []);

    // ── Transformations ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS transformations (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            prompt TEXT NOT NULL,
            apply_default INTEGER DEFAULT 0,
            model_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;

    // ── Episode profiles ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS episode_profiles (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            speaker_config TEXT,
            outline_llm TEXT,
            transcript_llm TEXT,
            language TEXT,
            default_briefing TEXT NOT NULL,
            num_segments INTEGER DEFAULT 5,
            max_tokens INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;

    // ── Recently viewed ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS recently_viewed (
            id TEXT PRIMARY KEY,
            type TEXT NOT NULL CHECK (type IN ('notebook', 'source')),
            title TEXT NOT NULL,
            last_viewed_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;

    // ── Miniflux inbox items ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS miniflux_inbox_items (
            id TEXT PRIMARY KEY,
            title TEXT,
            url TEXT,
            content TEXT,
            created_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;

    // ── Podcasts ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS podcasts (
            id TEXT PRIMARY KEY,
            notebook_id TEXT,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_podcasts_notebook_id ON podcasts(notebook_id);",
    ).map_err(|e| e.to_string())?;

    // ── Episodes (text-only in 2a; audio_url added in 2d when gateway available) ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS episodes (
            id TEXT PRIMARY KEY,
            podcast_id TEXT NOT NULL,
            title TEXT NOT NULL,
            transcript TEXT DEFAULT '',
            episode_profile_id TEXT,
            outline TEXT,
            status TEXT DEFAULT 'draft',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (podcast_id) REFERENCES podcasts(id) ON DELETE CASCADE
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_episodes_podcast_id ON episodes(podcast_id);",
    ).map_err(|e| e.to_string())?;

    // ── Storytelling sessions + beats (3a) ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS storytelling_sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            seed_prompt TEXT NOT NULL,
            notebook_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_storytelling_sessions_notebook_id ON storytelling_sessions(notebook_id);",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS storytelling_beats (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            parent_beat_id TEXT,
            ordinal INTEGER NOT NULL DEFAULT 0,
            content TEXT NOT NULL,
            choice_text TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES storytelling_sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (parent_beat_id) REFERENCES storytelling_beats(id) ON DELETE CASCADE
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_storytelling_beats_session ON storytelling_beats(session_id);",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_storytelling_beats_parent ON storytelling_beats(parent_beat_id);",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS style_profiles (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            sample_text TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS style_scores (
            id TEXT PRIMARY KEY,
            profile_id TEXT NOT NULL,
            content TEXT NOT NULL,
            heuristic_score REAL DEFAULT 0.0,
            llm_score REAL DEFAULT 0.0,
            combined_score REAL NOT NULL,
            breakdown TEXT DEFAULT '{}',
            reasoning TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (profile_id) REFERENCES style_profiles(id) ON DELETE CASCADE
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_style_scores_profile_id ON style_scores(profile_id);",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_style_scores_created_at ON style_scores(created_at DESC);",
    ).map_err(|e| e.to_string())?;

    // ── Assessments (5a) ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS assessments (
            id TEXT PRIMARY KEY,
            notebook_id TEXT,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            assessment_type TEXT NOT NULL DEFAULT 'multiple_choice',
            num_questions INTEGER DEFAULT 10,
            time_limit_seconds INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_assessments_notebook_id ON assessments(notebook_id);",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS assessment_questions (
            id TEXT PRIMARY KEY,
            assessment_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL DEFAULT 0,
            question_text TEXT NOT NULL,
            question_type TEXT NOT NULL DEFAULT 'multiple_choice',
            options TEXT DEFAULT '[]',
            correct_answer TEXT NOT NULL,
            explanation TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (assessment_id) REFERENCES assessments(id) ON DELETE CASCADE
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_assessment_questions_assessment ON assessment_questions(assessment_id);",
    ).map_err(|e| e.to_string())?;

    // ── Assessment attempts (5b-2) ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS assessment_attempts (
            id TEXT PRIMARY KEY,
            assessment_id TEXT NOT NULL,
            started_at TEXT NOT NULL,
            submitted_at TEXT,
            score REAL,
            total_questions INTEGER NOT NULL,
            answers_json TEXT DEFAULT '[]',
            FOREIGN KEY (assessment_id) REFERENCES assessments(id) ON DELETE CASCADE
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_assessment_attempts_assessment ON assessment_attempts(assessment_id);",
    ).map_err(|e| e.to_string())?;

    // ── Timetable blocks (6a) ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS timetable_blocks (
            id TEXT PRIMARY KEY,
            notebook_id TEXT,
            title TEXT NOT NULL,
            activity_type TEXT NOT NULL DEFAULT 'study',
            field TEXT,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            is_high_intensity INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_timetable_blocks_notebook_id ON timetable_blocks(notebook_id);",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_timetable_blocks_start_time ON timetable_blocks(start_time);",
    ).map_err(|e| e.to_string())?;

    // ── Training runs (7a) ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS training_runs (
            id TEXT PRIMARY KEY,
            source_ids TEXT DEFAULT '[]',
            notebook_id TEXT,
            format TEXT NOT NULL,
            requested_count INTEGER NOT NULL,
            returned_count INTEGER NOT NULL,
            model_used TEXT,
            created_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_training_runs_created_at ON training_runs(created_at DESC);",
    ).map_err(|e| e.to_string())?;

    // ── Courses (9a) ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS courses (
            id TEXT PRIMARY KEY,
            notebook_id TEXT,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_courses_notebook_id ON courses(notebook_id);",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_courses_status ON courses(status);",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS course_modules (
            id TEXT PRIMARY KEY,
            course_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            ordinal INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_course_modules_course_id ON course_modules(course_id);",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_course_modules_ordinal ON course_modules(ordinal);",
    ).map_err(|e| e.to_string())?;

    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS course_lessons (
            id TEXT PRIMARY KEY,
            module_id TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            source_ids TEXT DEFAULT '[]',
            ordinal INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (module_id) REFERENCES course_modules(id) ON DELETE CASCADE
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_course_lessons_module_id ON course_lessons(module_id);",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_course_lessons_ordinal ON course_lessons(ordinal);",
    ).map_err(|e| e.to_string())?;

    // ── Voice packs (voice-packs page) ──
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS voice_packs (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            voice_id TEXT NOT NULL,
            language TEXT NOT NULL DEFAULT 'en',
            gender TEXT NOT NULL DEFAULT 'neutral',
            sample_text TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_voice_packs_language ON voice_packs(language);",
    ).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_voice_packs_gender ON voice_packs(gender);",
    ).map_err(|e| e.to_string())?;

    Ok(())
}

// ── Generic query helpers (run inside spawn_blocking) ────────────────

pub fn query_row<T, F>(
    conn: &Connection,
    sql: &str,
    params: Vec<Box<dyn rusqlite::ToSql + Send>>,
    mut mapper: F,
) -> Result<Option<T>>
where
    F: FnMut(&rusqlite::Row<'_>) -> Result<T>,
{
    let param_refs: Vec<&dyn rusqlite::ToSql> = params
        .iter()
        .map(|p| p.as_ref() as &dyn rusqlite::ToSql)
        .collect();
    match conn.query_row(sql, &param_refs[..], |row| {
        mapper(row).map_err(|e| {
            rusqlite::Error::FromSqlConversionFailure(
                0,
                rusqlite::types::Type::Null,
                Box::new(std::io::Error::new(std::io::ErrorKind::Other, e)),
            )
        })
    }) {
        Ok(val) => Ok(Some(val)),
        Err(rusqlite::Error::QueryReturnedNoRows) => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

pub fn query_map<T, F>(
    conn: &Connection,
    sql: &str,
    params: Vec<Box<dyn rusqlite::ToSql + Send>>,
    mut mapper: F,
) -> Result<Vec<T>>
where
    F: FnMut(&rusqlite::Row<'_>) -> Result<T>,
{
    let param_refs: Vec<&dyn rusqlite::ToSql> = params
        .iter()
        .map(|p| p.as_ref() as &dyn rusqlite::ToSql)
        .collect();
    let mut stmt = conn.prepare(sql).map_err(|e| e.to_string())?;
    let rows = stmt.query_map(&param_refs[..], |row| {
        mapper(row).map_err(|e| {
            rusqlite::Error::FromSqlConversionFailure(
                0,
                rusqlite::types::Type::Null,
                Box::new(std::io::Error::new(std::io::ErrorKind::Other, e)),
            )
        })
    }).map_err(|e| e.to_string())?;
    let mut results = Vec::new();
    for row in rows {
        results.push(row.map_err(|e| e.to_string())?);
    }
    Ok(results)
}

pub fn execute(conn: &Connection, sql: &str, params: Vec<Box<dyn rusqlite::ToSql + Send>>) -> Result<usize> {
    let param_refs: Vec<&dyn rusqlite::ToSql> = params
        .iter()
        .map(|p| p.as_ref() as &dyn rusqlite::ToSql)
        .collect();
    Ok(conn.execute(sql, &param_refs[..]).map_err(|e| e.to_string())?)
}

pub fn execute_batch(conn: &Connection, sql: &str) -> Result<()> {
    Ok(conn.execute_batch(sql).map_err(|e| e.to_string())?)
}

/// Box a value as ToSql + Send for cross-thread param passing.
pub fn box_param<T: rusqlite::ToSql + Send + 'static>(v: T) -> Box<dyn rusqlite::ToSql + Send> {
    Box::new(v)
}

// ── Common types ─────────────────────────────────────────────────────

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Session {
    pub id: String,
    pub notebook_id: Option<String>,
    pub title: String,
    pub active_provider: Option<String>,
    pub deepseek_session_id: Option<String>,
    pub deepseek_parent_session_id: Option<String>,
    pub browser_ai_session_token: Option<String>,
    pub created_at: String,
    pub last_used_at: String,
    pub model_override: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Turn {
    pub id: String,
    pub session_id: String,
    pub role: String,
    pub content: String,
    pub timestamp: String,
    pub provider: Option<String>,
    pub model: Option<String>,
    pub editable: bool,
    pub attachments: Vec<String>,
    pub citations: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Source {
    pub id: String,
    pub notebook_id: Option<String>,
    pub title: Option<String>,
    pub full_text: Option<String>,
    pub raw_text: Option<String>,
    pub artifacts: serde_json::Value,
    pub extraction_method: Option<String>,
    pub raw_char_count: i64,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProcessingFlags {
    pub id: String,
    pub allow_local_processing: bool,
    pub local_fallback_by_feature: serde_json::Value,
    pub deepseek_ds_session_id: Option<String>,
    pub deepseek_authorization_token: Option<String>,
    pub deepseek_pc_url: Option<String>,
    pub google_ai_mode_url: Option<String>,
    pub lightpanda_cdp_url: Option<String>,
    pub gemini_api_key: Option<String>,
    pub duck_ai_url: Option<String>,
    pub duck_ai_default_model: Option<String>,
    pub groq_api_key: Option<String>,
    pub nvidia_api_key: Option<String>,
    pub openrouter_api_key: Option<String>,
    pub cloudflare_api_key: Option<String>,
    pub cloudflare_base_url: Option<String>,
    pub ollama_url: Option<String>,
    pub ollama_default_model: Option<String>,
    pub session_cloud_local_switching: bool,
    pub session_auto_compaction_threshold: f64,
    pub session_auto_compaction_hard_limit: f64,
    pub session_high_priority_timeout_days: i32,
    pub cloud_parse_enabled: bool,
    pub cloud_parse_provider: Option<String>,
    pub sync_dir: Option<String>,
    pub sync_token: Option<String>,
    pub sync_paired_devices: Vec<String>,
    pub sync_auto_sync: bool,
    pub sync_userspace_only: bool,
    pub sync_notebooks: bool,
    pub sync_sessions: bool,
    pub sync_analytics_enabled: bool,
    pub sync_last_sync_at: Option<String>,
    pub sync_conflict_resolution: String,
    pub provider_configs: serde_json::Value,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct QuotaCounters {
    pub id: String,
    pub providers: serde_json::Value,
    pub cumulative_used: i64,
    pub cumulative_limit: i64,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CircuitBreakerState {
    pub provider_id: String,
    pub state: String,
    pub failure_count: i32,
    pub success_count: i32,
    pub last_failure_time: Option<f64>,
    pub first_failure_time: Option<f64>,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Flashcard {
    pub id: String,
    pub front: String,
    pub back: String,
    pub cloze_text: Option<String>,
    pub hint: Option<String>,
    pub tags: Vec<String>,
    pub source_id: Option<String>,
    pub notebook_id: String,
    pub status: String,
    pub needs_review: bool,
    pub stability: f64,
    pub difficulty: f64,
    pub next_review_date: Option<String>,
    pub lapses: i32,
    pub state: String,
    pub elapsed_days: f64,
    pub generation_source: Option<String>,
    pub generation_prompt_hash: Option<String>,
    pub template_id: String,
    pub guid: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Notebook {
    pub id: String,
    pub title: String,
    pub description: String,
    pub archived: bool,
    pub created_at: String,
    pub updated_at: String,
    pub cards_per_source_min: i32,
    pub cards_per_source_max: i32,
    pub source_count: i32,
    pub note_count: i32,
    pub flashcard_count: i32,
    pub due_count: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Transformation {
    pub id: String,
    pub name: String,
    pub title: String,
    pub description: Option<String>,
    pub prompt: String,
    pub apply_default: bool,
    pub model_id: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EpisodeProfile {
    pub id: String,
    pub name: String,
    pub description: String,
    pub speaker_config: Option<String>,
    pub outline_llm: Option<String>,
    pub transcript_llm: Option<String>,
    pub language: Option<String>,
    pub default_briefing: String,
    pub num_segments: i32,
    pub max_tokens: Option<i32>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RecentlyViewed {
    pub id: String,
    pub r#type: String,
    pub title: String,
    pub last_viewed_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MinifluxInboxItem {
    pub id: String,
    pub title: Option<String>,
    pub url: Option<String>,
    pub content: Option<String>,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Podcast {
    pub id: String,
    pub notebook_id: Option<String>,
    pub title: String,
    pub description: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Episode {
    pub id: String,
    pub podcast_id: String,
    pub title: String,
    pub transcript: String,
    pub episode_profile_id: Option<String>,
    pub outline: Option<String>,
    pub status: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StorytellingSession {
    pub id: String,
    pub title: String,
    pub seed_prompt: String,
    pub notebook_id: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StorytellingBeat {
    pub id: String,
    pub session_id: String,
    pub parent_beat_id: Option<String>,
    pub ordinal: i32,
    pub content: String,
    pub choice_text: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StyleProfile {
    pub id: String,
    pub name: String,
    pub description: String,
    pub sample_text: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StyleScore {
    pub id: String,
    pub profile_id: String,
    pub content: String,
    pub heuristic_score: f64,
    pub llm_score: f64,
    pub combined_score: f64,
    pub breakdown: String,
    pub reasoning: String,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Assessment {
    pub id: String,
    pub notebook_id: Option<String>,
    pub title: String,
    pub description: String,
    pub assessment_type: String,
    pub num_questions: i32,
    pub time_limit_seconds: Option<i32>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AssessmentQuestion {
    pub id: String,
    pub assessment_id: String,
    pub ordinal: i32,
    pub question_text: String,
    pub question_type: String,
    pub options: String,
    pub correct_answer: String,
    pub explanation: String,
    pub created_at: String,
    pub updated_at: String,
}

// ── Helpers ──────────────────────────────────────────────────────────

pub fn new_id() -> String {
    uuid::Uuid::new_v4().to_string()
}

pub fn now_iso() -> String {
    Utc::now().to_rfc3339()
}

pub fn bool_to_i32(b: bool) -> i32 {
    if b { 1 } else { 0 }
}

pub fn i32_to_bool(v: i32) -> bool {
    v != 0
}
