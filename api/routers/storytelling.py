"""
Storytelling API router for ON++ podcasting.

Supports choice-based continuation storytelling with:
- Multiple characters with voice packs
- Morphisms (character transformations/states)
- Branching narrative (choice-based continuation)
- Media attachments (images, videos, audio)
- Story session tracking
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from loguru import logger
from pydantic import BaseModel, Field

from open_notebook.database.repository import ensure_record_id
from open_notebook.domain.story import (
    Story,
    StoryCharacter,
    StoryNode,
    StorySession,
)
from open_notebook.domain.storytelling import (
    StoryBeat as RegulatedStoryBeat,
)
from open_notebook.domain.storytelling import (
    StorySession as RegulatedStorySession,
)
from open_notebook.exceptions import InvalidInputError, NotFoundError
from open_notebook.services.storytelling_engine import StorytellingEngine

router = APIRouter(prefix="/storytelling", tags=["storytelling"])


# ── Request/Response models ─────────────────────────────────────────


class StoryCreate(BaseModel):
    title: str = Field(..., description="Story title")
    description: Optional[str] = Field(None, description="Story description")
    cover_image_url: Optional[str] = Field(None, description="Cover image URL")
    tags: List[str] = Field(default_factory=list, description="Story tags")


class StoryResponse(BaseModel):
    id: str
    title: str
    description: Optional[str]
    cover_image_url: Optional[str]
    current_node: Optional[str]
    is_published: bool
    tags: List[str]
    node_count: int
    created: Optional[str]
    updated: Optional[str]


class StoryUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    cover_image_url: Optional[str] = None
    is_published: Optional[bool] = None
    tags: Optional[List[str]] = None


class CharacterCreate(BaseModel):
    name: str = Field(..., description="Character name")
    description: Optional[str] = Field(None, description="Character description")
    voice_model: Optional[str] = Field(None, description="TTS model record ID")
    voice_pack: Optional[str] = Field(None, description="Custom voice pack name")
    image_url: Optional[str] = Field(None, description="Character portrait URL")
    morphisms: dict = Field(default_factory=dict, description="Morphism states")
    default_morphism: Optional[str] = Field(None, description="Default morphism")


class CharacterResponse(BaseModel):
    id: str
    name: str
    description: Optional[str]
    voice_model: Optional[str]
    voice_pack: Optional[str]
    image_url: Optional[str]
    morphisms: dict
    default_morphism: Optional[str]
    created: Optional[str]
    updated: Optional[str]


class NodeCreate(BaseModel):
    story_id: str = Field(..., description="Parent story record ID")
    title: str = Field(..., description="Node title")
    content: str = Field(..., description="Node content")
    character_id: Optional[str] = Field(None, description="Speaking character ID")
    character_morphism: Optional[str] = Field(None, description="Morphism state")
    image_url: Optional[str] = Field(None, description="Image URL")
    video_url: Optional[str] = Field(None, description="Video URL")
    audio_url: Optional[str] = Field(None, description="Audio URL")
    next_node: Optional[str] = Field(None, description="Next node ID")
    parent_node: Optional[str] = Field(None, description="Parent node ID")
    choices: List[dict] = Field(default_factory=list, description="Choice options")
    order_index: int = Field(0, description="Display order")
    is_start: bool = Field(False, description="Is starting node")


class NodeResponse(BaseModel):
    id: str
    story_id: str
    title: str
    content: str
    character_id: Optional[str]
    character_morphism: Optional[str]
    image_url: Optional[str]
    video_url: Optional[str]
    audio_url: Optional[str]
    next_node: Optional[str]
    parent_node: Optional[str]
    choices: List[dict]
    order_index: int
    is_start: bool
    created: Optional[str]
    updated: Optional[str]


class SessionCreate(BaseModel):
    story_id: str = Field(..., description="Story record ID")


class SessionResponse(BaseModel):
    id: str
    story_id: str
    current_node: Optional[str]
    visited_nodes: List[str]
    choices_made: dict
    is_completed: bool
    completed_at: Optional[str]
    total_seconds: int
    created: Optional[str]
    updated: Optional[str]


class ChoiceRequest(BaseModel):
    node_id: str = Field(..., description="Current node ID")
    choice_id: str = Field(..., description="Choice ID selected")


class ChoiceResponse(BaseModel):
    next_node: Optional[str]
    node: Optional[NodeResponse]
    message: str


# ── Stories ─────────────────────────────────────────────────────────


@router.post("/stories", response_model=StoryResponse)
async def create_story(story_data: StoryCreate):
    """Create a new story."""
    try:
        story = Story(
            title=story_data.title,
            description=story_data.description,
            cover_image_url=story_data.cover_image_url,
            tags=story_data.tags,
        )
        await story.save()
        return StoryResponse(
            id=str(story.id),
            title=story.title,
            description=story.description,
            cover_image_url=story.cover_image_url,
            current_node=story.current_node,
            is_published=story.is_published,
            tags=story.tags,
            node_count=story.node_count,
            created=str(story.created) if story.created else None,
            updated=str(story.updated) if story.updated else None,
        )
    except Exception as e:
        logger.error(f"Create story failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create story")


@router.get("/stories", response_model=List[StoryResponse])
async def list_stories():
    """List all stories."""
    try:
        stories = await Story.get_all(order_by="updated desc")
        return [
            StoryResponse(
                id=str(s.id),
                title=s.title,
                description=s.description,
                cover_image_url=s.cover_image_url,
                current_node=s.current_node,
                is_published=s.is_published,
                tags=s.tags,
                node_count=s.node_count,
                created=str(s.created) if s.created else None,
                updated=str(s.updated) if s.updated else None,
            )
            for s in stories
        ]
    except Exception as e:
        logger.error(f"List stories failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list stories")


@router.get("/stories/{story_id}", response_model=StoryResponse)
async def get_story(story_id: str):
    """Get a specific story."""
    try:
        story = await Story.get(story_id)
        return StoryResponse(
            id=str(story.id),
            title=story.title,
            description=story.description,
            cover_image_url=story.cover_image_url,
            current_node=story.current_node,
            is_published=story.is_published,
            tags=story.tags,
            node_count=story.node_count,
            created=str(story.created) if story.created else None,
            updated=str(story.updated) if story.updated else None,
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Story not found")


@router.put("/stories/{story_id}", response_model=StoryResponse)
async def update_story(story_id: str, story_data: StoryUpdate):
    """Update a story."""
    try:
        story = await Story.get(story_id)
        if story_data.title is not None:
            story.title = story_data.title
        if story_data.description is not None:
            story.description = story_data.description
        if story_data.cover_image_url is not None:
            story.cover_image_url = story_data.cover_image_url
        if story_data.is_published is not None:
            story.is_published = story_data.is_published
        if story_data.tags is not None:
            story.tags = story_data.tags
        await story.save()
        return StoryResponse(
            id=str(story.id),
            title=story.title,
            description=story.description,
            cover_image_url=story.cover_image_url,
            current_node=story.current_node,
            is_published=story.is_published,
            tags=story.tags,
            node_count=story.node_count,
            created=str(story.created) if story.created else None,
            updated=str(story.updated) if story.updated else None,
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Story not found")


@router.delete("/stories/{story_id}")
async def delete_story(story_id: str):
    """Delete a story and all its nodes."""
    try:
        story = await Story.get(story_id)
        await story.delete()
        return {"message": "Story deleted successfully"}
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Story not found")


# ── Characters ─────────────────────────────────────────────────────


@router.post("/characters", response_model=CharacterResponse)
async def create_character(char_data: CharacterCreate):
    """Create a new story character."""
    try:
        character = StoryCharacter(
            name=char_data.name,
            description=char_data.description,
            voice_model=char_data.voice_model,
            voice_pack=char_data.voice_pack,
            image_url=char_data.image_url,
            morphisms=char_data.morphisms,
            default_morphism=char_data.default_morphism,
        )
        await character.save()
        return CharacterResponse(
            id=str(character.id),
            name=character.name,
            description=character.description,
            voice_model=character.voice_model,
            voice_pack=character.voice_pack,
            image_url=character.image_url,
            morphisms=character.morphisms,
            default_morphism=character.default_morphism,
            created=str(character.created) if character.created else None,
            updated=str(character.updated) if character.updated else None,
        )
    except Exception as e:
        logger.error(f"Create character failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create character")


@router.get("/characters", response_model=List[CharacterResponse])
async def list_characters():
    """List all story characters."""
    try:
        characters = await StoryCharacter.get_all(order_by="name asc")
        return [
            CharacterResponse(
                id=str(c.id),
                name=c.name,
                description=c.description,
                voice_model=c.voice_model,
                voice_pack=c.voice_pack,
                image_url=c.image_url,
                morphisms=c.morphisms,
                default_morphism=c.default_morphism,
                created=str(c.created) if c.created else None,
                updated=str(c.updated) if c.updated else None,
            )
            for c in characters
        ]
    except Exception as e:
        logger.error(f"List characters failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list characters")


# ── Nodes ───────────────────────────────────────────────────────────


@router.post("/nodes", response_model=NodeResponse)
async def create_node(node_data: NodeCreate):
    """Create a new story node."""
    try:
        node = StoryNode(
            story_id=node_data.story_id,
            title=node_data.title,
            content=node_data.content,
            character_id=node_data.character_id,
            character_morphism=node_data.character_morphism,
            image_url=node_data.image_url,
            video_url=node_data.video_url,
            audio_url=node_data.audio_url,
            next_node=node_data.next_node,
            parent_node=node_data.parent_node,
            choices=node_data.choices,
            order_index=node_data.order_index,
            is_start=node_data.is_start,
        )
        await node.save()

        # Update story node count
        try:
            story = await Story.get(node_data.story_id)
            story.increment_node_count()
            await story.save()
        except NotFoundError:
            pass

        return NodeResponse(
            id=str(node.id),
            story_id=node.story_id,
            title=node.title,
            content=node.content,
            character_id=node.character_id,
            character_morphism=node.character_morphism,
            image_url=node.image_url,
            video_url=node.video_url,
            audio_url=node.audio_url,
            next_node=node.next_node,
            parent_node=node.parent_node,
            choices=node.choices,
            order_index=node.order_index,
            is_start=node.is_start,
            created=str(node.created) if node.created else None,
            updated=str(node.updated) if node.updated else None,
        )
    except Exception as e:
        logger.error(f"Create node failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create node")


@router.get("/stories/{story_id}/nodes", response_model=List[NodeResponse])
async def list_story_nodes(story_id: str):
    """List all nodes for a story."""
    try:
        from open_notebook.database.repository import repo_query

        results = await repo_query(
            "SELECT * FROM story_node WHERE story_id = $sid ORDER BY order_index ASC",
            {"sid": ensure_record_id(story_id)},
        )
        nodes = [StoryNode(**row) for row in results] if results else []
        return [
            NodeResponse(
                id=str(n.id),
                story_id=n.story_id,
                title=n.title,
                content=n.content,
                character_id=n.character_id,
                character_morphism=n.character_morphism,
                image_url=n.image_url,
                video_url=n.video_url,
                audio_url=n.audio_url,
                next_node=n.next_node,
                parent_node=n.parent_node,
                choices=n.choices,
                order_index=n.order_index,
                is_start=n.is_start,
                created=str(n.created) if n.created else None,
                updated=str(n.updated) if n.updated else None,
            )
            for n in nodes
        ]
    except Exception as e:
        logger.error(f"List story nodes failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list nodes")


@router.get("/nodes/{node_id}", response_model=NodeResponse)
async def get_node(node_id: str):
    """Get a specific story node."""
    try:
        node = await StoryNode.get(node_id)
        return NodeResponse(
            id=str(node.id),
            story_id=node.story_id,
            title=node.title,
            content=node.content,
            character_id=node.character_id,
            character_morphism=node.character_morphism,
            image_url=node.image_url,
            video_url=node.video_url,
            audio_url=node.audio_url,
            next_node=node.next_node,
            parent_node=node.parent_node,
            choices=node.choices,
            order_index=node.order_index,
            is_start=node.is_start,
            created=str(node.created) if node.created else None,
            updated=str(node.updated) if node.updated else None,
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Node not found")


# ── Sessions ───────────────────────────────────────────────────────


@router.post("/sessions", response_model=SessionResponse)
async def create_session(session_data: SessionCreate):
    """Create a new story session."""
    try:
        # Get the story's starting node
        story = await Story.get(session_data.story_id)
        from open_notebook.database.repository import repo_query

        start_nodes = await repo_query(
            "SELECT * FROM story_node WHERE story_id = $sid AND is_start = true LIMIT 1",
            {"sid": ensure_record_id(session_data.story_id)},
        )
        start_node_id = None
        if start_nodes:
            start_node_id = str(start_nodes[0]["id"])

        session = StorySession(
            story_id=session_data.story_id,
            current_node=start_node_id,
        )
        if start_node_id:
            session.visit_node(start_node_id)
        await session.save()

        return SessionResponse(
            id=str(session.id),
            story_id=session.story_id,
            current_node=session.current_node,
            visited_nodes=session.visited_nodes,
            choices_made=session.choices_made,
            is_completed=session.is_completed,
            completed_at=str(session.completed_at) if session.completed_at else None,
            total_seconds=session.total_seconds,
            created=str(session.created) if session.created else None,
            updated=str(session.updated) if session.updated else None,
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Story not found")
    except Exception as e:
        logger.error(f"Create session failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create session")


@router.get("/sessions/{session_id}", response_model=SessionResponse)
async def get_session(session_id: str):
    """Get a story session."""
    try:
        session = await StorySession.get(session_id)
        return SessionResponse(
            id=str(session.id),
            story_id=session.story_id,
            current_node=session.current_node,
            visited_nodes=session.visited_nodes,
            choices_made=session.choices_made,
            is_completed=session.is_completed,
            completed_at=str(session.completed_at) if session.completed_at else None,
            total_seconds=session.total_seconds,
            created=str(session.created) if session.created else None,
            updated=str(session.updated) if session.updated else None,
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Session not found")


@router.post("/sessions/{session_id}/choice", response_model=ChoiceResponse)
async def make_choice(session_id: str, choice_request: ChoiceRequest):
    """Make a choice at a story node and advance to the next node."""
    try:
        session = await StorySession.get(session_id)
        node = await StoryNode.get(choice_request.node_id)

        # Validate the choice exists
        choices = node.get_choices()
        choice = next((c for c in choices if c.get("id") == choice_request.choice_id), None)
        if not choice:
            raise HTTPException(status_code=400, detail="Invalid choice")

        # Record the choice
        session.make_choice(choice_request.node_id, choice_request.choice_id)

        # Determine next node
        target_node_id = choice.get("target_node") or node.next_node
        next_node = None
        if target_node_id:
            try:
                next_node = await StoryNode.get(target_node_id)
                session.visit_node(target_node_id)
            except NotFoundError:
                pass

        # Check if story is completed
        if not next_node:
            session.is_completed = True
            session.completed_at = datetime.now(timezone.utc)

        await session.save()

        return ChoiceResponse(
            next_node=target_node_id,
            node=NodeResponse(
                id=str(next_node.id),
                story_id=next_node.story_id,
                title=next_node.title,
                content=next_node.content,
                character_id=next_node.character_id,
                character_morphism=next_node.character_morphism,
                image_url=next_node.image_url,
                video_url=next_node.video_url,
                audio_url=next_node.audio_url,
                next_node=next_node.next_node,
                parent_node=next_node.parent_node,
                choices=next_node.choices,
                order_index=next_node.order_index,
                is_start=next_node.is_start,
                created=str(next_node.created) if next_node.created else None,
                updated=str(next_node.updated) if next_node.updated else None,
            ) if next_node else None,
            message="Choice recorded successfully",
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Session or node not found")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Make choice failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to process choice")


# ── JSON Export/Import (ink-style) ─────────────────────────────────


class StoryExport(BaseModel):
    story: dict
    characters: list[dict]
    nodes: list[dict]
    metadata: dict


class StoryImport(BaseModel):
    story: dict
    characters: list[dict]
    nodes: list[dict]


@router.get("/stories/{story_id}/export")
async def export_story(story_id: str):
    """Export a story as JSON (ink-compatible format)."""
    try:
        from open_notebook.database.repository import repo_query

        story = await Story.get(story_id)

        # Get characters
        char_results = await repo_query(
            "SELECT * FROM story_character ORDER BY name ASC"
        )
        characters = [
            {
                "id": str(c.get("id", "")),
                "name": c.get("name", ""),
                "description": c.get("description"),
                "voice_model": c.get("voice_model"),
                "voice_pack": c.get("voice_pack"),
                "image_url": c.get("image_url"),
                "morphisms": c.get("morphisms", {}),
                "default_morphism": c.get("default_morphism"),
            }
            for c in (char_results or [])
        ]

        # Get nodes for this story
        node_results = await repo_query(
            "SELECT * FROM story_node WHERE story_id = $sid ORDER BY order_index ASC",
            {"sid": ensure_record_id(story_id)},
        )
        nodes = [
            {
                "id": str(n.get("id", "")),
                "story_id": n.get("story_id", ""),
                "title": n.get("title", ""),
                "content": n.get("content", ""),
                "character_id": n.get("character_id"),
                "character_morphism": n.get("character_morphism"),
                "image_url": n.get("image_url"),
                "video_url": n.get("video_url"),
                "audio_url": n.get("audio_url"),
                "next_node": n.get("next_node"),
                "parent_node": n.get("parent_node"),
                "choices": n.get("choices", []),
                "order_index": n.get("order_index", 0),
                "is_start": n.get("is_start", False),
            }
            for n in (node_results or [])
        ]

        export_data = StoryExport(
            story={
                "id": str(story.id),
                "title": story.title,
                "description": story.description,
                "cover_image_url": story.cover_image_url,
                "is_published": story.is_published,
                "tags": story.tags,
                "node_count": story.node_count,
            },
            characters=characters,
            nodes=nodes,
            metadata={
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "format": "onnpp-story-v1",
                "version": "1.0",
            },
        )

        return JSONResponse(
            content=export_data.model_dump(),
            headers={
                "Content-Disposition": f'attachment; filename="story-{story_id}.json"'
            },
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Story not found")
    except Exception as e:
        logger.error(f"Export story failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to export story")


@router.post("/stories/import")
async def import_story(import_data: StoryImport):
    """Import a story from JSON (ink-compatible format)."""
    try:
        # Create the story
        story = Story(
            title=import_data.story.get("title", "Imported Story"),
            description=import_data.story.get("description"),
            cover_image_url=import_data.story.get("cover_image_url"),
            tags=import_data.story.get("tags", []),
        )
        await story.save()

        # Import characters
        char_id_map: dict[str, str] = {}
        for char_data in import_data.characters:
            character = StoryCharacter(
                name=char_data.get("name", "Unnamed Character"),
                description=char_data.get("description"),
                voice_model=char_data.get("voice_model"),
                voice_pack=char_data.get("voice_pack"),
                image_url=char_data.get("image_url"),
                morphisms=char_data.get("morphisms", {}),
                default_morphism=char_data.get("default_morphism"),
            )
            await character.save()
            old_id = char_data.get("id", "")
            new_id = str(character.id)
            if old_id:
                char_id_map[old_id] = new_id

        # Import nodes
        for node_data in import_data.nodes:
            # Remap character_id
            character_id = node_data.get("character_id")
            if character_id and character_id in char_id_map:
                node_data["character_id"] = char_id_map[character_id]

            node = StoryNode(
                story_id=str(story.id),
                title=node_data.get("title", "Untitled Node"),
                content=node_data.get("content", ""),
                character_id=node_data.get("character_id"),
                character_morphism=node_data.get("character_morphism"),
                image_url=node_data.get("image_url"),
                video_url=node_data.get("video_url"),
                audio_url=node_data.get("audio_url"),
                next_node=node_data.get("next_node"),
                parent_node=node_data.get("parent_node"),
                choices=node_data.get("choices", []),
                order_index=node_data.get("order_index", 0),
                is_start=node_data.get("is_start", False),
            )
            await node.save()

        # Update story node count
        story.node_count = len(import_data.nodes)
        await story.save()

        return {
            "story_id": str(story.id),
            "message": "Story imported successfully",
            "characters_imported": len(import_data.characters),
            "nodes_imported": len(import_data.nodes),
        }
    except Exception as e:
        logger.error(f"Import story failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to import story")


# ═════════════════════════════════════════════════════════════════════
# Regulated storytelling: spine + divert / jump + reconvergence (Commit 14)
# ═════════════════════════════════════════════════════════════════════


class RegulatedSessionCreate(BaseModel):
    notebook_id: str = Field(..., description="Notebook to ground the story in.")
    title: str = Field(..., description="Session title.")
    premise: str = Field(..., description="Story premise.")
    tone: str = Field("dramatic", description="educational | dramatic | investigative | sci-fi")


class RegulatedSessionResponse(BaseModel):
    id: str
    notebook_id: str
    title: str
    premise: str
    tone: str
    canon_anchors: List[dict]
    current_anchor_index: int
    active_beat_id: Optional[str]
    remaining_diversion_budget: int
    diversion_budget_max: int
    reconvergence_target_anchor_id: Optional[str]
    status: str


class RegulatedBeatResponse(BaseModel):
    id: Optional[str]
    session_id: str
    beat_type: str
    anchor_id: str
    branch_depth: int
    title: str
    narrative_text: str
    choices: List[dict]
    source_chunk_ids: List[str]
    telemetry: dict
    created: Optional[str]


class DivertRequest(BaseModel):
    custom_prompt: Optional[str] = Field(
        None, description="Free-form divert prompt."
    )
    choice_id: Optional[str] = Field(None, description="Spine choice that triggered the divert.")


class JumpRequest(BaseModel):
    target_anchor_id: str = Field(..., description="Canon anchor_id to jump to.")


def _session_response(session: RegulatedStorySession) -> RegulatedSessionResponse:
    return RegulatedSessionResponse(
        id=session.id,
        notebook_id=session.notebook_id,
        title=session.title,
        premise=session.premise,
        tone=session.tone,
        canon_anchors=session.canon_anchors,
        current_anchor_index=session.current_anchor_index,
        active_beat_id=session.active_beat_id,
        remaining_diversion_budget=session.remaining_diversion_budget,
        diversion_budget_max=session.diversion_budget_max,
        reconvergence_target_anchor_id=session.reconvergence_target_anchor_id,
        status=session.status,
    )


def _beat_response(beat: RegulatedStoryBeat) -> RegulatedBeatResponse:
    return RegulatedBeatResponse(
        id=beat.id,
        session_id=beat.session_id,
        beat_type=beat.beat_type,
        anchor_id=beat.anchor_id,
        branch_depth=beat.branch_depth,
        title=beat.title,
        narrative_text=beat.narrative_text,
        choices=beat.choices,
        source_chunk_ids=beat.source_chunk_ids,
        telemetry=beat.telemetry,
        created=beat.created.isoformat() if beat.created else None,
    )


@router.post("/sessions", response_model=dict)
async def create_regulated_session(payload: RegulatedSessionCreate):
    """Initialize a regulated storytelling session: generate canon anchors
    (spine) from the notebook's hierarchical_summary and persist the root
    spine beat."""
    try:
        session, root_beat = await StorytellingEngine.create_session(
            notebook_id=payload.notebook_id,
            title=payload.title,
            premise=payload.premise,
            tone=payload.tone,
        )
    except Exception as e:  # noqa: BLE001
        logger.error(f"Regulated session creation failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create storytelling session")
    return {
        "session": _session_response(session).model_dump(),
        "root_beat": _beat_response(root_beat).model_dump(),
    }


@router.get("/sessions", response_model=List[RegulatedSessionResponse])
async def list_regulated_sessions(notebook_id: Optional[str] = Query(None)):
    sessions = await StorytellingEngine.list_sessions(notebook_id=notebook_id)
    return [_session_response(s) for s in sessions]


@router.get("/sessions/{session_id}", response_model=RegulatedSessionResponse)
async def get_regulated_session(session_id: str):
    try:
        session = await StorytellingEngine.get_session(session_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Story session not found")
    return _session_response(session)


@router.get("/sessions/{session_id}/tree", response_model=List[RegulatedBeatResponse])
async def get_regulated_beat_tree(session_id: str):
    beats = await StorytellingEngine.get_beat_tree(session_id)
    return [_beat_response(b) for b in beats]


@router.post("/sessions/{session_id}/advance", response_model=dict)
async def advance_regulated_beat(session_id: str):
    try:
        session, beat = await StorytellingEngine.advance_beat(session_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Story session not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"session": _session_response(session).model_dump(), "beat": _beat_response(beat).model_dump()}


@router.post("/sessions/{session_id}/divert", response_model=dict)
async def divert_regulated_beat(session_id: str, payload: DivertRequest):
    try:
        session, beat = await StorytellingEngine.divert_beat(
            session_id, custom_prompt=payload.custom_prompt, choice_id=payload.choice_id
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Story session not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"session": _session_response(session).model_dump(), "beat": _beat_response(beat).model_dump()}


@router.post("/sessions/{session_id}/jump", response_model=dict)
async def jump_regulated_beat(session_id: str, payload: JumpRequest):
    try:
        session, beat = await StorytellingEngine.jump_beat(session_id, payload.target_anchor_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Story session not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"session": _session_response(session).model_dump(), "beat": _beat_response(beat).model_dump()}

