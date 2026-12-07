"""
ON++ Hybrid Orchestrator — dockerless workflow automation.

Combines:
- lightflow (pure-Python DAG engine, zero daemon, passport.json state)
- Custom Python actions (thin wrappers around ON++ APIs and external services)
- Shell orchestrator (start services, health checks, run workflows)

No Docker, no Node.js, no n8n runtime. ~10 MB RAM overhead.
"""

from __future__ import annotations

__version__ = "1.0.0"
