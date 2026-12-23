.PHONY: run check ruff lint api start-all stop-all status clean-cache test health

# Get version from pyproject.toml
VERSION := $(shell grep -m1 version pyproject.toml | cut -d'"' -f2)

# Backend port
BACKEND_PORT := 5055

# SQLite database path (embedded, no server)
ONPP_DB_PATH := $(HOME)/.local/share/onpp/onpp.db

# ── Lean stack targets (3GB SDM439 optimized) ───────────────────────────

# No SurRealDB — SQLite is embedded in the backend binary.
database:
	@echo "✅ SQLite embedded — no separate database server needed"
	@echo "   DB path: $(ONPP_DB_PATH)"

run:
	@echo "⚠️  Starting backend only. For full GUI, build Tauri:"
	@echo "   cd onpp-tauri && cargo tauri dev"
	uv run --env-file .env python -m uvicorn onpp_backend.src.main:app --host 0.0.0.0 --port $(BACKEND_PORT)

api:
	uv run --env-file .env python -m uvicorn onpp_backend.src.main:app --host 0.0.0.0 --port $(BACKEND_PORT)

start-all:
	@echo "🚀 Starting ON++ Lean Stack (SQLite + Ollama + FastAPI)"
	@echo "📊 SQLite: embedded (no server, DB at $(ONPP_DB_PATH))"
	@echo "🦙 Ollama: starting optional local LLM..."
	@if ! pgrep -f "ollama serve" >/dev/null 2>&1; then \
		nohup ollama serve > /tmp/opencode/ollama.log 2>&1 & \
		sleep 2; \
		echo "  ✅ Ollama started (port 11434)"; \
	else \
		echo "  ✅ Ollama already running"; \
	fi
	@echo "🔧 Starting API backend (port $(BACKEND_PORT))..."
	@uv run --env-file .env python -m uvicorn onpp_backend.src.main:app --host 0.0.0.0 --port $(BACKEND_PORT) > /tmp/opencode/backend.log 2>&1 &
	@sleep 3
	@echo "✅ All services started!"
	@echo "🔗 API: http://localhost:$(BACKEND_PORT)"
	@echo "📚 API Docs: http://localhost:$(BACKEND_PORT)/docs"
	@echo "🖥️  Tauri GUI: cd onpp-tauri && cargo tauri dev"

stop-all:
	@echo "🛑 Stopping all ON++ services..."
	@pkill -f "uvicorn onpp_backend" || true
	@pkill -f "ollama serve" || true
	@echo "✅ All services stopped!"

status:
	@echo "📊 ON++ Service Status:"
	@echo "Backend:"
	@pgrep -f "uvicorn onpp_backend" >/dev/null && echo "  ✅ Running (port $(BACKEND_PORT))" || echo "  ❌ Not running"
	@echo "Ollama (optional):"
	@pgrep -f "ollama serve" >/dev/null && echo "  ✅ Running (port 11434)" || echo "  ⚠️  Not running (local LLM unavailable)"
	@echo "SQLite DB:"
	@test -f "$(ONPP_DB_PATH)" && echo "  ✅ Exists: $(ONPP_DB_PATH)" || echo "  ⚠️  Not yet created (created on first backend start)"

test:
	uv run pytest tests/test_circuit_breaker_fail_fast.py \
		tests/test_cloud_parse.py \
		tests/test_attachment_await_regression.py \
		-v

health:
	bash open-notebook.sh health

# ── Cleanup ─────────────────────────────────────────────────────────────
clean-cache:
	@echo "🧹 Cleaning cache directories..."
	@find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
	@find . -name ".mypy_cache" -type d -exec rm -rf {} + 2>/dev/null || true
	@find . -name ".ruff_cache" -type d -exec rm -rf {} + 2>/dev/null || true
	@find . -name ".pytest_cache" -type d -exec rm -rf {} + 2>/dev/null || true
	@find . -name "*.pyc" -type f -delete 2>/dev/null || true
	@echo "✅ Cache directories cleaned!"

# ── Docker (optional, for deployment) ───────────────────────────────────
.PHONY: docker-build-local docker-buildx-prepare docker-buildx-clean

DOCKERHUB_IMAGE := lfnovo/open_notebook
GHCR_IMAGE := ghcr.io/lfnovo/open-notebook

docker-buildx-prepare:
	@docker buildx inspect multi-platform-builder >/dev/null 2>&1 || \
		docker buildx create --use --name multi-platform-builder --driver docker-container
	@docker buildx use multi-platform-builder

docker-buildx-clean:
	@echo "🧹 Cleaning up buildx builders..."
	@docker buildx rm multi-platform-builder 2>/dev/null || true
	@docker ps -a | grep buildx_buildkit | awk '{print $$1}' | xargs -r docker rm -f 2>/dev/null || true
	@echo "✅ Buildx cleanup complete!"

docker-build-local:
	@echo "🔨 Building ON++ lean production image..."
	docker build \
		-t $(DOCKERHUB_IMAGE):$(VERSION) \
		-t $(DOCKERHUB_IMAGE):local \
		.
	@echo "✅ Built $(DOCKERHUB_IMAGE):$(VERSION)"
	@echo "Run with: docker run -p 5055:5055 $(DOCKERHUB_IMAGE):local"
