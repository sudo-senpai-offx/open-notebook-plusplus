"""No-op command for testing dispatcher reconciliation.

Sleeps briefly then returns success. Used by system tests to seed
held/running commands without running the full pipeline — keeping the
dispatcher reconciliation test fast and deterministic instead of running
process_source twice (once before kill, once after).
"""

import asyncio

from surreal_commands import CommandInput, CommandOutput, command


class NoopInput(CommandInput):
    pass


class NoopOutput(CommandOutput):
    success: bool = True


@command("noop", app="open_notebook")
async def noop_command(input_data: NoopInput) -> NoopOutput:
    """No-op command that succeeds immediately."""
    await asyncio.sleep(0.01)
    return NoopOutput(success=True)
