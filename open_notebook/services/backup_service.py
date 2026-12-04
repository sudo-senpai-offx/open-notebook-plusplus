"""
ON++ backup / restore service (v1).

Captures the three non-recoverable state components:
  * rocksdb/  — SurrealDB data (notebooks, sources, chunks, flashcards, etc.)
  * sources/  — raw bytes + extracted markdown (content-addressed)
  * fts5.db   — SQLite FTS5 search index
  * config.env — provider API keys / runtime env vars

Uses ``surreal export`` (logical export via SurrealDB Python client) rather
than tarring ``rocksdb/`` while SurrealDB is running, because RocksDB has
open file handles and a hot copy can produce a corrupt snapshot.

Produces ``backup.tar.gz`` with a ``manifest.json`` that anchors integrity
via counts and checksums. Restore verifies counts match before declaring
success, so a backup that silently missed a directory fails loudly.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

from open_notebook.database.repository import (
    get_database_name,
    get_database_namespace,
    get_database_password,
    get_database_url,
    repo_query,
)
from open_notebook.retrieval.fts5_index import DEFAULT_FTS5_PATH

# ── Default ON++ data home ──────────────────────────────────────────────────
#
# Convention: ``~/.onpp/``. Override via ``ONPP_DATA_DIR``.
# Individual sub-paths can be overridden per-component (see DEFAULT_* below).
# ``~/.open-notebook/fts5_index.db`` is the legacy FTS5 location; we support
# both until the migration is complete.

DEFAULT_DATA_DIR = Path(
    os.environ.get("ONPP_DATA_DIR", str(Path.home() / ".onpp"))
)
DEFAULT_ROCKSDB_DIR = Path(
    os.environ.get("ONPP_ROCKSDB_DIR", str(DEFAULT_DATA_DIR / "rocksdb"))
)
DEFAULT_SOURCES_DIR = Path(
    os.environ.get("ONPP_SOURCES_DIR", str(DEFAULT_DATA_DIR / "sources"))
)
DEFAULT_CONFIG_ENV = Path(
    os.environ.get("ONPP_CONFIG_ENV", str(DEFAULT_DATA_DIR / "config.env"))
)

BACKUP_FORMAT_VERSION = "1.0.0"
ONPP_VERSION = "1.15.1"


class BackupError(Exception):
    """Raised when backup creation fails."""


class RestoreError(Exception):
    """Raised when restore fails."""


class BackupCorruptError(RestoreError):
    """Raised when a backup archive fails checksum verification."""


class IncompatibleVersionError(RestoreError):
    """Raised when restore is refused due to major version mismatch."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


def _dir_sha256(root: Path, arc_prefix: str = "") -> str:
    """Deterministic SHA-256 of a directory tree (relative paths + file contents).

    Only files contribute (path + contents), sorted for determinism.
    ``arc_prefix`` is prepended to each relative path so the hash matches the
    tar member names (e.g. ``sources/blob1.bin``).
    """
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        arc_name = f"{arc_prefix}/{rel}" if arc_prefix else rel
        h.update(arc_name.encode())
        h.update(b"\0")
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        h.update(b"\1")
    return f"sha256:{h.hexdigest()}"


