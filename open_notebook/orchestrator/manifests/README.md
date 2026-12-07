# ON++ Orchestrator - Workflow Templates Reference
#
# This directory contains lightflow manifests (.yaml) for automated workflows.
#
# Workflows:
#   notion-to-course-draft.yaml   - Notion pages → ON++ course pipeline (C0-C5)
#   social-sync-to-course.yaml    - Social posts → ON++ sources
#   course-published-to-lms.yaml  - Published course → SCORM → LMS
#   source-ingest-pipeline.yaml   - New source → extract → embed → index
#   daily-digest.yaml             - Daily summary with approval gate
#   model-health-check.yaml       - Provider health monitoring (30min)
#
# Usage:
#   ./bin/onpp-orchestrator.sh run <workflow-name>
#   ./bin/onpp-orchestrator.sh watch          # Poll mode (cron replacement)
#
# Configuration:
#   Copy config/orchestrator.yaml.example to orchestrator.local.yaml
#   and fill in your API keys, tokens, and IDs.
#
# Environment variables (set in .env or export):
#   NOTION_TOKEN, NOTION_DATABASE_ID
#   ONPP_NOTEBOOK_ID, COURSE_TITLE
#   LMS_API_URL, LMS_TOKEN
#   SURREAL_USER, SURREAL_PASSWORD, OPEN_NOTEBOOK_ENCRYPTION_KEY
