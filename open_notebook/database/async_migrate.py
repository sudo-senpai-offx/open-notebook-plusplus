"""
Async migration system for SurrealDB using the official Python client.
Based on patterns from sblpy migration system.
"""

from typing import List

from loguru import logger

from .repository import db_connection, repo_query


class AsyncMigration:
    """
    Handles individual migration operations with async support.
    """

    def __init__(self, sql: str) -> None:
        """Initialize migration with SQL content."""
        self.sql = sql

    @classmethod
    def from_file(cls, file_path: str) -> "AsyncMigration":
        """Create migration from SQL file."""
        with open(file_path, "r", encoding="utf-8") as file:
            raw_content = file.read()
            # Clean up SQL content
            lines = []
            for line in raw_content.split("\n"):
                line = line.strip()
                if line and not line.startswith("--"):
                    lines.append(line)
            sql = " ".join(lines)
            return cls(sql)

    async def run(self, bump: bool = True) -> None:
        """Run the migration.

        Individual SurrealQL statements are executed one at a time. If a
        statement fails (e.g. an index on a field that doesn't exist yet on
        this SurrealDB version), it is logged and skipped rather than failing
        the entire migration — a single broken index definition must not
        prevent the application from starting.
        """
        try:
            async with db_connection() as connection:
                statements = self._split_surrealql(self.sql)
                for stmt in statements:
                    try:
                        await connection.query(stmt)
                    except Exception as stmt_exc:  # noqa: BLE001
                        logger.warning(
                            f"Migration statement skipped: {str(stmt_exc)}"
                        )

            if bump:
                await bump_version()
            else:
                await lower_version()

        except Exception as e:
            logger.error(f"Migration failed: {str(e)}")
            raise

    @staticmethod
    def _split_surrealql(sql: str) -> List[str]:
        """Split SurrealQL into individual statements, respecting brace blocks.

        SurrealDB 4.x accepts only one statement per query call. We split on
        semicolons that are NOT inside `{ }` blocks, so that multi-statement
        blocks like DEFINE FUNCTION ... { ... } are executed as a single unit.
        """
        statements: List[str] = []
        current: List[str] = []
        depth = 0
        for ch in sql:
            if ch == "{":
                depth += 1
                current.append(ch)
            elif ch == "}":
                depth -= 1
                current.append(ch)
            elif ch == ";" and depth == 0:
                stmt = "".join(current).strip()
                if stmt:
                    statements.append(stmt)
                current = []
            else:
                current.append(ch)
        # Final statement (no trailing semicolon)
        stmt = "".join(current).strip()
        if stmt:
            statements.append(stmt)
        return statements


class AsyncMigrationRunner:
    """
    Handles running multiple migrations in sequence.
    """

    def __init__(
        self,
        up_migrations: List[AsyncMigration],
        down_migrations: List[AsyncMigration],
    ) -> None:
        """Initialize runner with migration lists."""
        self.up_migrations = up_migrations
        self.down_migrations = down_migrations

    async def run_all(self) -> None:
        """Run all pending up migrations."""
        current_version = await get_latest_version()

        for i in range(current_version, len(self.up_migrations)):
            logger.info(f"Running migration {i + 1}")
            await self.up_migrations[i].run(bump=True)

    async def run_one_up(self) -> None:
        """Run one up migration."""
        current_version = await get_latest_version()

        if current_version < len(self.up_migrations):
            logger.info(f"Running migration {current_version + 1}")
            await self.up_migrations[current_version].run(bump=True)

    async def run_one_down(self) -> None:
        """Run one down migration."""
        current_version = await get_latest_version()

        if current_version > 0:
            logger.info(f"Rolling back migration {current_version}")
            await self.down_migrations[current_version - 1].run(bump=False)


