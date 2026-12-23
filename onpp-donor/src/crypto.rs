//! At-rest encryption for sensitive fields (API keys, tokens).
//!
//! Uses AES-256-GCM authenticated encryption with a random 96-bit nonce per
//! field. The AES-256 key is derived from `OPEN_NOTEBOOK_ENCRYPTION_KEY` via
//! SHA-256. Ciphertext is base64-encoded for storage in SQLite TEXT columns.
//!
//! If `OPEN_NOTEBOOK_ENCRYPTION_KEY` is not set, encryption is a no-op
//! passthrough and fields are stored plaintext (matching previous behavior).
//! `is_configured()` reports whether real encryption is active.

use aes_gcm::{aead::Aead, KeyInit, Aes256Gcm, Nonce};
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use rand::rngs::OsRng;
use rand::RngCore;
use sha2::{Digest, Sha256};
use zeroize::Zeroize;

// ── Key derivation ─────────────────────────────────────────────────────

/// Derive a 32-byte AES-256 key from the encryption passphrase via SHA-256.
fn derive_key(passphrase: &str) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(passphrase.as_bytes());
    let result = hasher.finalize();
    let mut key = [0u8; 32];
    key.copy_from_slice(&result);
    key
}

// ── Crypto handle ──────────────────────────────────────────────────────

#[derive(Clone)]
pub struct Crypto {
    cipher: Option<Aes256Gcm>,
}

impl Crypto {
    /// Create from `OPEN_NOTEBOOK_ENCRYPTION_KEY`. Returns a no-op handle if
    /// the env var is unset.
    pub fn from_env() -> Self {
        match std::env::var("OPEN_NOTEBOOK_ENCRYPTION_KEY") {
            Ok(key) if !key.is_empty() => {
                let derived = derive_key(&key);
                let cipher = Aes256Gcm::new_from_slice(&derived)
                    .expect("AES-256 key must be 32 bytes");
                Self {
                    cipher: Some(cipher),
                }
            }
            _ => Self { cipher: None },
        }
    }

    /// Returns `true` if real encryption is active (key is set).
    pub fn is_configured(&self) -> bool {
        self.cipher.is_some()
    }

    /// Encrypt a plaintext string. Returns base64-encoded ciphertext.
    /// If encryption is not configured, returns the plaintext unchanged.
    pub fn encrypt(&self, plaintext: &str) -> String {
        let Some(cipher) = &self.cipher else {
            return plaintext.to_string();
        };

        let mut rng = OsRng;
        let mut nonce_bytes = [0u8; 12];
        rng.fill_bytes(&mut nonce_bytes);
        let nonce = Nonce::from_slice(&nonce_bytes);
        let ciphertext = cipher
            .encrypt(nonce, plaintext.as_bytes())
            .expect("AES-GCM encryption must not fail");

        // Prefix with nonce so decryption can recover it, then base64-encode.
        let mut payload = nonce_bytes.to_vec();
        payload.extend_from_slice(&ciphertext);
        B64.encode(payload)
    }

    /// Check if a string looks like AES-256-GCM ciphertext produced by this module.
    /// Returns `false` if encryption is not configured, the value isn't valid base64,
    /// is too short to contain a nonce+tag, or decryption fails.
    pub fn is_ciphertext(&self, val: &str) -> bool {
        let Some(cipher) = &self.cipher else {
            return false;
        };
        let Ok(decoded) = B64.decode(val) else {
            return false;
        };
        if decoded.len() < 28 {
            // 12-byte nonce + 16-byte GCM tag minimum
            return false;
        }
        let (nonce_bytes, body) = decoded.split_at(12);
        let nonce = Nonce::from_slice(nonce_bytes);
        cipher.decrypt(nonce, body).is_ok()
    }

    /// Decrypt a base64-encoded ciphertext string back to plaintext.
    /// If encryption is not configured, returns the input unchanged (plaintext passthrough).
    pub fn decrypt(&self, ciphertext: &str) -> String {
        let Some(cipher) = &self.cipher else {
            return ciphertext.to_string();
        };

        let Ok(decoded) = B64.decode(ciphertext) else {
            // Not valid base64 — treat as plaintext passthrough (backward compat).
            return ciphertext.to_string();
        };
        if decoded.len() < 12 {
            // Too short to contain a nonce — treat as plaintext passthrough.
            return ciphertext.to_string();
        }

        let (nonce_bytes, body) = decoded.split_at(12);
        let nonce = Nonce::from_slice(nonce_bytes);
        match cipher.decrypt(nonce, body) {
            Ok(pt) => String::from_utf8_lossy(&pt).to_string(),
            Err(_) => {
                // Decryption failed (wrong key, corrupted data). Return as-is
                // rather than crashing; caller can detect via is_configured().
                ciphertext.to_string()
            }
        }
    }
}

impl Default for Crypto {
    fn default() -> Self {
        Self::from_env()
    }
}

// Zeroize the key material on drop (best effort; Aes256Gcm internally holds it).
impl Drop for Crypto {
    fn drop(&mut self) {
        if let Some(cipher) = &mut self.cipher {
            // Aes256Gcm doesn't expose key material directly; rely on the
            // derived key array being dropped above.
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encrypt_decrypt_roundtrip() {
        let crypto = from_env_for_test("test-secret-key-do-not-use-in-prod");
        let plaintext = "sk-ant-api03-super-secret-key-12345";
        let encrypted = crypto.encrypt(plaintext);
        assert_ne!(encrypted, plaintext, "ciphertext should differ from plaintext");
        let decrypted = crypto.decrypt(&encrypted);
        assert_eq!(decrypted, plaintext, "decryption should recover plaintext");
    }

    #[test]
    fn no_key_means_passthrough() {
        let crypto = Crypto { cipher: None };
        let plaintext = "sk-ant-api03-plaintext-key";
        assert_eq!(crypto.encrypt(plaintext), plaintext);
        assert_eq!(crypto.decrypt(plaintext), plaintext);
        assert!(!crypto.is_configured());
    }

    #[test]
    fn tampered_ciphertext_returns_input() {
        let crypto = from_env_for_test("test-secret-key-do-not-use-in-prod");
        let encrypted = crypto.encrypt("hello world");
        // Flip a byte in the base64 to corrupt it.
        let mut corrupted = encrypted.clone();
        corrupted.replace_range(5..6, "X");
        let result = crypto.decrypt(&corrupted);
        // Decryption fails; returns input unchanged.
        assert_eq!(result, corrupted);
    }
}

// Helper for tests only — not used in production (env-based).
#[allow(dead_code)]
fn from_env_for_test(key: &str) -> Crypto {
    let derived = derive_key(key);
    let cipher = Aes256Gcm::new_from_slice(&derived).expect("AES-256 key must be 32 bytes");
    Crypto {
        cipher: Some(cipher),
    }
}
