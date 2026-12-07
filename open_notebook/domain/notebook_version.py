"""Notebook Version History domain model (P2-1).

Stores immutable snapshots of notebook state for versioning, branching,
and rollback. Inspired by Vizier's versioned workflow model.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import ClassVar, List, Optional

from pydantic import BaseModel, Field

from open_notebook.database.repository import ensure_record_id, repo_query, repo_upsert
from open_notebook.domain.base import RecordModel
from open_notebook.exceptions import InvalidInputError, NotFoundError


class NotebookVersion(RecordModel):
    """An immutable snapshot of a notebook at a point in time."""

    table_name: ClassVar[str] = "notebook_version"
    record_id: ClassVar[str] = "open_notebook:notebook_versions"

    notebook_id: str
    version: int
    name: str
    description: Optional[str] = None
    archived: Optional[bool] = None
    field: Optional[str] = None
    expected_completion_duration: Optional[int] = None
    curated: Optional[bool] = None
    source_count: int = 0
    note_count: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    created_by: Optional[str] = None
    change_summary: Optional[str] = None
    parent_version: Optional[int] = None

    @classmethod
    async def list_for_notebook(
        cls, notebook_id: str
    ) -> List["NotebookVersion"]:
        """List all versions for a notebook, newest first."""
        try:
            rows = await repo_query(
                """
                SELECT * FROM notebook_version
                WHERE notebook_id = $nid
                ORDER BY version DESC
                """,
                {"nid": ensure_record_id(notebook_id)},
            ) or []
        except NotFoundError:
            return []
        return [cls(**row) for row in rows]

    @classmethod
    async def get_by_number(
        cls, notebook_id: str, version: int
    ) -> Optional["NotebookVersion"]:
        try:
            rows = await repo_query(
                """
                SELECT * FROM notebook_version
                WHERE notebook_id = $nid AND version = $ver
                """,
                {"nid": ensure_record_id(notebook_id), "ver": version},
            )
        except NotFoundError:
            return None
        if not rows:
            return None
        return cls(**rows[0])

    @classmethod
    async def get_latest_version_number(
        cls, notebook_id: str
    ) -> int:
        try:
            rows = await repo_query(
                """
                SELECT MAX(version) as max_ver FROM notebook_version
                WHERE notebook_id = $nid GROUP ALL
                """,
                {"nid": ensure_record_id(notebook_id)},
            )
        except NotFoundError:
            return 0
        if not rows or rows[0].get("max_ver") is None:
            return 0
        return int(rows[0]["max_ver"])

    async def save(self) -> str:
        data = self.model_dump(exclude={"id", "table_name", "record_id"})
        # Convert datetime to ISO string for storage
        if isinstance(data.get("created_at"), datetime):
            data["created_at"] = data["created_at"].isoformat()
        await repo_upsert("open_notebook", self.record_id, data)
        return self.record_id

    @classmethod
    async def create_snapshot(
        cls,
        notebook_id: str,
        name: str,
        description: Optional[str],
        archived: Optional[bool],
        field: Optional[str],
        expected_completion_duration: Optional[int],
        curated: Optional[bool],
        source_count: int,
        note_count: int,
        change_summary: Optional[str] = None,
        created_by: Optional[str] = None,
    ) -> "NotebookVersion":
        """Create a new version snapshot for a notebook."""
        latest = await cls.get_latest_version_number(notebook_id)
        new_version = latest + 1

        # Find the current latest version to set as parent
        parent_version = latest if latest > 0 else None

        snapshot = cls(
            notebook_id=notebook_id,
            version=new_version,
            name=name,
            description=description,
            archived=archived,
            field=field,
            expected_completion_duration=expected_completion_duration,
            curated=curated,
            source_count=source_count,
            note_count=note_count,
            created_by=created_by,
            change_summary=change_summary,
            parent_version=parent_version,
        )
        await snapshot.save()
        return snapshot

    async def restore_to_notebook(self) -> dict:
        """Restore this version's state to the notebook.

        Returns the updated notebook's id and the version restored.
        """
        from open_notebook.domain.notebook import Notebook

        nb = await Notebook.get(self.notebook_id)
        if not nb:
            raise NotFoundError(f"Notebook {self.notebook_id} not found")

        nb.name = self.name
        nb.description = self.description
        nb.archived = self.archived
        nb.field = self.field
        nb.expected_completion_duration = self.expected_completion_duration
        nb.curated = self.curated
        await nb.save()

        # Create a new version snapshot for the restore action
        await self.create_snapshot(
            notebook_id=self.notebook_id,
            name=self.name,
            description=self.description,
            archived=self.archived,
            field=self.field,
            expected_completion_duration=self.expected_completion_duration,
            curated=self.curated,
            source_count=self.source_count,
            note_count=self.note_count,
            change_summary=f"Restored from version {self.version}",
            created_by=self.created_by,
        )

        return {"notebook_id": self.notebook_id, "restored_version": self.version}
