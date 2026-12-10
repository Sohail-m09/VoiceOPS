
from typing import Any

from fastmcp import FastMCP

from voiceops.agents.approvals_tools import _get_approval_statuses
from voiceops.database.connection import AsyncSessionLocal
from voiceops.harness.context_manager import ExecutionContext


def register_approvals_tools(
    server: FastMCP,
    context: ExecutionContext,
) -> None:
    """Register read-only approval status lookup with the MCP server."""

    @server.tool
    async def get_approval_statuses() -> dict[str, Any]:
        """Read approval statuses visible to the authenticated user.

        This tool never requests, approves, rejects, cancels, or executes approvals.
        """
        return await _get_approval_statuses(
            context=context,
            session_factory=AsyncSessionLocal,
        )
