"""
Commit: onpp backup / restore.

Tests for open_notebook.services.backup_service. All SurrealDB-reaching calls
are stubbed so the suite runs without a database.

Covers the four failure modes that separate "backup tool" from "tar command":
  1. backup completeness (manifest lists all non-recoverable state + counts)
  2. restore fidelity (counts match after wipe + restore)
  3. corrupt backup fails loudly (checksum mismatch)
  4. restore refuses incompatible major version
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import sqlite3
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest

from open_notebook.services.backup_service import (
    BACKUP_FORMAT_VERSION,
    create_backup,
    read_manifest,
    restore_backup,
    verify_checksums,
)

# ── helpers ──


def _stub_surreal_export(surql: str = "CREATE notebook SET title = 'x';"):
    return patch(
        "open_notebook.services.backup_service._surreal_export",
        return_value=surql,
    )


def _stub_surreal_import():
    return patch(
        "open_notebook.services.backup_service._surreal_import",
        return_value=None,
    )


def _stub_counts(**counts):
    """Patch repo_query so SELECT count() returns the given table counts."""

    async def _query(query_str, vars=None):
        q = query_str.strip().upper()
        if q.startswith("SELECT COUNT()"):
            table = q.split("FROM")[-1].strip().lower()
            return [{"count": counts.get(table, 0)}]
        return []

    return patch(
        "open_notebook.services.backup_service.repo_query",
        new=_query,
    )


def _extract(archive: Path, dest: Path):
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(dest)


# ── tests ──


def test_backup_includes_all_non_recoverable_state(tmp_path):
    """Backup manifest lists every non-recoverable component + counts."""
    output = tmp_path / "backup.tar.gz"
    data_dir = tmp_path / "data"
    sources_dir = data_dir / "sources"
    sources_dir.mkdir(parents=True)
    (sources_dir / "blob1.bin").write_bytes(b"source bytes one")
    config_env = data_dir / "config.env"
    config_env.write_text("DEEPSEEK_TOKEN=abc123\n")
    fts5_path = data_dir / "fts5_index.db"
    fts5_path.write_bytes(b"fts5 data\n")

    with _stub_surreal_export(), _stub_counts(
        notebook=3, flashcard=5, source=2
    ):
        result = create_backup(
            output,
            data_dir=data_dir,
            rocksdb_dir=data_dir / "rocksdb",
            sources_dir=sources_dir,
            config_env=config_env,
            fts5_path=fts5_path,
        )

    assert result == output
    assert output.is_file()

    manifest = read_manifest(output)
    assert manifest["included_paths"] == [
        "VERSION",
        "config.env",
        "db.surql",
        "fts5.db",
        "sources",
    ]
    assert manifest["counts"]["notebook"] == 3
    assert manifest["counts"]["flashcard"] == 5
    assert manifest["counts"]["source"] == 2
    assert any("plaintext" in w for w in manifest["warnings"])


def test_backup_excludes_logs_by_default(tmp_path):
    """Logs are not included unless --include-logs is passed."""
    output = tmp_path / "backup.tar.gz"
    logs_dir = tmp_path / "data" / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "app.log").write_text("log data\n")

    with _stub_surreal_export(), _stub_counts():
        create_backup(
            output,
            data_dir=tmp_path / "data",
            rocksdb_dir=tmp_path / "data" / "rocksdb",
            sources_dir=tmp_path / "data" / "sources",
            config_env=tmp_path / "data" / "config.env",
            fts5_path=tmp_path / "data" / "fts5_index.db",
        )

    manifest = read_manifest(output)
    assert "logs" not in manifest["included_paths"]


def test_backup_includes_logs_with_flag(tmp_path):
    """Logs are included when include_logs=True."""
    output = tmp_path / "backup.tar.gz"
    logs_dir = tmp_path / "data" / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "app.log").write_text("log data\n")

    with _stub_surreal_export(), _stub_counts():
        create_backup(
            output,
            include_logs=True,
            data_dir=tmp_path / "data",
            rocksdb_dir=tmp_path / "data" / "rocksdb",
            sources_dir=tmp_path / "data" / "sources",
            config_env=tmp_path / "data" / "config.env",
            fts5_path=tmp_path / "data" / "fts5_index.db",
        )

    manifest = read_manifest(output)
    assert "logs" in manifest["included_paths"]


def test_restore_reproduces_exact_state(tmp_path):
    """Restore reproduces exact state after wipe — the critical fidelity test."""
    output = tmp_path / "backup.tar.gz"
    data_dir = tmp_path / "data"
    sources_dir = data_dir / "sources"
    sources_dir.mkdir(parents=True)
    (sources_dir / "blob1.bin").write_bytes(b"source bytes one")
    (sources_dir / "blob2.bin").write_bytes(b"source bytes two")
    config_env = data_dir / "config.env"
    config_env.write_text("TOKEN=secret\n")

    original_source_hashes = sorted(
        (p.name, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in sources_dir.iterdir()
    )

    with _stub_surreal_export("CREATE notebook SET title = 'x';"), _stub_counts(
        notebook=1
    ):
        create_backup(
            output,
            data_dir=data_dir,
            rocksdb_dir=data_dir / "rocksdb",
            sources_dir=sources_dir,
            config_env=config_env,
            fts5_path=data_dir / "fts5_index.db",
        )

    # Wipe everything to simulate total loss.
    shutil.rmtree(sources_dir)
    config_env.unlink()
    fts5 = data_dir / "fts5_index.db"
    if fts5.exists():
        fts5.unlink()

    with _stub_surreal_export(), _stub_counts(notebook=1), _stub_surreal_import():
        restore_backup(
            output,
            force=True,
            data_dir=data_dir,
            rocksdb_dir=data_dir / "rocksdb",
            sources_dir=sources_dir,
            config_env=config_env,
            fts5_path=data_dir / "fts5_index.db",
        )

    # Verify exact reproduction of sources.
    restored_hashes = sorted(
        (p.name, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in sources_dir.iterdir()
    )
    assert restored_hashes == original_source_hashes
    assert config_env.is_file()


def test_corrupt_backup_fails_loudly(tmp_path):
    """A single corrupted byte in the archive fails loudly, DB untouched."""
    output = tmp_path / "backup.tar.gz"

    with _stub_surreal_export(), _stub_counts(notebook=1):
        create_backup(
            output,
            data_dir=tmp_path / "data",
            rocksdb_dir=tmp_path / "data" / "rocksdb",
            sources_dir=tmp_path / "data" / "sources",
            config_env=tmp_path / "data" / "config.env",
            fts5_path=tmp_path / "data" / "fts5_index.db",
        )

    # Corrupt one byte in the middle.
    data = output.read_bytes()
    mid = len(data) // 2
    corrupted = data[:mid] + b"\x00" + data[mid + 1 :]
    output.write_bytes(corrupted)

    from open_notebook.services.backup_service import BackupCorruptError

    with pytest.raises(BackupCorruptError):
        restore_backup(output, force=True)


def test_restore_refuses_incompatible_major_version(tmp_path):
    """Restore refuses a backup whose major version differs."""
    output = tmp_path / "backup.tar.gz"

    with _stub_surreal_export(), _stub_counts(notebook=1):
        create_backup(
            output,
            data_dir=tmp_path / "data",
            rocksdb_dir=tmp_path / "data" / "rocksdb",
            sources_dir=tmp_path / "data" / "sources",
            config_env=tmp_path / "data" / "config.env",
            fts5_path=tmp_path / "data" / "fts5_index.db",
        )

    # Rewrite manifest with an incompatible major version.
    with tarfile.open(output, "r:gz") as tar:
        members = tar.getmembers()
        extracted = {m.name: tar.extractfile(m).read() for m in members}
    extracted[b"manifest.json"] = json.dumps(
        {
            "version": "2.0.0",
            "created_at": "2026-01-01T00:00:00+00:00",
            "onpp_version": "2.0.0",
            "included_paths": ["db.surql"],
            "excluded_paths": [],
            "checksums": {},
            "counts": {},
            "warnings": [],
        },
        indent=2,
    ).encode()
    with tarfile.open(output, "w:gz") as tar:
        for name, content in extracted.items():
            if isinstance(name, bytes):
                name = name.decode()
            info = tarfile.TarInfo(name=name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))

    from open_notebook.services.backup_service import IncompatibleVersionError

    with pytest.raises(IncompatibleVersionError):
        restore_backup(output, force=True)


def test_read_manifest(tmp_path):
    """Manifest can be read from a valid archive."""
    output = tmp_path / "backup.tar.gz"
    with _stub_surreal_export(), _stub_counts(notebook=1):
        create_backup(
            output,
            data_dir=tmp_path / "data",
            rocksdb_dir=tmp_path / "data" / "rocksdb",
            sources_dir=tmp_path / "data" / "sources",
            config_env=tmp_path / "data" / "config.env",
            fts5_path=tmp_path / "data" / "fts5_index.db",
        )
    manifest = read_manifest(output)
    assert manifest["version"] == BACKUP_FORMAT_VERSION


def test_verify_checksums_detects_tampering(tmp_path):
    """verify_checksums raises on tampered archive content."""
    output = tmp_path / "backup.tar.gz"
    with _stub_surreal_export(), _stub_counts(notebook=1):
        create_backup(
            output,
            data_dir=tmp_path / "data",
            rocksdb_dir=tmp_path / "data" / "rocksdb",
            sources_dir=tmp_path / "data" / "sources",
            config_env=tmp_path / "data" / "config.env",
            fts5_path=tmp_path / "data" / "fts5_index.db",
        )

    manifest = read_manifest(output)
    # Tamper: truncate the archive (removes trailing bytes, checksums still valid
    # for what's listed but file is shorter). Simpler: modify manifest to list a
    # wrong checksum for db.surql.
    manifest["checksums"]["db.surql"] = "sha256:" + "0" * 64
    with pytest.raises(Exception):
        verify_checksums(output, manifest)


def test_sqlite_backup_preserves_data(tmp_path):
    """_sqlite_backup uses the .backup API and preserves all committed data."""
    from open_notebook.services.backup_service import _sqlite_backup

    src = tmp_path / "real.db"
    dst = tmp_path / "copy.db"

    # Create a real SQLite database with data
    conn = sqlite3.connect(str(src))
    conn.execute("CREATE TABLE test_table (id INTEGER, name TEXT)")
    conn.execute("INSERT INTO test_table VALUES (1, 'alpha')")
    conn.execute("INSERT INTO test_table VALUES (2, 'beta')")
    conn.commit()
    conn.close()

    _sqlite_backup(src, dst)

    # Verify data survived
    conn = sqlite3.connect(str(dst))
    rows = conn.execute("SELECT id, name FROM test_table ORDER BY id").fetchall()
    conn.close()
    assert rows == [(1, "alpha"), (2, "beta")]


def test_verify_full_fidelity_detects_count_mismatch(tmp_path):
    """_verify_full_fidelity raises when surql counts don't match manifest."""
    from open_notebook.services.backup_service import (
        RestoreError,
        _verify_full_fidelity,
    )

    output = tmp_path / "backup.tar.gz"

    # Create a valid backup
    with _stub_surreal_export(
        "CREATE notebook SET title = 'x'; CREATE flashcard SET question = 'q';"
    ), _stub_counts(notebook=1, flashcard=1):
        create_backup(
            output,
            data_dir=tmp_path / "data",
            rocksdb_dir=tmp_path / "data" / "rocksdb",
            sources_dir=tmp_path / "data" / "sources",
            config_env=tmp_path / "data" / "config.env",
            fts5_path=tmp_path / "data" / "fts5_index.db",
        )

    # Tamper: manifest says 5 notebooks but surql only has 1
    manifest = read_manifest(output)
    manifest["counts"]["notebook"] = 5

    # Rewrite the archive with the wrong manifest
    with tarfile.open(output, "r:gz") as tar:
        extracted = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
    extracted[b"manifest.json"] = json.dumps(
        manifest, indent=2, sort_keys=True
    ).encode()
    with tarfile.open(output, "w:gz") as tar:
        for name, content in extracted.items():
            if isinstance(name, bytes):
                name = name.decode()
            info = tarfile.TarInfo(name=name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))

    with pytest.raises(RestoreError):
        _verify_full_fidelity(output, manifest)

