"""
Webhook router for ON++ orchestrator.

Receives webhooks from external services (GitHub, LMS, CI/CD, etc.) and
triggers lightflow workflows. All endpoints are unauthenticated by design
(webhooks use secret tokens in headers for verification) but can be
protected with API keys if needed.

Endpoints:
  POST /api/webhooks/github        - GitHub webhook (push, issues, etc.)
  POST /api/webhooks/lms           - LMS webhook (course published, etc.)
  POST /api/webhooks/generic       - Generic webhook (any service)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import subprocess
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request, Header
from loguru import logger

ONPP_ROOT = "/home/dev-sudo-senpai/open-notebook"

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def _verify_github_signature(
    payload_body: bytes, secret_token: str, signature_header: Optional[str]
) -> bool:
    """Verify GitHub webhook HMAC signature."""
    if not signature_header:
        return False
    try:
        sha_name, signature = signature_header.split("=", 1)
        if sha_name != "sha256":
            return False
        mac = hmac.new(
            secret_token.encode("utf-8"), payload_body, hashlib.sha256
        )
        return hmac.compare_digest(mac.hexdigest(), signature)
    except Exception:
        return False


async def _trigger_lightflow_workflow(
    workflow_name: str, log_id: str, payload: Optional[Dict[str, Any]] = None
) -> dict:
    """Trigger a lightflow workflow via the orchestrator CLI."""
    try:
        result = subprocess.run(
            [
                f"{ONPP_ROOT}/.venv/bin/python",
                "-m",
                "open_notebook.orchestrator.lightflow_runner",
                "start",
                workflow_name,
                log_id,
            ],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=ONPP_ROOT,
            env={
                **__import__("os").environ,
                "LIGHTFLOW_STATE_DIR": f"{ONPP_ROOT}/open_notebook/orchestrator/state",
            },
        )
        return {
            "workflow": workflow_name,
            "log_id": log_id,
            "exit_code": result.returncode,
            "stdout": result.stdout[:500] if result.stdout else "",
            "stderr": result.stderr[:500] if result.stderr else "",
        }
    except subprocess.TimeoutExpired:
        return {
            "workflow": workflow_name,
            "log_id": log_id,
            "exit_code": -1,
            "error": "Workflow trigger timed out",
        }
    except Exception as e:
        return {
            "workflow": workflow_name,
            "log_id": log_id,
            "exit_code": -1,
            "error": str(e)[:200],
        }


@router.post("/github")
async def github_webhook(
    request: Request,
    x_hub_signature_256: Optional[str] = Header(None),
    x_github_event: Optional[str] = Header(None),
    x_github_delivery: Optional[str] = Header(None),
):
    """GitHub webhook endpoint.

    Verifies HMAC signature (if GITHUB_WEBHOOK_SECRET is set) and triggers
    appropriate workflows based on event type.
    """
    body = await request.body()

    # Verify signature if secret is configured
    import os

    secret = os.environ.get("GITHUB_WEBHOOK_SECRET", "")
    if secret and not _verify_github_signature(body, secret, x_hub_signature_256):
        raise HTTPException(status_code=401, detail="Invalid GitHub signature")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    event = x_github_event or "unknown"
    delivery_id = x_github_delivery or "unknown"
    log_id = f"github-{delivery_id}"

    logger.info(f"GitHub webhook: event={event} delivery={delivery_id}")

    # Route events to workflows
    if event == "push":
        result = await _trigger_lightflow_workflow(
            "social-sync-to-course", log_id, {"source": "github", "event": event}
        )
    elif event == "issues":
        result = await _trigger_lightflow_workflow(
            "daily-digest", log_id, {"source": "github", "event": event}
        )
    else:
        result = {
            "workflow": None,
            "log_id": log_id,
            "message": f"Event '{event}' not handled",
        }

    return {
        "status": "accepted",
        "event": event,
        "delivery": delivery_id,
        "workflow_trigger": result,
    }


@router.post("/lms")
async def lms_webhook(
    request: Request,
    x_lms_signature: Optional[str] = Header(None),
):
    """LMS webhook endpoint.

    Receives course publication notifications from LMS platforms and
    triggers the course-published-to-lms workflow.
    """
    body = await request.body()

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    course_id = payload.get("course_id", "")
    event = payload.get("event", "course_published")
    log_id = f"lms-{course_id}-{event}"

    logger.info(f"LMS webhook: event={event} course_id={course_id}")

    if event == "course_published" and course_id:
        result = await _trigger_lightflow_workflow(
            "course-published-to-lms",
            log_id,
            {"course_id": course_id, "event": event},
        )
    else:
        result = {
            "workflow": None,
            "log_id": log_id,
            "message": f"Event '{event}' not handled or missing course_id",
        }

    return {
        "status": "accepted",
        "event": event,
        "course_id": course_id,
        "workflow_trigger": result,
    }


@router.post("/generic")
async def generic_webhook(
    request: Request,
    x_webhook_secret: Optional[str] = Header(None),
    x_workflow: Optional[str] = Header(None),
):
    """Generic webhook endpoint for any external service.

    Headers:
      X-Webhook-Secret: shared secret for verification
      X-Workflow: name of lightflow workflow to trigger

    Body: JSON payload passed to the workflow.
    """
    import os

    secret = os.environ.get("WEBHOOK_SECRET", "")
    if secret and x_webhook_secret != secret:
        raise HTTPException(status_code=401, detail="Invalid webhook secret")

    body = await request.body()
    try:
        payload = json.loads(body) if body else {}
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    workflow = x_workflow or "model-health-check"
    log_id = f"generic-{workflow}"

    logger.info(f"Generic webhook: workflow={workflow}")

    result = await _trigger_lightflow_workflow(workflow, log_id, payload)

    return {
        "status": "accepted",
        "workflow": workflow,
        "log_id": log_id,
        "workflow_trigger": result,
    }
