#!/usr/bin/env python3
"""Recover a torn-manifest SurrealKV database by restoring the newest intact backup.

Usage:
    python scripts/safe_start.py recover \
        --data-dir /path/to/surreal_data/mydatabase.db \
        --startup-log /tmp/opencode/surrealdb.log
"""
import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

TORN_PATTERNS = [
    "Failed to load manifest",
    "Error loading table",
    "torn-manifest",
    "corruption",
    "problem with the database",
    "holds a RocksDB database written by SurrealDB 3.x",
]


def is_torn(log: str) -> bool:
    return any(p in log for p in TORN_PATTERNS)


def newest_inner_mtime(path: Path) -> float:
    """Directory names lie under os.rename. Use the newest mtime of any file inside."""
    try:
        return max(f.stat().st_mtime for f in path.rglob("*") if f.is_file())
    except (ValueError, OSError):
        return 0


def find_best_backup(data_dir: Path) -> Path | None:
    backup_dir = data_dir.parent / "backups"
    if not backup_dir.exists():
        return None
    candidates = [p for p in backup_dir.iterdir() if p.is_dir() and p.name.startswith("db.")]
    return max(candidates, key=newest_inner_mtime) if candidates else None


def recover(data_dir: Path, startup_log: Path) -> bool:
    log = startup_log.read_text(errors="replace") if startup_log.exists() else ""
    if not is_torn(log):
        print(f"Not torn-manifest. Log tail: {log[-400:]}", file=sys.stderr)
        return False

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    corrupt = data_dir.with_name(f"{data_dir.name}.CORRUPT-{ts}")
    data_dir.rename(corrupt)  # NEVER delete — preserve for forensics
    print(f"Corrupt DB moved to {corrupt}", file=sys.stderr)

    backup = find_best_backup(data_dir)
    if not backup:
        print("No backup found. Cannot auto-restore.", file=sys.stderr)
        return False

    shutil.copytree(backup, data_dir)
    print(f"Restored from {backup}", file=sys.stderr)

    # Remove stale LOCK from restored backup (safe — no process running)
    (data_dir / "LOCK").unlink(missing_ok=True)
    return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="SurrealKV torn-manifest recovery")
    ap.add_argument("action", choices=["recover"])
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--startup-log", type=Path, required=True)
    a = ap.parse_args()
    sys.exit(0 if recover(a.data_dir, a.startup_log) else 1)
