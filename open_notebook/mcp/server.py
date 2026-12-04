"""
MCP (Model Context Protocol) server for ON++ course tools.

Exposes course generation capabilities to external AI agents and workflow
automation platforms (n8n, Pinokio, custom MCP clients).

Tools:
  course.create_draft    - Create a course brief draft
  course.advance         - Advance a draft to the next pipeline stage
  course.approve         - Approve a checkpoint (blocks on alignment audit)
  course.get_status      - Return course/draft stage, alignment report, defects
  course.export          - Export course to SCORM/PDF/HTML/Markdown
  course.resume_draft    - Resume an abandoned or superseded draft
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from loguru import logger

from open_notebook.domain.course import Course, CourseDraft
from open_notebook.course.alignment import audit_course
from open_notebook.course.bloom import validate_mix, preset_mix
from open_notebook.database.repository import repo_query
from open_notebook.exceptions import NotFoundError, InvalidInputError
from open_notebook.graphs.course import run_alignment_audit, publish_course
from open_notebook.export.scorm import build_scorm_package

# ── Tool schemas (JSON Schema for MCP) ─────────────────────────────────


COURSE_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "course.create_draft",
        "description": "Create a new course draft (starts pipeline at C0 — Brief).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "notebook_id": {
                    "type": "string",
                    "description": "Parent Notebook record ID (source grounding)",
                },
                "topic": {
                    "type": "string",
                    "description": "Course topic",
                },
                "audience": {
                    "type": "string",
                    "description": "Target audience (default: general)",
                    "default": "general",
                },
                "prior_knowledge": {
                    "type": "string",
                    "description": "Learner prior knowledge (default: beginner)",
                    "default": "beginner",
                },
                "bloom_mix": {
                    "type": "object",
                    "description": "Target Bloom mix (must sum to 100)",
                },
                "estimated_duration_days": {
                    "type": "integer",
                    "description": "Estimated completion days",
                },
                "model_tier": {
                    "type": "string",
                    "description": "cloud | local",
                    "default": "cloud",
                },
                "token_budget": {
                    "type": "integer",
                    "description": "Token budget for generation",
                    "default": 200000,
                },
            },
            "required": ["notebook_id", "topic"],
        },
    },
    {
        "name": "course.advance",
        "description": "Advance a draft to the next pipeline stage.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "draft_id": {
                    "type": "string",
                    "description": "CourseDraft record ID",
                },
            },
            "required": ["draft_id"],
        },
    },
    {
        "name": "course.approve",
        "description": "Approve a checkpoint. Runs alignment audit at publish stage.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "draft_id": {
                    "type": "string",
                    "description": "CourseDraft record ID",
                },
                "checkpoint": {
                    "type": "string",
                    "description": "Checkpoint name: brief|objectives|outline|lessons|assessments|publish",
                },
                "approved": {
                    "type": "boolean",
                    "description": "Whether to approve",
                    "default": True,
                },
            },
            "required": ["draft_id", "checkpoint"],
        },
    },
    {
        "name": "course.get_status",
        "description": "Get course or draft status, stage, alignment report, and defects.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "course_id": {
                    "type": "string",
                    "description": "Course record ID",
                },
                "draft_id": {
                    "type": "string",
                    "description": "CourseDraft record ID",
                },
            },
        },
    },
    {
        "name": "course.export",
        "description": "Export a published course to SCORM/PDF/HTML/Markdown.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "course_id": {
                    "type": "string",
                    "description": "Course record ID (must be published)",
                },
                "format": {
                    "type": "string",
                    "description": "scorm12 | scorm2004 | pdf | docx | html | markdown",
                    "default": "scorm12",
                },
            },
            "required": ["course_id"],
        },
    },
    {
        "name": "course.resume_draft",
        "description": "Resume an abandoned or superseded draft from its last stage.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "draft_id": {
                    "type": "string",
                    "description": "CourseDraft record ID",
                },
            },
            "required": ["draft_id"],
        },
    },
]

# ── Commit 20: full MCP toolset beyond courses ──
# Each tool delegates to open_notebook.services.parity so the REST API,
# MCP server, and CLI share one implementation.

PARITY_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "providers.health",
        "description": "Non-destructive provider health: circuit breaker, quota headroom, credential presence.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "settings.get",
        "description": "Read all settings with secrets masked (11 runtime-settings categories).",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "settings.update",
        "description": "Update settings. Secret fields: mask sentinel preserves existing secret, \"\" clears it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "patch": {
                    "type": "object",
                    "description": "Settings field/value pairs to update.",
                }
            },
            "required": ["patch"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sources.get_artifact",
        "description": "Fetch a source's multi-resolution artifacts (raw, dense_facts, hierarchical_summary).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_id": {
                    "type": "string",
                    "description": "Source record ID",
                },
                "tier": {
                    "type": "string",
                    "description": "Artifact tier: raw | dense_facts | hierarchical_summary",
                },
            },
            "required": ["source_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "transformations.run",
        "description": "Run a single regulated transformation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "template_id": {"type": "string"},
                "inputs": {
                    "type": "array",
                    "description": "Input chunks, each with text/chunk_id/source_id.",
                },
                "model_tier": {"type": "string", "default": "local"},
                "artifact_tier": {
                    "type": "string",
                    "description": "raw | dense_facts | hierarchical_summary | auto",
                },
                "source_id": {"type": "string"},
            },
            "required": ["template_id", "inputs"],
            "additionalProperties": False,
        },
    },
    {
        "name": "transformations.chain",
        "description": "Run a chain of transformations (output of one feeds the next).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "description": "Each step: {template_id, artifact_tier, ...}",
                },
                "inputs": {
                    "type": "array",
                    "description": "Initial input chunks.",
                },
                "model_tier": {"type": "string", "default": "local"},
            },
            "required": ["steps", "inputs"],
            "additionalProperties": False,
        },
    },
    {
        "name": "flashcards.due",
        "description": "Cards due for review (FSRS-aware, new_cards_per_day capped).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "notebook_id": {"type": "string"},
                "limit": {"type": "integer", "default": 50},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "flashcards.grade",
        "description": "Apply one FSRS-5 grade and persist the before/after snapshot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "card_id": {"type": "string"},
                "rating": {
                    "type": "string",
                    "description": "again | hard | good | easy",
                },
                "duration_ms": {"type": "integer", "default": 0},
            },
            "required": ["card_id", "rating"],
            "additionalProperties": False,
        },
    },
    {
        "name": "flashcards.analytics",
        "description": "Study analytics: due breakdown, forecast, retention, leeches.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "notebook_id": {"type": "string"},
                "leech_threshold": {"type": "integer"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "inbox.list",
        "description": "List inbox items, optionally filtered by channel and status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel": {"type": "string"},
                "status": {"type": "string"},
                "limit": {"type": "integer", "default": 50},
                "offset": {"type": "integer", "default": 0},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "inbox.sync_rss",
        "description": "Fetch an RSS/Atom feed and upsert entries into inbox_item.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "feed_url": {"type": "string"},
                "account_id": {"type": "string"},
            },
            "required": ["feed_url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "inbox.promote",
        "description": "Promote/triage an inbox item.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "string"},
                "notebook_id": {"type": "string"},
            },
            "required": ["item_id", "notebook_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "storytelling.step",
        "description": "Storytelling session/beat action: create, advance, divert, jump, get_session, list_sessions, get_beat_tree, create_beat.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "create | advance | divert | jump | get_session | list_sessions | get_beat_tree | create_beat",
                },
                "session_id": {"type": "string"},
                "notebook_id": {"type": "string"},
                "title": {"type": "string"},
                "premise": {"type": "string"},
                "tone": {"type": "string", "default": "dramatic"},
                "beat_id": {"type": "string"},
                "beat_type": {"type": "string", "default": "spine"},
                "summary": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "style.score",
        "description": "Score a draft against a style profile (hybrid stylometric + LLM).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile_id": {"type": "string"},
                "draft_text": {"type": "string"},
            },
            "required": ["profile_id", "draft_text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "style.calibrate",
        "description": "Re-calibrate a style profile from exemplar texts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile_id": {"type": "string"},
                "exemplar_texts": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "required": ["profile_id", "exemplar_texts"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sync.manifest",
        "description": "Export the full sync manifest to the sync directory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_runtime_settings": {
                    "type": "boolean",
                    "default": True,
                }
            },
            "additionalProperties": False,
        },
    },
]

MCP_TOOLS: List[Dict[str, Any]] = COURSE_TOOLS + PARITY_TOOLS


# ── Tool handlers ─────────────────────────────────────────────────────


async def handle_course_create_draft(args: Dict[str, Any]) -> Dict[str, Any]:
    """Create a course draft."""
    from open_notebook.domain.notebook import Notebook

    notebook_id = args["notebook_id"]
    topic = args["topic"]

    # Validate notebook
    await Notebook.get(notebook_id)

    bloom_mix = args.get("bloom_mix") or preset_mix("foundational")
    errors = validate_mix(bloom_mix)
    if errors:
        return {"error": f"Invalid bloom_mix: {', '.join(errors)}"}

    payload = {
        "course_title": topic,
        "course_description": "",
        "audience": args.get("audience", "general"),
        "prior_knowledge": args.get("prior_knowledge", "beginner"),
        "bloom_mix": bloom_mix,
        "estimated_duration_days": args.get("estimated_duration_days"),
        "notebook_id": notebook_id,
        "grounding_preference": "source_first",
        "key_concepts": [],
        "grounding_minimum_percent": 70,
    }

    draft = CourseDraft(
        course_id=None,
        stage="brief",
        payload=payload,
        version=1,
        status="draft",
    )
    await draft.save()

    return {
        "draft_id": str(draft.id),
        "stage": draft.stage,
        "status": draft.status,
        "payload": draft.payload,
        "message": "Draft created. Use course.advance to proceed through stages.",
    }


async def handle_course_advance(args: Dict[str, Any]) -> Dict[str, Any]:
    """Advance a draft to the next stage."""
    draft_id = args["draft_id"]
    draft = await CourseDraft.get(draft_id)

    from open_notebook.graphs.course import NEXT_STAGE

    current_stage = draft.stage
    if current_stage not in NEXT_STAGE:
        return {"error": f"Invalid stage: {current_stage}"}

    next_stage = NEXT_STAGE[current_stage]
    if next_stage is None:
        return {"error": "Draft is already at final stage"}

    draft.stage = next_stage
    draft.version = draft.version + 1
    await draft.save()

    updated = await CourseDraft.get(str(draft.id))
    return {
        "draft_id": str(updated.id),
        "stage": updated.stage,
        "next_stage": NEXT_STAGE.get(next_stage),
        "message": f"Advanced from {current_stage} to {next_stage}",
    }


async def handle_course_approve(args: Dict[str, Any]) -> Dict[str, Any]:
    """Approve a checkpoint."""
    draft_id = args["draft_id"]
    checkpoint = args["checkpoint"]
    approved = args.get("approved", True)

    from open_notebook.graphs.course import PIPELINE_STAGES, NEXT_STAGE

    if checkpoint not in PIPELINE_STAGES:
        return {"error": f"Invalid checkpoint: {checkpoint}"}

    draft = await CourseDraft.get(draft_id)

    if draft.stage != checkpoint:
        return {
            "error": f"Draft is at stage '{draft.stage}', not '{checkpoint}'",
        }

    if not approved:
        draft.status = "abandoned"
        await draft.save()
        return {"message": f"Checkpoint {checkpoint} rejected, draft abandoned"}

    draft.status = "approved"
    next_stage = NEXT_STAGE.get(checkpoint)
    draft.stage = next_stage or "publish"
    await draft.save()

    # If publishing, run alignment audit
    if next_stage is None:
        state = {
            "course_id": draft.course_id,
            "draft_id": str(draft.id),
            "stage": "publish",
            "payload": draft.payload,
            "version": draft.version,
            "status": draft.status,
            "alignment_report": draft.alignment_report,
            "model_tier": "cloud",
            "token_budget": 200000,
        }
        state = await run_alignment_audit(state)

        if not state["alignment_report"].passed:
            return {
                "error": "Alignment audit failed — cannot publish",
                "defects": state["alignment_report"].to_dict()["defects"],
            }

        state = await publish_course(state)
        updated = await CourseDraft.get(str(draft.id))
        return {
            "message": "Course published",
            "course_id": state.get("course_id"),
            "draft_id": str(updated.id),
            "alignment_report": state["alignment_report"].to_dict(),
        }

    updated = await CourseDraft.get(str(draft.id))
    return {
        "message": f"Checkpoint {checkpoint} approved",
        "draft_id": str(updated.id),
        "stage": updated.stage,
        "next_stage": NEXT_STAGE.get(updated.stage),
    }


async def handle_course_get_status(args: Dict[str, Any]) -> Dict[str, Any]:
    """Get course or draft status."""
    course_id = args.get("course_id")
    draft_id = args.get("draft_id")

    if draft_id:
        draft = await CourseDraft.get(draft_id)
        return {
            "draft_id": str(draft.id),
            "course_id": draft.course_id,
            "stage": draft.stage,
            "status": draft.status,
            "version": draft.version,
            "alignment_report": draft.alignment_report,
            "created": str(draft.created) if draft.created else None,
            "updated": str(draft.updated) if draft.updated else None,
        }

    if course_id:
        course = await Course.get(course_id)
        lessons = await course.get_lessons()
        assessments = await course.get_assessments()
        objectives = await course.get_objectives()
        return {
            "course_id": str(course.id),
            "title": course.title,
            "status": course.status,
            "field": course.field,
            "bloom_mix": course.bloom_mix,
            "grounding_minimum_percent": course.grounding_minimum_percent,
            "objective_count": len(objectives),
            "lesson_count": len(lessons),
            "assessment_count": len(assessments),
            "created": str(course.created) if course.created else None,
            "updated": str(course.updated) if course.updated else None,
        }

    return {"error": "Either course_id or draft_id must be provided"}


async def handle_course_export(args: Dict[str, Any]) -> Dict[str, Any]:
    """Export a published course."""
    course_id = args["course_id"]
    fmt = args.get("format", "scorm12")

    course = await Course.get(course_id)
    if course.status != "published":
        return {
            "error": f"Course is '{course.status}', must be 'published' to export",
        }

    lessons = await course.get_lessons()
    assessments = await course.get_assessments()

    zip_bytes = build_scorm_package(course, lessons, assessments, version=fmt)

    import base64

    return {
        "course_id": str(course.id),
        "format": fmt,
        "size_bytes": len(zip_bytes),
        "zip_base64": base64.b64encode(zip_bytes).decode("ascii"),
        "filename": f"{course.title}_{fmt}.zip",
        "message": f"Course exported as {fmt} package ({len(zip_bytes)} bytes)",
    }


async def handle_course_resume_draft(args: Dict[str, Any]) -> Dict[str, Any]:
    """Resume an abandoned or superseded draft."""
    draft_id = args["draft_id"]
    draft = await CourseDraft.get(draft_id)

    if draft.status not in ("abandoned", "superseded"):
        return {
            "error": f"Draft status is '{draft.status}', cannot resume",
        }

    draft.status = "draft"
    await draft.save()

    return {
        "draft_id": str(draft.id),
        "stage": draft.stage,
        "status": draft.status,
        "message": f"Draft resumed at stage {draft.stage}",
    }


# ── Commit 20: parity tool handlers ──


async def handle_providers_health(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import providers_health

    return await providers_health()


async def handle_settings_get(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import settings_get

    return await settings_get()


async def handle_settings_update(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import settings_update

    return await settings_update(args.get("patch", {}))


async def handle_sources_get_artifact(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import sources_artifacts

    return await sources_artifacts(
        source_id=args["source_id"], tier=args.get("tier")
    )


async def handle_transformations_run(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import transformations_run

    return await transformations_run(
        template_id=args["template_id"],
        inputs=args["inputs"],
        model_tier=args.get("model_tier", "local"),
        artifact_tier=args.get("artifact_tier"),
        source_id=args.get("source_id"),
    )


async def handle_transformations_chain(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import transformations_chain

    return await transformations_chain(
        steps=args["steps"],
        inputs=args["inputs"],
        model_tier=args.get("model_tier", "local"),
    )


async def handle_flashcards_due(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import flashcards_due

    cards = await flashcards_due(
        notebook_id=args.get("notebook_id"), limit=args.get("limit", 50)
    )
    return {"cards": cards, "count": len(cards)}


async def handle_flashcards_grade(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import flashcards_grade

    return await flashcards_grade(
        card_id=args["card_id"],
        rating=args["rating"],
        duration_ms=args.get("duration_ms", 0),
    )


async def handle_flashcards_analytics(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import flashcards_analytics

    return await flashcards_analytics(
        notebook_id=args.get("notebook_id"),
        leech_threshold=args.get("leech_threshold"),
    )


async def handle_inbox_list(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import inbox_list

    items = await inbox_list(
        channel=args.get("channel"),
        status=args.get("status"),
        limit=args.get("limit", 50),
        offset=args.get("offset", 0),
    )
    return {"items": items, "count": len(items)}


async def handle_inbox_sync_rss(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import inbox_sync_rss

    items = await inbox_sync_rss(
        feed_url=args["feed_url"], account_id=args.get("account_id")
    )
    return {"items": items, "count": len(items)}


async def handle_inbox_promote(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import inbox_promote

    return await inbox_promote(
        item_id=args["item_id"], notebook_id=args["notebook_id"]
    )


async def handle_storytelling_step(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import storytelling_session_action

    return await storytelling_session_action(
        action=args["action"],
        session_id=args.get("session_id"),
        notebook_id=args.get("notebook_id"),
        title=args.get("title"),
        premise=args.get("premise"),
        tone=args.get("tone", "dramatic"),
        beat_id=args.get("beat_id"),
        beat_type=args.get("beat_type", "spine"),
        summary=args.get("summary"),
        content=args.get("content"),
    )


async def handle_style_score(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import style_score

    return await style_score(
        profile_id=args["profile_id"], draft_text=args["draft_text"]
    )


async def handle_style_calibrate(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import style_calibrate

    return await style_calibrate(
        profile_id=args["profile_id"], exemplar_texts=args["exemplar_texts"]
    )


async def handle_sync_manifest(args: Dict[str, Any]) -> Dict[str, Any]:
    from open_notebook.services.parity import sync_export_manifest

    return await sync_export_manifest(
        include_runtime_settings=args.get("include_runtime_settings", True)
    )


# ── Dispatcher ────────────────────────────────────────────────────────


HANDLERS: Dict[str, Any] = {
    "course.create_draft": handle_course_create_draft,
    "course.advance": handle_course_advance,
    "course.approve": handle_course_approve,
    "course.get_status": handle_course_get_status,
    "course.export": handle_course_export,
    "course.resume_draft": handle_course_resume_draft,
    # Commit 20 parity tools
    "providers.health": handle_providers_health,
    "settings.get": handle_settings_get,
    "settings.update": handle_settings_update,
    "sources.get_artifact": handle_sources_get_artifact,
    "transformations.run": handle_transformations_run,
    "transformations.chain": handle_transformations_chain,
    "flashcards.due": handle_flashcards_due,
    "flashcards.grade": handle_flashcards_grade,
    "flashcards.analytics": handle_flashcards_analytics,
    "inbox.list": handle_inbox_list,
    "inbox.sync_rss": handle_inbox_sync_rss,
    "inbox.promote": handle_inbox_promote,
    "storytelling.step": handle_storytelling_step,
    "style.score": handle_style_score,
    "style.calibrate": handle_style_calibrate,
    "sync.manifest": handle_sync_manifest,
}


async def call_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Dispatch an MCP tool call."""
    handler = HANDLERS.get(name)
    if not handler:
        return {"error": f"Unknown tool: {name}"}
    try:
        return await handler(arguments)
    except NotFoundError as e:
        return {"error": str(e)}
    except InvalidInputError as e:
        return {"error": str(e)}
    except Exception as e:  # noqa: BLE001
        logger.exception(f"MCP tool {name} failed: {e}")
        return {"error": f"Internal error: {e}"}


def list_tools() -> List[Dict[str, Any]]:
    """Return the list of available MCP tools."""
    return MCP_TOOLS
