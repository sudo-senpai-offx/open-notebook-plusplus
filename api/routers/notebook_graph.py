"""Notebook Graph API (P0-1: Graph Visualization).

Returns the full relational graph for a notebook: nodes (notebook, sources,
notes, insights, chat sessions) and edges (reference, artifact, source_link,
refers_to). Designed for force-directed graph visualization in the frontend.
"""

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.notebook import Notebook
from open_notebook.exceptions import NotFoundError, OpenNotebookError

router = APIRouter()


class GraphNode(BaseModel):
    id: str
    label: str
    type: str  # "notebook" | "source" | "note" | "insight" | "chat_session"
    subtitle: Optional[str] = None
    color: Optional[str] = None


class GraphEdge(BaseModel):
    source: str
    target: str
    label: str  # edge type: "contains", "cites", "generated-from", "references", "links-to"
    type: str   # "reference" | "artifact" | "source_link" | "refers_to"


class GraphResponse(BaseModel):
    notebook_id: str
    notebook_name: str
    nodes: List[GraphNode]
    edges: List[GraphEdge]


@router.get("/notebooks/{notebook_id}/graph", response_model=GraphResponse)
async def get_notebook_graph(notebook_id: str):
    """Return the complete relational graph for a notebook.

    Nodes:
      - notebook (the center)
      - sources linked to this notebook (reference + source_link edges)
      - notes linked to this notebook (artifact edges)
      - insights attached to those sources
      - chat sessions referring to this notebook (refers_to edges)

    Edges carry a `label` describing the relationship type for the
    frontend to render (e.g. "contains", "cites", "generated-from").
    """
    try:
        notebook = await Notebook.get(notebook_id)
        if not notebook:
            raise HTTPException(status_code=404, detail="Notebook not found")
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except OpenNotebookError:
        raise

    nb_id = ensure_record_id(notebook_id)
    nodes: Dict[str, GraphNode] = {}
    edges: List[GraphEdge] = []

    # ── Notebook node (center) ──
    nodes[str(notebook.id)] = GraphNode(
        id=str(notebook.id),
        label=notebook.name or "Untitled Notebook",
        type="notebook",
        subtitle=notebook.description,
        color="#10b981",  # teal
    )

    # ── Sources (reference edges: source → notebook) ──
    try:
        source_rows = await repo_query(
            """
            SELECT in AS source_id
            FROM reference
            WHERE out = $notebook_id
            """,
            {"notebook_id": nb_id},
        ) or []
    except Exception as e:
        logger.error(f"Error fetching reference edges for notebook {notebook_id}: {e}")
        source_rows = []

    for row in source_rows:
        sid = str(row.get("source_id") or "")
        if not sid or sid in nodes:
            continue
        try:
            source = await Source_get(sid)
        except Exception:
            continue
        if not source:
            continue
        nodes[sid] = GraphNode(
            id=sid,
            label=source.title or "Untitled source",
            type="source",
            subtitle=source.mime_type,
            color="#3b82f6",  # blue
        )
        edges.append(
            GraphEdge(
                source=sid,
                target=str(notebook.id),
                label="contains",
                type="reference",
            )
        )

    # ── Cross-notebook source links (source_link edges) ──
    try:
        link_rows = await repo_query(
            """
            SELECT out AS source_id
            FROM source_link
            WHERE in = $notebook_id
            """,
            {"notebook_id": nb_id},
        ) or []
    except Exception as e:
        logger.error(f"Error fetching source_link edges for notebook {notebook_id}: {e}")
        link_rows = []

    for row in link_rows:
        sid = str(row.get("source_id") or "")
        if not sid or sid in nodes:
            continue
        try:
            source = await Source_get(sid)
        except Exception:
            continue
        if not source:
            continue
        owner_nb = str(source.notebook_id or "") if source.notebook_id else ""
        nodes[sid] = GraphNode(
            id=sid,
            label=source.title or "Untitled source",
            type="source",
            subtitle=f"Linked from {owner_nb or 'another notebook'}",
            color="#6366f1",  # indigo (different from owned sources)
        )
        edges.append(
            GraphEdge(
                source=sid,
                target=str(notebook.id),
                label="links-to",
                type="source_link",
            )
        )

    # ── Notes (artifact edges: note → notebook) ──
    try:
        note_rows = await repo_query(
            """
            SELECT in AS note_id
            FROM artifact
            WHERE out = $notebook_id
            """,
            {"notebook_id": nb_id},
        ) or []
    except Exception as e:
        logger.error(f"Error fetching artifact edges for notebook {notebook_id}: {e}")
        note_rows = []

    for row in note_rows:
        nid = str(row.get("note_id") or "")
        if not nid or nid in nodes:
            continue
        try:
            note = await Note_get(nid)
        except Exception:
            continue
        if not note:
            continue
        nodes[nid] = GraphNode(
            id=nid,
            label=note.title or "Untitled note",
            type="note",
            subtitle=note.note_type or "note",
            color="#22c55e",  # green
        )
        edges.append(
            GraphEdge(
                source=nid,
                target=str(notebook.id),
                label="contains",
                type="artifact",
            )
        )

    # ── Insights (attached to sources in this notebook) ──
    source_ids = [nid for nid, node in nodes.items() if node.type == "source"]
    for sid in source_ids:
        try:
            insight_rows = await repo_query(
                "SELECT id, insight_type, content FROM source_insight WHERE source = $sid",
                {"sid": ensure_record_id(sid)},
            ) or []
        except Exception as e:
            logger.warning(f"Error fetching insights for source {sid}: {e}")
            insight_rows = []

        for row in insight_rows:
            iid = str(row.get("id") or "")
            if not iid or iid in nodes:
                continue
            content = row.get("content") or ""
            nodes[iid] = GraphNode(
                id=iid,
                label=f"{row.get('insight_type') or 'Insight'}",
                type="insight",
                subtitle=(content[:60] + "…") if len(content) > 60 else content,
                color="#a855f7",  # purple
            )
            edges.append(
                GraphEdge(
                    source=sid,
                    target=iid,
                    label="generated-from",
                    type="insight_of",
                )
            )

    # ── Chat sessions (refers_to edges: chat_session → notebook) ──
    try:
        chat_rows = await repo_query(
            """
            SELECT in AS session_id
            FROM refers_to
            WHERE out = $notebook_id
            """,
            {"notebook_id": nb_id},
        ) or []
    except Exception as e:
        logger.error(f"Error fetching refers_to edges for notebook {notebook_id}: {e}")
        chat_rows = []

    for row in chat_rows:
        cid = str(row.get("session_id") or "")
        if not cid or cid in nodes:
            continue
        try:
            session = await ChatSession_get(cid)
        except Exception:
            continue
        if not session:
            continue
        nodes[cid] = GraphNode(
            id=cid,
            label=session.title or "Untitled chat",
            type="chat_session",
            subtitle="conversation",
            color="#f59e0b",  # amber
        )
        edges.append(
            GraphEdge(
                source=cid,
                target=str(notebook.id),
                label="references",
                type="refers_to",
            )
        )

    return GraphResponse(
        notebook_id=str(notebook.id),
        notebook_name=notebook.name or "Untitled Notebook",
        nodes=list(nodes.values()),
        edges=edges,
    )


# ── Helpers (avoid circular imports) ──


async def Source_get(source_id: str):
    from open_notebook.domain.notebook import Source

    try:
        return await Source.get(source_id)
    except Exception:
        return None


async def Note_get(note_id: str):
    from open_notebook.domain.notebook import Note

    try:
        return await Note.get(note_id)
    except Exception:
        return None


async def ChatSession_get(session_id: str):
    from open_notebook.domain.notebook import ChatSession

    try:
        return await ChatSession.get(session_id)
    except Exception:
        return None
