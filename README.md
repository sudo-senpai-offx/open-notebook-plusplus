# ON++ — Open Notebook PlusPlus

A study-focused personal knowledge tool built for exam preparation. Ingest lecture sources, generate flashcards, review with FSRS-5 spaced repetition, and chat with your materials — all on a single device.

ON++ is a fork of [lfnovo/open-notebook](https://github.com/lfnovo/open-notebook) rebuilt for the specific constraints of low-spec hardware (2–3 GB RAM, no GPU, slow or intermittent internet). Cloud-first AI with local Ollama fallback means you can study even when the connection drops.

---

## What works (Available)

| Feature | Status | Notes |
|---------|--------|-------|
| Source ingestion (PDF, text, web) | ✅ Available | Full-text extraction on all sources |
| Notebook management | ✅ Available | Organize sources into notebooks |
| Flashcard generation | ✅ Available | AI-generated cards from source text |
| FSRS-5 spaced repetition review | ✅ Available | Due-card queue, grading, retention tracking |
| Chat with sources | ✅ Available | RAG-based Q&A with citations |
| Error capture dashboard | ✅ Available | Runtime errors tracked and searchable |
| Backup & restore | ✅ Available | Tarball backup with verification |
| Cloud-first AI (AI Horde + Pollinations) | ✅ Available | Zero-config, no auth required |
| Local Ollama fallback | ✅ Available | llama3.2:3b for when cloud is unavailable |

## Coming soon (Planned, not yet built)

| Feature | Status | Notes |
|---------|--------|-------|
| Per-source card range | ✅ Available | `cards_per_source_min/max` per notebook |
| Vault with 30-day auto-prune | ✅ Available | Soft-delete cards, hard prune after 30 days |
| Social media import | 🔲 Coming soon | Gmail, Instagram, TikTok, Pinterest |
| Podcast generation | 🔲 Coming soon | Multi-speaker audio from sources |
| Course management | 🔲 Coming soon | Structured course organization |
| Style scoring | 🔲 Coming soon | Stylometric fingerprinting |
| Model training tools | 🔲 Coming soon | Tiny training runs |
| Guided storytelling | 🔲 Coming soon | Interactive narrative sessions |

Items marked 🔲 are gated behind "Coming soon" in the sidebar and lead to placeholder pages. They are not part of the exam-prep core.

---

## Architecture

ON++ is designed to run on constrained hardware (tested on Snapdragon 429-class devices with 2–3 GB RAM):

- **Backend**: FastAPI on port 5055
- **Database**: SurrealDB on port 8000 (built-in vector search)
- **Frontend**: Next.js on port 8502
- **Local AI**: Ollama on port 11434 (llama3.2:3b fallback)
- **Cloud AI**: AI Horde + Pollinations (zero-config defaults)

The stack prioritizes the exam-prep loop: ingest → generate cards → review → chat. Non-core features (podcasts, socials, training, etc.) are honestly labeled "Coming soon" and don't clutter the critical path.

## Extension framework (Post-exam)

ON++ is designed to become independent of upstream. A Python entry-point–based extension system (`plugin.toml` manifest) lets users install capabilities with `pip install onpp-ext-<name>`. Extensions are discovered at startup and registered without modifying core code.

Planned extension tiers:
- **Capability**: New providers, embedding models, OCR backends
- **Extend**: New routes under existing prefixes, new DB fields
- **App**: Standalone routers with top-level URLs (e.g., socials dashboard)

The extension framework is post-exam. The current focus is the exam-prep loop.

---

## Quick start

### Prerequisites

- Python 3.10+ with `uv` or `pip`
- SurrealDB (Docker or binary)
- Ollama (optional, for local fallback)

### 1. Start SurrealDB

```bash
docker run -d --name surrealdb \
  -p 8000:8000 \
  surrealdb/surrealdb:latest \
  start --log info --user root --pass root rocksdb:/data
```

### 2. Start Ollama (optional, for local fallback)

```bash
ollama pull llama3.2:3b
ollama serve
```

### 3. Install ON++

```bash
pip install -e .
```

### 4. Configure encryption

Set `OPEN_NOTEBOOK_ENCRYPTION_KEY` to any secret string (required for API key encryption):

```bash
export OPEN_NOTEBOOK_ENCRYPTION_KEY=your-secret-key
```

### 5. Start the backend

```bash
cd /home/dev-sudo-senpai/open-notebook
.venv/bin/python run_api.py
```

The API will be available at `http://localhost:5055`. Health check:

```bash
curl http://localhost:5055/health
```

### 6. Start the frontend

```bash
cd frontend
npm install
npm run dev
```

The UI will be available at `http://localhost:8502`.

### 7. Auth

All API requests require a Bearer token. The default development token is:

```
Authorization: Bearer eeUf2oJkuQBT1ma9ngtNUfny1k6N
```

---

## Exam-prep workflow

1. **Create a notebook** for your course (e.g., "GTB204 Molecular Biology")
2. **Ingest sources** — add PDFs, lecture notes, or web links
3. **Generate flashcards** — AI creates cards from source text; adjust `cards_per_source_min/max` in notebook settings
4. **Review daily** — FSRS-5 schedules cards; grade them in the review queue
5. **Chat with sources** — ask questions about your materials with citations
6. **Backup regularly** — `onpp backup create --verify` saves to `~/.onpp/backups/`

---

## Honest UI

Features that aren't part of the exam-prep core are hidden behind "Coming soon" badges in the sidebar. Clicking one opens a placeholder page explaining the feature is planned. This keeps the interface focused on what actually works today.

---

## Contributing

ON++ is a personal study tool first, an extensible platform second. The extension framework (`pip install onpp-ext-<name>`) is the path to adding features without forking core. See `FORK.md` for the upstream relationship and sync policy.

---

## License

MIT — see [LICENSE](LICENSE) for details.