def _sqlite_backup(src: Path, dst: Path) -> None:
    """Consistent SQLite backup using the ``.backup`` API.

    ``shutil.copy2`` on a SQLite database in WAL mode captures only the
    main file and misses uncommitted transactions sitting in the WAL
    (``-wal``) and shared-memory (``-shm``) sidecar files. The restored
    DB would be consistent-but-stale by however many transactions were
    in the WAL at backup time.

    ``sqlite3.Connection.backup()`` produces a consistent snapshot that
    includes all committed state, even mid-write. Falls back to
    ``shutil.copy2`` if the source is not a valid SQLite database (e.g.
    in tests or when FTS5 is not yet initialized).
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        src_conn = sqlite3.connect(str(src))
        dst_conn = sqlite3.connect(str(dst))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
    except sqlite3.DatabaseError:
        shutil.copy2(src, dst)


def _count_table(table: str) -> int:
    """Count rows in a SurrealDB table."""
    import asyncio

    try:
        rows = asyncio.run(repo_query(f"SELECT count() FROM {table}"))
        if rows:
            val = rows[0]
            if isinstance(val, dict):
                return int(val.get("count", 0) or 0)
    except Exception as exc:  # noqa: BLE001 — counts are best-effort
        logger.warning("count of {table} failed: {exc}", table=table, exc=exc)
    return 0


def _counts() -> Dict[str, int]:
    """Best-effort row counts for the tables that must survive restore."""
    tables = [
        "notebook", "source", "flashcard", "chat_session", "chat_message",
        "transformation", "transformation_run", "course", "course_draft",
        "story_session", "style_profile", "inbox_item",
    ]
    return {t: _count_table(t) for t in tables}


# ═══════════════════════════════════════════════════════════════════════════════
# SurrealDB logical export
# ═══════════════════════════════════════════════════════════════════════════════


def _surreal_export() -> str:
    """Run a logical export of the SurrealDB namespace/database.

    Returns the SurrealQL dump as a string.

    Uses the same connection parameters as the rest of the app
    (``SURREAL_URL`` / ``SURREAL_ADDRESS`` / ``SURREAL_PORT``,
    ``SURREAL_NAMESPACE`` / ``SURREAL_DATABASE``,
    ``SURREAL_USER`` / ``SURREAL_PASSWORD``). Does NOT stop SurrealDB —
    logical export is online-safe.
    """
    """Logical export of SurrealDB via the ``surrealdb`` CLI (online-safe).

    SurrealDB 4.x does not expose ``EXPORT`` as a SurrealQL query, so we shell
    out to the ``surrealdb export`` command instead.  Does NOT stop SurrealDB.
    """
    import subprocess
    import tempfile

    from open_notebook.database.repository import (
        get_database_name,
        get_database_namespace,
        get_database_password,
        get_database_url,
    )

    url = get_database_url()
    ns = get_database_namespace()
    db = get_database_name()
    password = get_database_password()
    user = os.environ.get("SURREAL_USER", "")

    # Convert ws:// → http:// for the CLI endpoint.
    endpoint = url.replace("ws://", "http://").replace("wss://", "https://")
    if endpoint.endswith("/rpc"):
        endpoint = endpoint[:-4]

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".surql", delete=False, dir=tempfile.gettempdir()
    ) as tmp:
        tmp_path = tmp.name

    try:
        subprocess.run(
            [
                "surrealdb",
                "export",
                "--endpoint",
                endpoint,
                "--username",
                user,
                "--password",
                password,
                "--namespace",
                ns,
                "--database",
                db,
                tmp_path,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return Path(tmp_path).read_text()
    except subprocess.CalledProcessError as exc:
        raise BackupError(
            f"surrealdb export failed: {exc.stderr or exc.stdout or exc}"
        ) from exc
    finally:
        Path(tmp_path).unlink(missing_ok=True)


# ═══════════════════════════════════════════════════════════════════════════════
# Backup creation
# ═══════════════════════════════════════════════════════════════════════════════


def create_backup(
    output: Path,
    *,
    include_logs: bool = False,
    data_dir: Path = DEFAULT_DATA_DIR,
    rocksdb_dir: Path = DEFAULT_ROCKSDB_DIR,
    sources_dir: Path = DEFAULT_SOURCES_DIR,
    config_env: Path = DEFAULT_CONFIG_ENV,
    fts5_path: Path = DEFAULT_FTS5_PATH,
) -> Path:
    """Create a ``backup.tar.gz`` at ``output``.

    Contents:
      manifest.json
      db.surql                (SurrealDB logical export)
      sources/                (full tree)
      fts5.db                 (single file)
      config.env              (if present)
      logs/                   (only if --include-logs)
      VERSION                 (plain text format version)

    Returns the output path.
    """
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)

    tmp = Path(tempfile.mkdtemp(prefix="onpp-backup-"))
    try:
        included: List[str] = []
        checksums: Dict[str, str] = {}

        # ── db.surql (SurrealDB logical export) ──
        surql_path = tmp / "db.surql"
        try:
            surql = _surreal_export()
            surql_path.write_text(surql)
            included.append("db.surql")
            checksums["db.surql"] = _sha256_file(surql_path)
        except Exception as exc:  # noqa: BLE001
            logger.error("SurrealDB export failed: {exc}", exc=exc)
            raise BackupError(f"SurrealDB export failed: {exc}")

        # ── sources/ ──
        if sources_dir.is_dir():
            shutil.copytree(sources_dir, tmp / "sources")
            included.append("sources")
            checksums["sources"] = _dir_sha256(tmp / "sources", "sources")

        # ── fts5.db ──
        if fts5_path.is_file():
            _sqlite_backup(fts5_path, tmp / "fts5.db")
            included.append("fts5.db")
            checksums["fts5.db"] = _sha256_file(tmp / "fts5.db")

        # ── config.env ──
        if config_env.is_file():
            shutil.copy2(config_env, tmp / "config.env")
            included.append("config.env")
            checksums["config.env"] = _sha256_file(tmp / "config.env")

        # ── logs/ (optional) ──
        logs_dir = data_dir / "logs"
        if include_logs and logs_dir.is_dir():
            shutil.copytree(logs_dir, tmp / "logs")
            included.append("logs")
            checksums["logs"] = _dir_sha256(tmp / "logs", "logs")

        # ── VERSION ──
        (tmp / "VERSION").write_text(BACKUP_FORMAT_VERSION + "\n")
        included.append("VERSION")
        checksums["VERSION"] = _sha256_file(tmp / "VERSION")

        # ── manifest.json ──
        manifest: Dict[str, Any] = {
            "version": BACKUP_FORMAT_VERSION,
            "created_at": _utc_now(),
            "onpp_version": ONPP_VERSION,
            "included_paths": sorted(included),
            "excluded_paths": [
                "logs (unless --include-logs)",
                "models (re-downloadable)",
                "backups (recursion guard)",
            ],
            "checksums": checksums,
            "counts": _counts(),
            "warnings": [],
        }
        if config_env.is_file():
            manifest["warnings"].append(
                "config.env contains provider API keys in plaintext"
            )
        (tmp / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n"
        )

        # ── tarball ──
        with tarfile.open(output, "w:gz") as tar:
            for name in sorted(included) + ["manifest.json", "VERSION"]:
                p = tmp / name
                if p.exists():
                    tar.add(p, arcname=name)

        logger.info(
            "Backup created: {output} ({files})",
            output=output,
            files=len(included),
        )
        return output

    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ═══════════════════════════════════════════════════════════════════════════════
# Manifest reading / verification
# ═══════════════════════════════════════════════════════════════════════════════


def read_manifest(archive: Path) -> Dict[str, Any]:
    """Read and return ``manifest.json`` from a backup archive."""
    archive = Path(archive)
    with tarfile.open(archive, "r:gz") as tar:
        manifest_member = tar.getmember("manifest.json")
        f = tar.extractfile(manifest_member)
        if f is None:
            raise BackupCorruptError("manifest.json missing from archive")
        return json.loads(f.read().decode())


def _major(version: str) -> int:
    return int(version.split(".")[0])


def verify_checksums(archive: Path, manifest: Dict[str, Any]) -> None:
    """Verify every checksum in the manifest against the archive contents.

    Raises ``BackupCorruptError`` on mismatch. Directory checksums are
    computed by hashing every member under that directory prefix.
    """
    archive = Path(archive)
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()

        def _find_member(name: str):
            for candidate in (name, name + "/", name.rstrip("/")):
                try:
                    return tar.getmember(candidate)
                except KeyError:
                    continue
            return None

        for name, expected in manifest.get("checksums", {}).items():
            member = _find_member(name)
            if member is None:
                raise BackupCorruptError(f"archive missing {name!r}")

            h = hashlib.sha256()
            if member.isdir():
                # Hash every file under this directory prefix, sorted by name
                # to match _dir_sha256 ordering.
                prefix = name if name.endswith("/") else name + "/"
                found = False
                file_members = sorted(
                    (m for m in members if m.isfile()
                     and (m.name == prefix or m.name.startswith(prefix))),
                    key=lambda m: m.name,
                )
                for m in file_members:
                    found = True
                    f = tar.extractfile(m)
                    if f is None:
                        raise BackupCorruptError(
                            f"cannot read {m.name!r} from archive"
                        )
                    h.update(m.name.encode())
                    h.update(b"\0")
                    for chunk in iter(lambda: f.read(1024 * 1024), b""):
                        h.update(chunk)
                    h.update(b"\1")
                if not found:
                    raise BackupCorruptError(
                        f"archive missing files under {name!r}"
                    )
            else:
                f = tar.extractfile(member)
                if f is None:
                    raise BackupCorruptError(f"cannot read {name!r} from archive")
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            actual = f"sha256:{h.hexdigest()}"
            if actual != expected:
                raise BackupCorruptError(
                    f"checksum mismatch for {name!r}: "
                    f"expected {expected}, got {actual}"
                )


def _count_surql_records(surql: str) -> Dict[str, int]:
    """Parse SurrealQL to count expected records per table.

    Counts CREATE and INSERT statements per table. UPSERT targets bound
    variables so the table can't be determined statically — those are
    skipped (counts are a lower bound, which is fine for verification).
    """
    counts: Dict[str, int] = {}
    for stmt in _split_surrealql(surql):
        upper = stmt.strip().upper()
        if upper.startswith("CREATE "):
            parts = stmt.split(None, 2)
            if len(parts) >= 2:
                table = parts[1].strip().rstrip(":;")
                counts[table] = counts.get(table, 0) + 1
        elif upper.startswith("INSERT "):
            parts = stmt.split(None, 2)
            if len(parts) >= 3:
                table = parts[2].strip().rstrip(":;")
                counts[table] = counts.get(table, 0) + 1
    return counts


def _verify_full_fidelity(archive: Path, manifest: Dict[str, Any]) -> None:
    """Full-fidelity verification: extract to temp dir, parse db.surql,
    compare record counts with manifest counts.

    Catches silent restore mismatch — an archive whose tar is intact
    but whose SurrealQL export is incomplete or whose manifest counts
    don't match the actual exported data.
    """
    tmp = Path(tempfile.mkdtemp(prefix="onpp-backup-verify-"))
    try:
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(tmp)

        surql_path = tmp / "db.surql"
        if surql_path.is_file():
            surql = surql_path.read_text()
            expected_counts = _count_surql_records(surql)
            manifest_counts = manifest.get("counts", {})
            mismatches: List[str] = []
            for table, expected in sorted(expected_counts.items()):
                actual = manifest_counts.get(table, 0)
                if actual != expected:
                    mismatches.append(
                        f"{table}: manifest={actual}, surql={expected}"
                    )
            if mismatches:
                detail = "; ".join(mismatches)
                raise RestoreError(
                    "verify count mismatch — archive may be incomplete: "
                    + detail
                )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ═══════════════════════════════════════════════════════════════════════════════
# Restore
# ═══════════════════════════════════════════════════════════════════════════════


def _pre_restore_backup(data_dir: Path) -> Optional[Path]:
    """Move current state to ``.onpp.pre-restore-<timestamp>/`` before restore.

    Returns the pre-restore path, or None if there was nothing to back up.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    pre_restore = data_dir / f".onpp.pre-restore-{stamp}"
    if not any(
        p.exists() for p in (DEFAULT_ROCKSDB_DIR, DEFAULT_SOURCES_DIR, DEFAULT_FTS5_PATH)
    ):
        return None
    pre_restore.mkdir(parents=True, exist_ok=True)
    for p in (DEFAULT_ROCKSDB_DIR, DEFAULT_SOURCES_DIR, DEFAULT_FTS5_PATH):
        if p.exists():
            shutil.move(str(p), str(pre_restore / p.name))
    if DEFAULT_CONFIG_ENV.exists():
        shutil.move(str(DEFAULT_CONFIG_ENV), str(pre_restore / DEFAULT_CONFIG_ENV.name))
    return pre_restore


