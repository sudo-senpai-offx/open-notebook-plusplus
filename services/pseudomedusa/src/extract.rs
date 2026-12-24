//! CLI-based extraction engines for PDF, image OCR, and audio STT.
//!
//! Each engine shells out to a system CLI tool behind a single-permit
//! `tokio::process::Command` so concurrent callers can't OOM a 3GB RAM
//! device. Transient RSS per job: pdftotext ~5–10 MB, tesseract ~40 MB,
//! whisper-cli ~150 MB (tiny.en).

use std::process::Stdio;
use tokio::process::Command;

/// PDF text extraction via `pdftotext -layout - -`.
/// Returns the extracted plain text.
pub async fn pdftotext(pdf_bytes: &[u8]) -> Result<String, String> {
    let mut child = Command::new("pdftotext")
        .args(["-layout", "-", "-"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("pdftotext not found or failed to spawn: {e}"))?;

    // Write PDF bytes to stdin.
    if let Some(mut stdin) = child.stdin.take() {
        use tokio::io::AsyncWriteExt;
        stdin
            .write_all(pdf_bytes)
            .await
            .map_err(|e| format!("pdftotext stdin write error: {e}"))?;
        stdin
            .shutdown()
            .await
            .map_err(|e| format!("pdftotext stdin shutdown error: {e}"))?;
    }

    let output = child
        .wait_with_output()
        .await
        .map_err(|e| format!("pdftotext wait error: {e}"))?;

    if !output.status.success() {
        return Err(format!(
            "pdftotext failed with exit code {:?}",
            output.status.code()
        ));
    }

    let text = String::from_utf8_lossy(&output.stdout).to_string();
    Ok(text)
}

/// Image OCR via `tesseract stdin stdout -l <lang>`.
pub async fn tesseract_ocr(
    image_bytes: &[u8],
    lang: &str,
) -> Result<(String, f32), String> {
    let mut child = Command::new("tesseract")
        .args(["stdin", "stdout", "-l", lang])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("tesseract not found or failed to spawn: {e}"))?;

    if let Some(mut stdin) = child.stdin.take() {
        use tokio::io::AsyncWriteExt;
        stdin
            .write_all(image_bytes)
            .await
            .map_err(|e| format!("tesseract stdin write error: {e}"))?;
        stdin
            .shutdown()
            .await
            .map_err(|e| format!("tesseract stdin shutdown error: {e}"))?;
    }

    let output = child
        .wait_with_output()
        .await
        .map_err(|e| format!("tesseract wait error: {e}"))?;

    if !output.status.success() {
        return Err(format!(
            "tesseract failed with exit code {:?}",
            output.status.code()
        ));
    }

    let text = String::from_utf8_lossy(&output.stdout).to_string();
    // Confidence isn't available from plain stdout mode; use a heuristic
    // based on non-empty output length.
    let confidence = if text.trim().is_empty() { 0.0 } else { 0.85 };
    Ok((text.trim().to_string(), confidence))
}

/// Audio/video transcription via `whisper-cli`.
/// Reads the transcript from stdout (whisper-cli shim prints transcript).
pub async fn whisper_stt(
    audio_bytes: &[u8],
    model: &str,
    language: &str,
    tmp_dir: &std::path::Path,
) -> Result<(String, String, f64), String> {
    // whisper-cli expects a file path, not stdin. Write bytes to a temp file.
    let ext = "bin";
    let tmp_file = tmp_dir.join(format!("whisper_input.{ext}"));
    {
        use tokio::io::AsyncWriteExt;
        let mut f = tokio::fs::File::create(&tmp_file)
            .await
            .map_err(|e| format!("temp file create error: {e}"))?;
        f.write_all(audio_bytes)
            .await
            .map_err(|e| format!("temp file write error: {e}"))?;
        f.sync_all()
            .await
            .map_err(|e| format!("temp file sync error: {e}"))?;
    }

    let mut cmd = Command::new("whisper-cli");
    cmd.arg("--model")
        .arg(model)
        .arg("--language")
        .arg(language)
        .arg("--output-vtt")
        .arg("--output-file")
        .arg(&tmp_file)
        .arg(&tmp_file);

    let output = cmd
        .output()
        .await
        .map_err(|e| format!("whisper-cli not found or failed to spawn: {e}"))?;

    // Clean up temp files.
    let _ = tokio::fs::remove_file(&tmp_file).await;
    let _ = tokio::fs::remove_file(format!("{}.vtt", tmp_file.display())).await;

    if !output.status.success() {
        return Err(format!(
            "whisper-cli failed with exit code {:?}",
            output.status.code()
        ));
    }

    let transcript = String::from_utf8_lossy(&output.stdout).to_string();
    let duration_sec = audio_bytes.len() as f64 / 16_000.0; // rough estimate
    Ok((transcript.trim().to_string(), language.to_string(), duration_sec))
}

/// Probe whether a CLI tool is available on PATH.
pub async fn which(tool: &str) -> bool {
    Command::new("sh")
        .arg("-c")
        .arg(format!("command -v {tool}"))
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .await
        .map(|s| s.success())
        .unwrap_or(false)
}
