"""Attachment domain model — separate table from notebooks.

Tracks uploaded chat attachments (files, clipboard pastes) as standalone
records so they can be listed, read, renamed, and deleted independently of
any notebook. Attachments are stored as files on disk under the attachments
directory; this model holds metadata only (path, filename, mime type,
size, upload session link, orphaned flag, created timestamp).

Attachments are NOT part of the notebook database — they have their own
table (`attachments`) and lifecycle. Deleting an attachment removes the
record and attempts to unlink the underlying file. Attachments are global
and reusable across any ON++ session.
"""

import os
from datetime import datetime
from typing import ClassVar, Optional

from loguru import logger
from pydantic import Field, field_validator

from open_notebook.database.repository import ensure_record_id, repo_delete, repo_query
from open_notebook.domain.base import ObjectModel
from open_notebook.exceptions import (
    DatabaseOperationError,
    InvalidInputError,
    NotFoundError,
)


class Attachment(ObjectModel):
    """One record per uploaded chat attachment.

    Fields:
        file_path        — local absolute path to the stored file
        filename         — original filename
        mime_type        — MIME type (inferred from extension)
        file_size        — size in bytes
        upload_session_id — ON++ session id that uploaded this attachment
                            (source traceability; None if uploaded outside
                            a session, e.g. via clipboard)
        is_orphaned      — True when no active session references this
                            attachment; user decides whether to delete
        created          — timestamp when the record was created
    """

    table_name: ClassVar[str] = "attachments"

    file_path: str
    filename: str
    mime_type: str = "application/octet-stream"
    file_size: int = 0
    upload_session_id: Optional[str] = None
    is_orphaned: bool = False
    deprecated_at: Optional[datetime] = Field(
        None, description="Soft-delete marker; attachments with this set are hidden from normal reads"
    )

    @field_validator("file_path")
    @classmethod
    def _path_must_not_be_empty(cls, v: str) -> str:
        if not v.strip():
            raise InvalidInputError("Attachment file path cannot be empty")
        return v

    @field_validator("filename")
    @classmethod
    def _filename_must_not_be_empty(cls, v: str) -> str:
        if not v.strip():
            raise InvalidInputError("Attachment filename cannot be empty")
        return v

    @classmethod
    async def list_all(cls, include_deprecated: bool = False) -> list["Attachment"]:
        """Return all attachments, newest first.

        Args:
            include_deprecated: If False (default), excludes attachments
                with deprecated_at IS NOT NULL (soft-deleted by the
                attachment->source data migration).
        """
        try:
            if include_deprecated:
                result = await repo_query("SELECT * FROM attachments ORDER BY created DESC")
            else:
                result = await repo_query(
                    "SELECT * FROM attachments WHERE deprecated_at IS NULL ORDER BY created DESC"
                )
            # repo_query wraps SurrealDB results as [rows]; unwrap one level
            if isinstance(result, list) and len(result) == 1 and isinstance(result[0], list):
                result = result[0]
            return [Attachment(**row) for row in result] if result else []
        except Exception as e:
            logger.error(f"Error listing attachments: {e}")
            raise DatabaseOperationError(f"Failed to list attachments: {e}")

    @classmethod
    async def get_by_id(cls, attachment_id: str) -> Optional["Attachment"]:
        """Fetch a single attachment by its ON++ record id."""
        try:
            return await cls.get(attachment_id)
        except NotFoundError:
            return None
        except Exception as e:
            logger.error(f"Error fetching attachment {attachment_id}: {e}")
            raise DatabaseOperationError(f"Failed to fetch attachment: {e}")

    async def rename(self, new_filename: str) -> "Attachment":
        """Rename this attachment's display filename.

        The underlying file on disk is NOT renamed — only the record's
        display name changes. Returns the updated instance.
        """
        if not new_filename.strip():
            raise InvalidInputError("Attachment filename cannot be empty")
        self.filename = new_filename.strip()
        await self.save()
        return self

    async def mark_orphaned(self, orphaned: bool = True) -> None:
        """Mark this attachment as orphaned (no active session references it)."""
        self.is_orphaned = orphaned
        await self.save()

    async def delete(self) -> bool:
        """Delete this attachment record and attempt to unlink the file.

        Returns True if the record was deleted. File unlink failure is
        logged but does not prevent record deletion.
        """
        try:
            file_path = self.file_path
            await repo_delete(ensure_record_id(self.id or ""))
            # Attempt to unlink the underlying file (best effort).
            try:
                if file_path and os.path.exists(file_path):
                    os.unlink(file_path)
                    logger.info(f"Unlinked attachment file: {file_path}")
            except OSError as exc:
                logger.warning(f"Could not unlink attachment file {file_path}: {exc}")
            return True
        except NotFoundError:
            return False
        except Exception as e:  # noqa: BLE001
            logger.error(f"Error deleting attachment {self.id}: {e}")
            raise DatabaseOperationError(f"Failed to delete attachment: {e}")
