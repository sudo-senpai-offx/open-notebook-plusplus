"""
Storytelling domain models for ON++ podcasting.

Supports choice-based continuation storytelling with:
- Multiple characters with voice packs
- Morphisms (character transformations/states)
- Branching narrative (choice-based continuation)
- Media attachments (images, videos, audio)
- Presentation-like storytelling flow
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, ClassVar, Dict, List, Optional

from pydantic import Field

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.base import ObjectModel


class StoryCharacter(ObjectModel):
    """
    A character in a story with voice and personality configuration.
    Supports multiple voice packs and morphisms (transformations).
    """

    table_name: ClassVar[str] = "story_character"
    nullable_fields: ClassVar[set[str]] = {
        "description",
        "voice_model",
        "voice_pack",
        "image_url",
    }

    name: str = Field(..., description="Character name")
    description: Optional[str] = Field(
        None, description="Character description/personality"
    )
    voice_model: Optional[str] = Field(
        None, description="TTS model record ID for this character"
    )
    voice_pack: Optional[str] = Field(
        None, description="Custom voice pack name for this character"
    )
    image_url: Optional[str] = Field(
        None, description="Character portrait/image URL"
    )
    # Morphisms: character states/transformations (e.g., "angry", "happy", "transformed")
    morphisms: Dict[str, Any] = Field(
        default_factory=dict,
        description="Morphism states: {morphism_name: {voice_pack, image_url, ...}}",
    )
    # Default morphism
    default_morphism: Optional[str] = Field(
        None, description="Default morphism state"
    )

    def get_morphism(self, name: str) -> Optional[Dict[str, Any]]:
        """Get a specific morphism configuration."""
        return self.morphisms.get(name)


class StoryNode(ObjectModel):
    """
    A node in a story - a single scene or segment with content and choices.
    Supports branching narrative through choice-based continuation.
    """

    table_name: ClassVar[str] = "story_node"
    nullable_fields: ClassVar[set[str]] = {
        "image_url",
        "video_url",
        "audio_url",
        "next_node",
        "parent_node",
    }

    story_id: str = Field(..., description="Parent story record ID")
    title: str = Field(..., description="Node title")
    content: str = Field(..., description="Node content (narrative text)")
    # Character speaking this node
    character_id: Optional[str] = Field(
        None, description="Character record ID speaking this node"
    )
    character_morphism: Optional[str] = Field(
        None, description="Morphism state for this node"
    )
    # Media attachments
    image_url: Optional[str] = Field(None, description="Image URL for this node")
    video_url: Optional[str] = Field(None, description="Video URL for this node")
    audio_url: Optional[str] = Field(None, description="Audio/voiceover URL")
    # Navigation
    next_node: Optional[str] = Field(
        None, description="Next node ID (for linear flow)"
    )
    parent_node: Optional[str] = Field(
        None, description="Parent node ID (for branching)"
    )
    # Choices for branching continuation
    choices: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Choice options: [{id, text, target_node, condition}]",
    )
    # Order within story
    order_index: int = Field(
        0, description="Display order within the story"
    )
    # Whether this is the starting node
    is_start: bool = Field(
        False, description="Whether this is the story's starting node"
    )
    # Divert/jump reconvergence (Batch 2 J3)
    # Spine nodes form the main linear path; branch nodes reconverge to a spine node
    is_spine: bool = Field(
        True, description="Whether this node is on the main spine (True) or a branch (False)"
    )
    branch_of: Optional[str] = Field(
        None, description="For branch nodes: which choice point node this branches from"
    )
    reconverges_to: Optional[str] = Field(
        None, description="For branch nodes: which spine node this branch reconverges to"
    )

    def get_choices(self) -> List[Dict[str, Any]]:
        """Get available choices from this node."""
        return self.choices or []


class Story(ObjectModel):
    """
    A complete story with multiple nodes, characters, and branching paths.
    Supports presentation-like storytelling with choice-based continuation.
    """

    table_name: ClassVar[str] = "story"
    nullable_fields: ClassVar[set[str]] = {
        "description",
        "cover_image_url",
        "current_node",
    }

    title: str = Field(..., description="Story title")
    description: Optional[str] = Field(None, description="Story description")
    cover_image_url: Optional[str] = Field(
        None, description="Story cover image URL"
    )
    # Current progress node (for story sessions)
    current_node: Optional[str] = Field(
        None, description="Current node ID in story session"
    )
    # Whether the story is published/complete
    is_published: bool = Field(
        False, description="Whether the story is published"
    )
    # Tags for categorization
    tags: List[str] = Field(
        default_factory=list, description="Story tags"
    )
    # Total nodes count
    node_count: int = Field(
        0, description="Total number of nodes in the story"
    )

    def increment_node_count(self) -> None:
        """Increment the node count."""
        self.node_count += 1


class StorySession(ObjectModel):
    """
    Tracks a user's progress through a story.
    Records which nodes have been visited and choices made.
    """

    table_name: ClassVar[str] = "story_session"
    nullable_fields: ClassVar[set[str]] = {
        "current_node",
        "completed_at",
    }

    story_id: str = Field(..., description="Parent story record ID")
    # Current position in the story
    current_node: Optional[str] = Field(
        None, description="Current node ID"
    )
    # Visited nodes in order
    visited_nodes: List[str] = Field(
        default_factory=list, description="List of visited node IDs"
    )
    # Choices made: {node_id: choice_id}
    choices_made: Dict[str, str] = Field(
        default_factory=dict, description="Choices made at each node"
    )
    # Completion status
    is_completed: bool = Field(
        False, description="Whether the story has been completed"
    )
    completed_at: Optional[datetime] = Field(
        None, description="When the story was completed"
    )
    # Total time spent
    total_seconds: int = Field(
        0, description="Total time spent in seconds"
    )

    def visit_node(self, node_id: str) -> None:
        """Mark a node as visited."""
        if node_id not in self.visited_nodes:
            self.visited_nodes.append(node_id)
        self.current_node = node_id

    def make_choice(self, node_id: str, choice_id: str) -> None:
        """Record a choice made at a node."""
        self.choices_made[node_id] = choice_id