class AsyncMigrationManager:
    """
    Main migration manager with async support.

    Migration numbering:
      - Version 1  = 1.baseline.surrealql (consolidates legacy migrations 1-91)
      - Version 2+ = new delta migrations (open_notebook/database/migrations/2.surrealql, etc.)

    Upgrade path from legacy databases (versions 1-91):
      - The baseline schema is already applied by the old migrations.
      - We mark version 1 as applied and skip to any new deltas.
      - For databases at versions 1-90, archive migrations are run first
        to bring the schema up to date before marking the baseline as applied.
    """

    BASELINE_VERSION = 91  # legacy version number that baseline replaces
    BASELINE_FILE = "open_notebook/database/migrations/1.baseline.surrealql"
    ARCHIVE_DIR = "open_notebook/database/migrations/.archive"

    def __init__(self):
        """Initialize migration manager with baseline + new deltas."""
        self.baseline_migration = AsyncMigration.from_file(self.BASELINE_FILE)
        # New delta migrations start at version 2 (index 1 in up_migrations).
        # Currently there are no new deltas; add them here as they are created.
        self.up_migrations = [
            self.baseline_migration,  # index 0 -> version 1 (baseline)
            AsyncMigration.from_file(
                "open_notebook/database/migrations/2.notebook_fsrs_params.surrealql"
            ),  # index 1 -> version 2 (notebook FSRS params)
            AsyncMigration.from_file(
                "open_notebook/database/migrations/3.source_insight_provider_telemetry.surrealql"
            ),  # index 2 -> version 3 (source_insight provider telemetry)
            AsyncMigration.from_file(
                "open_notebook/database/migrations/4.runtime_error_table.surrealql"
            ),  # index 3 -> version 4 (runtime_error table for error capture)
            AsyncMigration.from_file(
                "open_notebook/database/migrations/5.bulk_operations.surrealql"
            ),  # index 4 -> version 5 (bulk_operation table for undo support)
            AsyncMigration.from_file(
                "open_notebook/database/migrations/6.notebook_card_range.surrealql"
            ),  # index 5 -> version 6 (notebook card generation range)
            AsyncMigration.from_file(
                "open_notebook/database/migrations/7.vault_deleted_reason.surrealql"
            ),  # index 6 -> version 7 (vault deleted_reason field)
            AsyncMigration.from_file(
                "open_notebook/database/migrations/8.source_extraction_coverage.surrealql"
            ),  # index 7 -> version 8 (source extraction observability fields)
            AsyncMigration.from_file(
                "open_notebook/database/migrations/9.canonical_text.surrealql"
            ),  # index 8 -> version 9 (canonical_text field)
            AsyncMigration.from_file(
                "open_notebook/database/migrations/10.command_missing_fields.surrealql"
            ),  # index 9 -> version 10 (command missing fields)
            AsyncMigration.from_file(
                "open_notebook/database/migrations/11.command_progress_stage.surrealql"
            ),  # index 10 -> version 11 (command progress and stage fields)
        ]
        self.down_migrations = [
            # Down migrations for the baseline are not supported (baseline is
            # a one-way consolidation). Down migrations for new deltas go here.
            AsyncMigration.from_file(
                "open_notebook/database/migrations/2.notebook_fsrs_params_down.surrealql"
            ),  # index 1 -> version 2 down
            AsyncMigration.from_file(
                "open_notebook/database/migrations/3.source_insight_provider_telemetry_down.surrealql"
            ),  # index 2 -> version 3 down
            AsyncMigration.from_file(
                "open_notebook/database/migrations/4.runtime_error_table_down.surrealql"
            ),  # index 3 -> version 4 down
            AsyncMigration.from_file(
                "open_notebook/database/migrations/5.bulk_operations_down.surrealql"
            ),  # index 4 -> version 5 down
            AsyncMigration.from_file(
                "open_notebook/database/migrations/6.notebook_card_range_down.surrealql"
            ),  # index 5 -> version 6 down
            AsyncMigration.from_file(
                "open_notebook/database/migrations/7.vault_deleted_reason_down.surrealql"
            ),  # index 6 -> version 7 down
            AsyncMigration.from_file(
                "open_notebook/database/migrations/8.source_extraction_coverage_down.surrealql"
            ),  # index 7 -> version 8 down
            AsyncMigration.from_file(
                "open_notebook/database/migrations/10.command_missing_fields_down.surrealql"
            ),  # index 9 -> version 10 down
            AsyncMigration.from_file(
                "open_notebook/database/migrations/11.command_progress_stage_down.surrealql"
            ),  # index 10 -> version 11 down
        ]
        self.runner = AsyncMigrationRunner(
            up_migrations=self.up_migrations,
            down_migrations=self.down_migrations,
        )

    async def _run_archive_migration(self, version: int) -> None:
        """Run a single archived legacy migration by version number."""
        up_path = f"{self.ARCHIVE_DIR}/{version}.surrealql"
        down_path = f"{self.ARCHIVE_DIR}/{version}_down.surrealql"
        import os

        if not os.path.exists(up_path):
            logger.warning(f"Archive migration {version} not found at {up_path}")
            return
        migration = AsyncMigration.from_file(up_path)
        await migration.run(bump=True)

    async def _ensure_version(self, version: int) -> None:
        """Ensure a version entry exists in _sbl_migrations (idempotent)."""
        try:
            await repo_query("DEFINE TABLE IF NOT EXISTS _sbl_migrations SCHEMAFULL;")
            await repo_query(
                "DEFINE FIELD IF NOT EXISTS version ON _sbl_migrations TYPE int;"
            )
            await repo_query(
                "DEFINE FIELD IF NOT EXISTS applied_at ON _sbl_migrations TYPE datetime;"
            )
            # Check if version already exists before creating (avoids ERROR log)
            existing = await repo_query(
                f"SELECT version FROM _sbl_migrations WHERE version = {version};"
            )
            if not existing:
                await repo_query(
                    f"CREATE _sbl_migrations:{version} "
                    f"SET version = {version}, applied_at = time::now();",
                )
        except Exception:
            # Record may already exist or table not ready; that's OK
            pass

    async def run_migration_up(self):
        """Run all pending migrations with legacy-to-baseline transition handling."""
        current_version = await self.get_current_version()
        logger.info(f"Current database version: {current_version}")

        if current_version == 0:
            # Fresh database: run the baseline (consolidates legacy migrations 1-91).
            logger.info("Fresh database detected. Running baseline schema...")
        elif 0 < current_version <= self.BASELINE_VERSION:
            # Legacy database on old numbering (versions 1-91).
            # Run any remaining archive migrations to bring schema up to date.
            if current_version < self.BASELINE_VERSION:
                logger.info(
                    f"Legacy database at version {current_version}. "
                    f"Running archive migrations {current_version + 1}-{self.BASELINE_VERSION}..."
                )
                for v in range(current_version + 1, self.BASELINE_VERSION + 1):
                    await self._run_archive_migration(v)
            # Mark baseline as applied (version 1 in new numbering).
            await self._ensure_version(1)
            # Remove legacy version entries 2-91 so get_latest_version()
            # returns 1, allowing new delta migrations (versions 2+) to run.
            try:
                await repo_query("DELETE _sbl_migrations WHERE version > 1;")
            except Exception:
                pass
            current_version = 1
            logger.info(
                "Baseline schema marked as applied. "
                "Proceeding to new delta migrations..."
            )
        else:
            # Already on new numbering (version > 91).
            pass

        if await self.needs_migration():
            try:
                await self.runner.run_all()
                new_version = await self.get_current_version()
                logger.info(f"Migration successful. New version: {new_version}")
            except Exception as e:
                logger.error(f"Migration failed: {str(e)}")
                raise
        else:
            logger.info("Database is already at the latest version. No migrations needed.")

    async def get_current_version(self) -> int:
        """Get current database version."""
        return await get_latest_version()

    async def ping(self) -> None:
        """Check whether SurrealDB is reachable for migration startup."""
        async with db_connection() as connection:
            await connection.query("RETURN true;")

        # Also exercise the migration version path. get_current_version() already
        # treats a missing migrations table as version 0 for fresh databases.
        await self.get_current_version()

    async def needs_migration(self) -> bool:
        """Check if migration is needed.

        Legacy databases (versions 1-91) always need the version-tracking
        cleanup so that new delta migrations can be detected.
        """
        current_version = await self.get_current_version()
        if 0 < current_version <= self.BASELINE_VERSION:
            return True
        return current_version < len(self.up_migrations)