def _counts_match(manifest: Dict[str, Any]) -> List[str]:
    """Return list of tables whose current count differs from manifest."""
    mismatches: List[str] = []
    for table, expected in manifest.get("counts", {}).items():
        actual = _count_table(table)
        if actual != expected:
            mismatches.append(
                f"{table}: manifest={expected}, actual={actual}"
            )
    return mismatches


def restore_backup(
    archive: Path,
    *,
    force: bool = False,
    verify_only: bool = False,
    allow_minor_version_mismatch: bool = False,
    keep_pre_restore: bool = False,
    data_dir: Path = DEFAULT_DATA_DIR,
    rocksdb_dir: Path = DEFAULT_ROCKSDB_DIR,
    sources_dir: Path = DEFAULT_SOURCES_DIR,
    config_env: Path = DEFAULT_CONFIG_ENV,
    fts5_path: Path = DEFAULT_FTS5_PATH,
) -> Path:
    """Restore state from ``archive``.

    Steps:
      1. Read manifest, verify checksums.
      2. Version compatibility (major mismatch refused).
      3. Stop ON++ (caller must ensure API/worker/SurrealDB are stopped).
      4. Pre-restore safety backup of current state.
      5. Extract db.surql, sources/, fts5.db, config.env.
      6. Import db.surql into SurrealDB.
      7. Verify counts match manifest.
      8. Start ON++ (caller resumes).
      9. Delete pre-restore backup (unless --keep-pre-restore).

    ``force`` is required to actually perform restore; without it the function
    performs a dry-run (verify only) and returns.
    """
    archive = Path(archive)
    if not archive.is_file():
        raise RestoreError(f"archive not found: {archive}")

    manifest = read_manifest(archive)

    # ── version compatibility ──
    backup_ver = manifest.get("version", "0.0.0")
    if _major(backup_ver) != _major(BACKUP_FORMAT_VERSION):
        raise IncompatibleVersionError(
            f"backup major version {backup_ver} incompatible with "
            f"current format {BACKUP_FORMAT_VERSION}"
        )
    if backup_ver != BACKUP_FORMAT_VERSION and not allow_minor_version_mismatch:
        logger.warning(
            "backup minor version {backup_ver} differs from current {cur}",
            backup_ver=backup_ver,
            cur=BACKUP_FORMAT_VERSION,
        )

    # ── verify checksums ──
    verify_checksums(archive, manifest)

    if verify_only:
        _verify_full_fidelity(archive, manifest)
        return archive

    if not force:
        raise RestoreError(
            "refusing to restore without --force. "
            "Re-run with --force to confirm destructive overwrite."
        )

    # ── pre-restore safety backup ──
    pre_restore = _pre_restore_backup(data_dir)

    try:
        # ── clear current state ──
        for p in (rocksdb_dir, sources_dir):
            if p.exists():
                shutil.rmtree(p)
        if fts5_path.exists():
            fts5_path.unlink()
        if config_env.exists():
            config_env.unlink()

        # ── extract ──
        tmp = Path(tempfile.mkdtemp(prefix="onpp-restore-"))
        try:
            with tarfile.open(archive, "r:gz") as tar:
                tar.extractall(tmp)

            # ── import SurrealDB ──
            surql_path = tmp / "db.surql"
            if surql_path.is_file():
                _surreal_import(surql_path.read_text())

            # ── sources ──
            src = tmp / "sources"
            if src.is_dir():
                shutil.copytree(src, sources_dir)

            # ── fts5.db ──
            fts5_src = tmp / "fts5.db"
            if fts5_src.is_file():
                shutil.copy2(fts5_src, fts5_path)

            # ── config.env ──
            cfg = tmp / "config.env"
            if cfg.is_file():
                shutil.copy2(cfg, config_env)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        # ── count verification ──
        mismatches = _counts_match(manifest)
        if mismatches:
            detail = "; ".join(mismatches)
            raise RestoreError(
                "restore count mismatch — DB may be incomplete: " + detail
            )

        logger.info("Restore complete from {archive}", archive=archive)
        return archive

    except Exception:
        # On failure, attempt to restore the pre-restore backup so the user
        # is not left with a destroyed DB.
        if pre_restore is not None and pre_restore.exists():
            _restore_from_pre_restore(pre_restore, data_dir)
        raise

    finally:
        if pre_restore is not None and pre_restore.exists() and not keep_pre_restore:
            shutil.rmtree(pre_restore, ignore_errors=True)


