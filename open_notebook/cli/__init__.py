"""Packaged ``onpp`` Typer CLI (Commit 21).

Nine parity command groups (providers, settings, sources, transform, review,
inbox, story, style, sync), each delegating to
``open_notebook.services.parity`` via ``asyncio.run()``.
"""

from open_notebook.cli.main import app

__all__ = ["app"]