# Database version management functions
async def get_latest_version() -> int:
    """Get the latest version from the migrations table."""
    try:
        versions = await get_all_versions()
        if not versions:
            return 0
        return max(version["version"] for version in versions)
    except Exception:
        # If migrations table doesn't exist, we're at version 0
        return 0


async def get_all_versions() -> List[dict]:
    """Get all versions from the migrations table."""
    try:
        result = await repo_query("SELECT * FROM _sbl_migrations ORDER BY version;")
        return result
    except Exception:
        # If table doesn't exist, return empty list
        return []


async def bump_version() -> None:
    """Bump the version by adding a new entry to migrations table."""
    current_version = await get_latest_version()
    new_version = current_version + 1

    # Ensure the _sbl_migrations table exists on fresh databases.
    # SurrealDB auto-creates tables on INSERT/CREATE, but the read-before-write
    # pattern in get_latest_version() needs the table to exist first.
    try:
        await repo_query("DEFINE TABLE IF NOT EXISTS _sbl_migrations SCHEMAFULL;")
        await repo_query(
            "DEFINE FIELD IF NOT EXISTS version ON _sbl_migrations TYPE int;"
        )
        await repo_query(
            "DEFINE FIELD IF NOT EXISTS applied_at ON _sbl_migrations TYPE datetime;"
        )
    except Exception:
        pass

    try:
        await repo_query(
            f"CREATE _sbl_migrations:{new_version} SET version = {new_version}, applied_at = time::now();",
        )
    except Exception:
        # Record may already exist (e.g. re-run after partial failure); that's OK
        pass


async def lower_version() -> None:
    """Lower the version by removing the latest entry from migrations table."""
    current_version = await get_latest_version()
    if current_version > 0:
        await repo_query(
            f"DELETE _sbl_migrations:{current_version};",
        )