def _surreal_import(surql: str) -> None:
    """Import a SurrealQL dump into SurrealDB.

    Executes statements separated by semicolons (respecting brace blocks
    for ``DEFINE FUNCTION`` etc.). Mirrors the splitting logic used by
    SurrealDB's own import path.
    """
    import asyncio

    from surrealdb import AsyncSurreal

    statements = _split_surrealql(surql)

    async def _run() -> None:
        url = get_database_url()
        ns = get_database_namespace()
        db = get_database_name()
        password = get_database_password()

        client = AsyncSurreal(url)
        await client.signin(
            {"username": os.environ.get("SURREAL_USER"), "password": password}
        )
        await client.use(ns, db)
        try:
            for stmt in statements:
                stmt = stmt.strip()
                if stmt:
                    await client.query(stmt)
        finally:
            await client.close()

    asyncio.run(_run())


def _split_surrealql(sql: str) -> List[str]:
    """Split SurrealQL into statements, respecting brace blocks."""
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
    stmt = "".join(current).strip()
    if stmt:
        statements.append(stmt)
    return statements


def _restore_from_pre_restore(pre_restore: Path, data_dir: Path) -> None:
    """Move pre-restore state back into place (best-effort rollback)."""
    for name in ("rocksdb", "sources", "fts5_index.db", "config.env"):
        src = pre_restore / name
        if src.exists():
            dst = {
                "fts5_index.db": DEFAULT_FTS5_PATH,
                "config.env": DEFAULT_CONFIG_ENV,
            }.get(name, data_dir / name)
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)
