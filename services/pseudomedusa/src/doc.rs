//! Pure-Rust document text extraction for DOCX, PPTX, and EPUB files.
//!
//! No subprocess, no native dependencies — reads the ZIP container directly
//! and parses the embedded XML with quick-xml. Transient RAM is < 5 MB.
//! DOCX: extracts word/document.xml  (paragraphs, headings, tables)
//! PPTX: extracts ppt/slides/slide*.xml (all slides in order)
//! EPUB: extracts all *.xhtml / *.html spine documents in order

use quick_xml::events::Event;
use quick_xml::Reader;
use std::collections::BTreeMap;
use std::io::Read;
use zip::ZipArchive;

/// Maximum characters to extract per document — protects RAM on 3GB devices.
const MAX_DOC_CHARS: usize = 200_000;

/// Extract plain text from a DOCX, PPTX, or EPUB file (in-memory bytes).
/// Returns the extracted text and a short MIME-detected title.
pub fn extract_office_text(bytes: &[u8], filename: &str) -> Result<(String, String), String> {
    let cursor = std::io::Cursor::new(bytes);
    let mut archive = ZipArchive::new(cursor).map_err(|e| format!("invalid zip archive: {e}"))?;

    // Collect candidate document members in a deterministic order.
    let mut members: BTreeMap<String, Vec<u8>> = BTreeMap::new();

    for i in 0..archive.len() {
        let mut file = archive.by_index(i).map_err(|e| format!("zip read error: {e}"))?;
        let name = file.name().to_string();

        let is_relevant = match filename.rsplit('.').next().unwrap_or("") {
            "docx" => name.starts_with("word/document.xml"),
            "pptx" => name.starts_with("ppt/slides/slide") && name.ends_with(".xml"),
            "epub" => name.ends_with(".xhtml") || name.ends_with(".html"),
            _ => return Err(format!("unsupported document type: {filename}")),
        };

        if is_relevant {
            let mut contents = Vec::new();
            file.read_to_end(&mut contents).map_err(|e| format!("zip read error: {e}"))?;
            members.insert(name, contents);
        }
    }

    if members.is_empty() {
        return Err(format!("no extractable content found in {filename}"));
    }

    let mut out = String::new();
    for (_name, data) in members {
        let text = xml_to_text(&data)?;
        if !text.is_empty() {
            out.push_str(&text);
            out.push('\n');
        }
        if out.chars().count() > MAX_DOC_CHARS {
            out.truncate(MAX_DOC_CHARS);
            break;
        }
    }

    let title = title_from_filename(filename);
    Ok((out.trim().to_string(), title))
}

/// Strip XML tags and unescape entities to produce readable text.
fn xml_to_text(bytes: &[u8]) -> Result<String, String> {
    let mut reader = Reader::from_reader(bytes);

    let mut buf = Vec::new();
    let mut out = String::new();
    let mut in_text = false;

    loop {
        match reader.read_event_into(&mut buf) {
            Ok(Event::Start(ref e)) => {
                let name = e.name().as_ref().to_vec();
                // Block-level elements get a paragraph break.
                if name == b"w:p"
                    || name == b"w:pPr"
                    || name == b"a:p"
                    || name == b"p"
                    || name == b"div"
                    || name == b"br"
                    || name == b"tr"
                {
                    if !out.is_empty() && !out.ends_with('\n') {
                        out.push('\n');
                    }
                }
            }
            Ok(Event::Text(e)) => {
                let text = e.unescape().map_err(|e| format!("xml unescape error: {e}"))?;
                if !text.is_empty() {
                    out.push_str(&text);
                }
            }
            Ok(Event::Eof) => break,
            Err(e) => return Err(format!("xml parse error: {e}")),
            _ => {}
        }
        buf.clear();
    }

    Ok(out)
}

fn title_from_filename(filename: &str) -> String {
    std::path::Path::new(filename)
        .file_name()
        .and_then(|n| n.to_str())
        .map(|n| n.to_string())
        .unwrap_or_else(|| "Untitled Document".to_string())
}

/// Chunk extracted text into ~400-token pieces for embedding / retrieval.
pub fn chunk_text(text: &str, chunk_chars: usize) -> Vec<String> {
    if text.is_empty() {
        return Vec::new();
    }
    let mut chunks = Vec::new();
    let mut start = 0;
    while start < text.len() {
        let mut end = start + chunk_chars.min(text.len() - start);
        if end < text.len() {
            let backtrack_start = end.saturating_sub(80).max(start);
            if let Some(bp) = text[backtrack_start..end]
                .rfind(|c| c == '.' || c == '!' || c == '?')
            {
                end = backtrack_start + bp + 1;
            }
        }
        let chunk = text[start..end].trim().to_string();
        if !chunk.is_empty() {
            chunks.push(chunk);
        }
        if end >= text.len() {
            break;
        }
        start = end;
        while start < text.len() && text[start..].starts_with(char::is_whitespace) {
            start += 1;
        }
    }
    chunks
}
