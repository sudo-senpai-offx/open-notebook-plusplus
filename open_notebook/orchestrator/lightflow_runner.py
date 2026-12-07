"""
Lightflow runner for ON++ orchestrator.

Wraps the lightflow CLI with ON++-specific conveniences:
- check-trigger: evaluate whether a workflow's trigger conditions are met
- list-workflows: discover available manifests
- dry-run: validate a manifest without executing
- start/resume/status: lifecycle operations
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Optional

ONPP_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = ONPP_ROOT / "open_notebook" / "orchestrator" / "manifests"
STATE_DIR = ONPP_ROOT / "open_notebook" / "orchestrator" / "state"


def _lightflow_cmd(*args: str, log_id: Optional[str] = None) -> subprocess.CompletedProcess:
    """Run the lightflow CLI with LIGHTFLOW_STATE_DIR set."""
    import os

    env = dict(os.environ)
    env["LIGHTFLOW_STATE_DIR"] = str(STATE_DIR)
    # Use the venv's lightflow binary if available, fall back to 'lightflow'
    lightflow_bin = ONPP_ROOT / ".venv" / "bin" / "lightflow"
    if not lightflow_bin.exists():
        lightflow_bin = "lightflow"
    return subprocess.run(
        [str(lightflow_bin), *args],
        env=env,
        capture_output=True,
        text=True,
    )


def list_workflows() -> list[str]:
    """Return sorted list of available workflow manifest names (without .yaml)."""
    if not WORKFLOWS_DIR.exists():
        return []
    return sorted(p.stem for p in WORKFLOWS_DIR.glob("*.yaml"))


def check_trigger(workflow: str) -> dict:
    """
    Evaluate whether a workflow's trigger conditions are met.

    Trigger schedules (cron, poll, webhook) are defined in the shell
    orchestrator's watch loop, not in the lightflow manifest. This function
    returns whether the workflow is eligible to run — for poll-based
    workflows, always eligible (the action decides if there's actual work).
    """
    manifest_path = WORKFLOWS_DIR / f"{workflow}.yaml"
    if not manifest_path.exists():
        return {"workflow": workflow, "triggered": False, "reason": "manifest_not_found"}

    # Poll-based workflows are always eligible; the action itself checks
    # whether there's actual work to do (e.g., new social posts).
    return {"workflow": workflow, "triggered": True, "trigger": {"kind": "poll"}}


def dry_run(workflow: str) -> bool:
    """Validate a manifest without executing."""
    manifest_path = WORKFLOWS_DIR / f"{workflow}.yaml"
    result = _lightflow_cmd("dry_run", "--lightflow", str(manifest_path))
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        return False
    print(result.stdout)
    return True


def start(workflow: str, log_id: str) -> int:
    """Start a workflow execution. Returns exit code (0=done, 2=paused at gate)."""
    manifest_path = WORKFLOWS_DIR / f"{workflow}.yaml"
    result = _lightflow_cmd("start", "--lightflow", str(manifest_path), "--log_id", log_id)
    print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    return result.returncode


def resume(
    log_id: str,
    stage: str,
    resolution: str = "APPROVE",
    payload: Optional[str] = None,
) -> int:
    """Resume a paused workflow at a gate."""
    args = ["resume", "--log_id", log_id, "--stage", stage, "--resolution", resolution]
    if payload:
        args.extend(["--payload", payload])
    result = _lightflow_cmd(*args)
    print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    return result.returncode


def status(log_id: str) -> dict:
    """Return the status of a workflow run."""
    result = _lightflow_cmd("status", "--log_id", log_id)
    if result.returncode != 0:
        return {"log_id": log_id, "status": "unknown", "error": result.stderr.strip()}
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"log_id": log_id, "status": result.stdout.strip()}


def visualize(log_id: str, output: str) -> bool:
    """Generate an interactive HTML DAG visualizer."""
    result = _lightflow_cmd("visualize", "--log_id", log_id, "--output", output)
    return result.returncode == 0


def main() -> None:
    parser = argparse.ArgumentParser(description="ON++ Lightflow runner")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List available workflows")

    p_check = sub.add_parser("check-trigger", help="Check if a workflow trigger fires")
    p_check.add_argument("workflow")

    p_dry = sub.add_parser("dry-run", help="Validate a manifest")
    p_dry.add_argument("workflow")

    p_start = sub.add_parser("start", help="Start a workflow")
    p_start.add_argument("workflow")
    p_start.add_argument("log_id")

    p_resume = sub.add_parser("resume", help="Resume a paused workflow")
    p_resume.add_argument("log_id")
    p_resume.add_argument("stage")
    p_resume.add_argument("--resolution", default="APPROVE")
    p_resume.add_argument("--payload", default=None)

    p_status = sub.add_parser("status", help="Get workflow status")
    p_status.add_argument("log_id")

    p_viz = sub.add_parser("visualize", help="Generate DAG visualizer")
    p_viz.add_argument("log_id")
    p_viz.add_argument("output")

    args = parser.parse_args()

    if args.command == "list":
        for wf in list_workflows():
            print(wf)
    elif args.command == "check-trigger":
        result = check_trigger(args.workflow)
        print(json.dumps(result, indent=2))
    elif args.command == "dry-run":
        ok = dry_run(args.workflow)
        sys.exit(0 if ok else 1)
    elif args.command == "start":
        sys.exit(start(args.workflow, args.log_id))
    elif args.command == "resume":
        sys.exit(resume(args.log_id, args.stage, args.resolution, args.payload))
    elif args.command == "status":
        print(json.dumps(status(args.log_id), indent=2))
    elif args.command == "visualize":
        ok = visualize(args.log_id, args.output)
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
