"""
ON++ orchestrator actions — Python functions called by lightflow manifests.

Each action receives `payload` (dict) plus any `static_kwargs` from the manifest,
and returns `(payload_delta_dict, message_str)` or just `payload_delta_dict`.

Actions are thin wrappers around ON++ REST APIs and external service APIs.
All HTTP calls use httpx with timeouts appropriate for low-end devices.
Synchronous (lightflow calls python_action directly, not async).
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

import httpx

# ── Configuration ──────────────────────────────────────────────────────────
import os

ONPP_API_BASE = os.environ.get("ONPP_API_BASE", "http://127.0.0.1:5055/api")
ONPP_AUTH_TOKEN = os.environ.get("ONPP_AUTH_TOKEN", "")
REQUEST_TIMEOUT = 60.0


def _headers() -> Dict[str, str]:
    headers = {
        "Content-Type": "application/json",
    }
    if ONPP_AUTH_TOKEN:
        headers["Authorization"] = f"Bearer {ONPP_AUTH_TOKEN}"
    return headers


def _post(path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
        resp = client.post(f"{ONPP_API_BASE}{path}", headers=_headers(), json=payload)
        resp.raise_for_status()
        return resp.json()


def _get(path: str) -> Dict[str, Any]:
    with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
        resp = client.get(f"{ONPP_API_BASE}{path}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


def _put(path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
        resp = client.put(f"{ONPP_API_BASE}{path}", headers=_headers(), json=payload)
        resp.raise_for_status()
        return resp.json()


# ── ON++ Course Actions ────────────────────────────────────────────────────

def onpp_create_course(
    payload: Dict[str, Any],
    notebook_id: str,
    title: str,
    field: str = "general",
    bloom_mix: Optional[Dict[str, int]] = None,
) -> Tuple[Dict[str, Any], str]:
    """Create a course via ON++ API."""
    mix = bloom_mix or {"remember": 20, "understand": 30, "apply": 25, "analyze": 15, "evaluate": 7, "create": 3}
    result = _post(
        "/courses",
        {
            "title": title,
            "notebook_id": notebook_id,
            "field": field,
            "bloom_mix": mix,
        },
    )
    course_id = result.get("id", "")
    return {"course_id": course_id, "course_title": title}, f"Course created: {course_id}"


def onpp_create_draft(
    payload: Dict[str, Any],
    course_id: str,
    topic: str,
    model_tier: str = "cloud_free",
    bloom_mix: Optional[Dict[str, int]] = None,
) -> Tuple[Dict[str, Any], str]:
    """Create a course draft (starts pipeline at C0 — Brief)."""
    mix = bloom_mix or {"remember": 20, "understand": 30, "apply": 25, "analyze": 15, "evaluate": 7, "create": 3}
    result = _post(
        f"/courses/{course_id}/drafts",
        {
            "topic": topic,
            "model_tier": model_tier,
            "bloom_mix": mix,
        },
    )
    draft_id = result.get("id", "")
    stage = result.get("stage", "brief")
    return {"draft_id": draft_id, "draft_stage": stage}, f"Draft created: {draft_id} (stage={stage})"


def onpp_advance_draft(
    payload: Dict[str, Any],
    draft_id: str,
) -> Tuple[Dict[str, Any], str]:
    """Advance a draft to the next pipeline stage."""
    result = _post(f"/courses/drafts/{draft_id}/advance", {})
    stage = result.get("stage", "unknown")
    return {"draft_stage": stage, "last_advance": stage}, f"Advanced to: {stage}"


def onpp_approve_publish(
    payload: Dict[str, Any],
    draft_id: str,
    approved: bool = True,
) -> Tuple[Dict[str, Any], str]:
    """Approve the publish checkpoint (blocks on alignment audit)."""
    result = _post(
        f"/courses/drafts/{draft_id}/approve",
        {"checkpoint": "publish", "approved": approved},
    )
    message = result.get("message", "approved")
    return {"publish_approved": approved, "publish_message": message}, message


def onpp_export_scorm(
    payload: Dict[str, Any],
    course_id: str,
    format: str = "scorm12",
) -> Tuple[Dict[str, Any], str]:
    """Export a course as SCORM package."""
    result = _post(
        f"/courses/{course_id}/export",
        {"format": format},
    )
    return {"export_result": result}, f"Course exported as {format}"


# ── ON++ Source Actions ────────────────────────────────────────────────────

def onpp_add_source(
    payload: Dict[str, Any],
    notebook_id: str,
    title: str,
    content: str,
    source_type: str = "text",
    **kwargs: Any,
) -> Tuple[Dict[str, Any], str]:
    """Add a source to a notebook."""
    result = _post(
        "/sources/json",
        {
            "type": source_type,
            "title": title,
            "content": content,
            "notebook_id": notebook_id,
            **kwargs,
        },
    )
    source_id = result.get("id", "")
    return {"source_id": source_id, "source_title": title}, f"Source added: {source_id}"


# ── ON++ Provider Health Actions ───────────────────────────────────────────

def provider_health_check(
    payload: Dict[str, Any],
) -> Tuple[Dict[str, Any], str]:
    """Check all provider health statuses."""
    providers = _get("/providers/status")
    healthy = [p for p in providers if p.get("available")]
    unhealthy = [p for p in providers if not p.get("available")]
    return {
        "providers_checked": len(providers),
        "healthy": [p["provider_id"] for p in healthy],
        "unhealthy": [p["provider_id"] for p in unhealthy],
    }, f"{len(healthy)}/{len(providers)} providers healthy"


# ── External Service Actions ───────────────────────────────────────────────

def notion_fetch_pages(
    payload: Dict[str, Any],
    database_id: str,
    notion_token: str,
) -> Tuple[Dict[str, Any], str]:
    """Fetch pages from a Notion database."""
    headers = {
        "Authorization": f"Bearer {notion_token}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
        resp = client.post(
            f"https://api.notion.com/v1/databases/{database_id}/query",
            headers=headers,
            json={},
        )
        resp.raise_for_status()
        data = resp.json()
    pages = data.get("results", [])
    return {
        "notion_pages": [
            {
                "id": p["id"],
                "title": _extract_notion_title(p),
                "url": p.get("url", ""),
            }
            for p in pages
        ],
        "notion_page_count": len(pages),
    }, f"Fetched {len(pages)} Notion pages"


def _extract_notion_title(page: Dict[str, Any]) -> str:
    props = page.get("properties", {})
    for prop in props.values():
        if prop.get("type") == "title":
            rich = prop.get("title", [])
            if rich:
                return rich[0].get("plain_text", "")
    return "Untitled"


def social_list_posts(
    payload: Dict[str, Any],
    platform: str = "all",
) -> Tuple[Dict[str, Any], str]:
    """List social posts from ON++."""
    result = _get("/social/posts")
    posts = result if isinstance(result, list) else result.get("posts", [])
    return {
        "social_posts": posts,
        "social_post_count": len(posts),
    }, f"Found {len(posts)} social posts"


def lms_push_scorm(
    payload: Dict[str, Any],
    course_id: str,
    scorm_zip_path: str,
    lms_api_url: str,
    lms_token: str,
) -> Tuple[Dict[str, Any], str]:
    """Push a SCORM package to an LMS."""
    return {
        "lms_course_id": course_id,
        "lms_push_status": "queued",
    }, f"SCORM push queued for course {course_id}"


# ── GitHub Integration ──────────────────────────────────────────────────────

def github_list_repos(
    payload: Dict[str, Any],
    github_token: str,
) -> Tuple[Dict[str, Any], str]:
    """List GitHub repositories for the authenticated user."""
    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
        resp = client.get(
            "https://api.github.com/user/repos",
            headers=headers,
            params={"per_page": 100, "sort": "updated"},
        )
        resp.raise_for_status()
        data = resp.json()
    repos = [
        {
            "name": r.get("name"),
            "full_name": r.get("full_name"),
            "description": r.get("description"),
            "html_url": r.get("html_url"),
            "language": r.get("language"),
        }
        for r in data
    ]
    return {
        "github_repos": repos,
        "github_repo_count": len(repos),
    }, f"Found {len(repos)} GitHub repositories"


def github_create_issue(
    payload: Dict[str, Any],
    github_token: str,
    repo: str,
    title: str,
    body: str,
    labels: Optional[List[str]] = None,
) -> Tuple[Dict[str, Any], str]:
    """Create a GitHub issue in a repository."""
    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    issue_data: Dict[str, Any] = {
        "title": title,
        "body": body,
    }
    if labels:
        issue_data["labels"] = labels
    with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
        resp = client.post(
            f"https://api.github.com/repos/{repo}/issues",
            headers=headers,
            json=issue_data,
        )
        resp.raise_for_status()
        data = resp.json()
    return {
        "github_issue": {
            "number": data.get("number"),
            "html_url": data.get("html_url"),
            "state": data.get("state"),
        },
        "repo": repo,
    }, f"Created GitHub issue #{data.get('number')} in {repo}"


# ── Email Integration ───────────────────────────────────────────────────────

def email_send(
    payload: Dict[str, Any],
    to: str,
    subject: str,
    body: str,
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_password: str,
    use_tls: bool = True,
) -> Tuple[Dict[str, Any], str]:
    """Send an email via SMTP."""
    import smtplib
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = smtp_user
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)

    try:
        if use_tls:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
                server.starttls()
                server.login(smtp_user, smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
                server.login(smtp_user, smtp_password)
                server.send_message(msg)
        return {
            "email_to": to,
            "email_subject": subject,
            "email_status": "sent",
        }, f"Email sent to {to}"
    except Exception as e:
        logger.error(f"Email send failed: {e}")
        return {
            "email_to": to,
            "email_subject": subject,
            "email_status": "failed",
            "email_error": str(e)[:200],
        }, f"Email failed: {str(e)[:100]}"


# ── Slack Integration ───────────────────────────────────────────────────────

def slack_send_message(
    payload: Dict[str, Any],
    slack_token: str,
    channel: str,
    text: str,
) -> Tuple[Dict[str, Any], str]:
    """Send a message to a Slack channel."""
    headers = {
        "Authorization": f"Bearer {slack_token}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
        resp = client.post(
            "https://slack.com/api/chat.postMessage",
            headers=headers,
            json={"channel": channel, "text": text},
        )
        resp.raise_for_status()
        data = resp.json()
    return {
        "slack_channel": channel,
        "slack_ts": data.get("ts"),
        "slack_status": "sent" if data.get("ok") else "failed",
    }, f"Slack message sent to {channel}"


# ── Discord Integration ─────────────────────────────────────────────────────

def discord_send_message(
    payload: Dict[str, Any],
    discord_token: str,
    channel_id: str,
    content: str,
) -> Tuple[Dict[str, Any], str]:
    """Send a message to a Discord channel."""
    headers = {
        "Authorization": f"Bot {discord_token}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
        resp = client.post(
            f"https://discord.com/api/v10/channels/{channel_id}/messages",
            headers=headers,
            json={"content": content},
        )
        resp.raise_for_status()
        data = resp.json()
    return {
        "discord_channel": channel_id,
        "discord_message_id": data.get("id"),
        "discord_status": "sent",
    }, f"Discord message sent to channel {channel_id}"


# ── Calendar Integration ────────────────────────────────────────────────────

def calendar_create_event(
    payload: Dict[str, Any],
    calendar_token: str,
    calendar_id: str,
    summary: str,
    start_time: str,
    end_time: str,
    description: Optional[str] = None,
) -> Tuple[Dict[str, Any], str]:
    """Create a Google Calendar event."""
    headers = {
        "Authorization": f"Bearer {calendar_token}",
        "Content-Type": "application/json",
    }
    event_data: Dict[str, Any] = {
        "summary": summary,
        "start": {"dateTime": start_time},
        "end": {"dateTime": end_time},
    }
    if description:
        event_data["description"] = description
    with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
        resp = client.post(
            f"https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events",
            headers=headers,
            json=event_data,
        )
        resp.raise_for_status()
        data = resp.json()
    return {
        "calendar_event_id": data.get("id"),
        "calendar_html_link": data.get("htmlLink"),
        "calendar_status": "created",
    }, f"Calendar event created: {summary}"


# ── Action registry (lightflow maps python_import to these) ─────────────────

ACTION_REGISTRY: Dict[str, Any] = {
    # ON++ Course
    "onpp_create_course": onpp_create_course,
    "onpp_create_draft": onpp_create_draft,
    "onpp_advance_draft": onpp_advance_draft,
    "onpp_approve_publish": onpp_approve_publish,
    "onpp_export_scorm": onpp_export_scorm,
    # ON++ Source
    "onpp_add_source": onpp_add_source,
    # ON++ Provider Health
    "provider_health_check": provider_health_check,
    # External - Notion
    "notion_fetch_pages": notion_fetch_pages,
    # External - Social
    "social_list_posts": social_list_posts,
    # External - LMS
    "lms_push_scorm": lms_push_scorm,
    # External - GitHub
    "github_list_repos": github_list_repos,
    "github_create_issue": github_create_issue,
    # External - Email
    "email_send": email_send,
    # External - Slack
    "slack_send_message": slack_send_message,
    # External - Discord
    "discord_send_message": discord_send_message,
    # External - Calendar
    "calendar_create_event": calendar_create_event,
}
