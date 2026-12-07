"""Notebook Templates domain model (P2-2).

A template defines a pre-configured notebook with default field, curated
flag, and a list of default transformations to apply when the notebook
is created from the template. Stored as open_notebook:* singletons.
"""

from __future__ import annotations

from typing import ClassVar, List, Optional

from pydantic import BaseModel, Field

from open_notebook.database.repository import ensure_record_id, repo_query, repo_upsert
from open_notebook.domain.base import RecordModel
from open_notebook.exceptions import InvalidInputError, NotFoundError


class NotebookTemplate(RecordModel):
    """A reusable template for creating notebooks."""

    table_name: ClassVar[str] = "notebook_template"
    record_id: ClassVar[str] = "open_notebook:notebook_templates"

    name: str
    description: Optional[str] = None
    field: Optional[str] = None
    curated: Optional[bool] = None
    expected_completion_duration: Optional[int] = None
    default_transformations: List[str] = Field(
        default_factory=list,
        description="Transformation IDs to apply by default",
    )
    is_builtin: bool = Field(
        False, description="Built-in templates cannot be deleted or modified"
    )

    @classmethod
    async def list_all(cls) -> List["NotebookTemplate"]:
        """List all notebook templates."""
        try:
            rows = await repo_query(
                "SELECT * FROM open_notebook:notebook_templates ORDER BY name"
            ) or []
        except Exception:
            # The record may not exist yet on a fresh install
            return []
        return [cls(**row) for row in rows]

    @classmethod
    async def get_by_id(cls, record_id: str) -> Optional["NotebookTemplate"]:
        try:
            rows = await repo_query(
                "SELECT * FROM $id WHERE type = $type",
                {"id": ensure_record_id(record_id), "type": "notebook_template"},
            )
        except NotFoundError:
            return None
        if not rows:
            return None
        return cls(**rows[0])

    async def save(self) -> str:
        data = self.model_dump(exclude={"id", "table_name", "record_id"})
        await repo_upsert("open_notebook", self.record_id, data)
        return self.record_id

    async def delete(self) -> bool:
        if self.is_builtin:
            raise InvalidInputError("Built-in templates cannot be deleted")
        try:
            await repo_query(
                "DELETE $id",
                {"id": ensure_record_id(self.record_id)},
            )
        except Exception:
            return False
        return True

    async def apply(self, notebook_name: str) -> dict:
        """Create a new notebook from this template.

        Returns the created notebook's id and name.
        """
        from open_notebook.domain.notebook import Notebook

        nb = Notebook(
            name=notebook_name or self.name,
            description=self.description,
            field=self.field,
            curated=self.curated,
            expected_completion_duration=self.expected_completion_duration,
        )
        await nb.save()
        return {"notebook_id": str(nb.id), "name": nb.name}
