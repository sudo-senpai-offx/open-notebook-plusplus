"""
Pytest configuration for ON++ unit tests.

Sets up:
  - SURREAL_NAMESPACE=onpp_test, SURREAL_DATABASE=test (test isolation)
  - Runs all migrations against the test SurrealDB so schema matches domain models
  - Direct SurrealDB query fixture for state verification
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

os.environ["SURREAL_NAMESPACE"] = "onpp_test"
os.environ["SURREAL_DATABASE"] = "test"
os.environ.setdefault("OPEN_NOTEBOOK_PASSWORD", "")
os.environ.setdefault("OPEN_NOTEBOOK_REQUIRE_AUTH", "false")

from dotenv import load_dotenv

_dotenv_path = Path(__file__).parent / ".env"
if _dotenv_path.exists():
    load_dotenv(_dotenv_path, override=False)

_project_root = Path(__file__).parent.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

import pytest  # noqa: E402

from open_notebook.database.async_migrate import AsyncMigrationManager
from open_notebook.database.repository import db_connection


@pytest.fixture(scope="session", autouse=True)
async def setup_surreal_test_db():
    """Create onpp_test/test namespace/database and run all migrations.

    Runs once per session. All unit tests in this directory share the
    same database. Tests that create records should clean them up.
    """
    from surrealdb import AsyncSurreal

    url = os.environ.get("SURREAL_TEST_URL", "ws://127.0.0.1:8000/rpc")
    db = AsyncSurreal(url)
    try:
        await db.signin({
            "username": os.environ.get("SURREAL_USER", "root"),
            "password": os.environ.get("SURREAL_PASSWORD", "root"),
        })
        await db.query("DEFINE NAMESPACE IF NOT EXISTS onpp_test")
        await db.use(namespace="onpp_test", database="main")
        await db.query("DEFINE DATABASE IF NOT EXISTS test")
        await db.use(namespace="onpp_test", database="test")

        # Run all migrations to create the full schema
        manager = AsyncMigrationManager()
        await manager.run_migration_up()

        yield
    finally:
        await db.close()


@pytest.fixture
async def db_query():
    """Direct SurrealDB query against onpp_test/test for state verification.

    Yields an async callable:

        rows = await db_query("SELECT * FROM source WHERE id = $id",
                              {"id": "source:abc"})

    Returns a list of dicts with RecordIDs normalized to strings.
    """
    from surrealdb import RecordID as _RID

    url = os.environ.get("SURREAL_TEST_URL", "ws://127.0.0.1:8000/rpc")

    async def _query(sql: str, vars: dict | None = None) -> list[dict]:
        db = AsyncSurreal(url)
        try:
            await db.signin({
                "username": os.environ.get("SURREAL_USER", "root"),
                "password": os.environ.get("SURREAL_PASSWORD", "root"),
            })
            await db.use(namespace="onpp_test", database="test")
            safe_vars = {}
            if vars:
                for k, v in vars.items():
                    if isinstance(v, str) and ":" in v:
                        try:
                            safe_vars[k] = _RID.parse(v)
                        except Exception:
                            safe_vars[k] = v
                    else:
                        safe_vars[k] = v
            result = await db.query(sql, safe_vars)
            if isinstance(result, str):
                raise RuntimeError(f"SurrealDB error: {result}")
            return _normalize(result)
        finally:
            await db.close()

    return _query


def _normalize(obj):
    """Recursively convert SurrealDB RecordIDs to strings."""
    from surrealdb.data.types.record_id import RecordID as _RID

    if isinstance(obj, _RID):
        return str(obj)
    if isinstance(obj, dict):
        return {k: _normalize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        if len(obj) == 1 and isinstance(obj[0], list):
            return [_normalize(v) for v in obj[0]]
        return [_normalize(v) for v in obj]
    return obj


@pytest.fixture(autouse=True)
def assert_test_db():
    """Refuse to run if the active DB is not 'test'."""
    ns = os.environ.get("SURREAL_NAMESPACE", "")
    db_name = os.environ.get("SURREAL_DATABASE", "")
    assert ns == "onpp_test", (
        f"SURREAL_NAMESPACE={ns!r}, expected 'onpp_test'."
    )
    assert db_name == "test", (
        f"SURREAL_DATABASE={db_name!r}, expected 'test'."
    )
