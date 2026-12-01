from typing import Any

from fastmcp import FastMCP

from voiceops.agents.approvals_tools import (
    APPROVALS_TOOL_NAME,
    create_approvals_executor,
)
from voiceops.harness.context_manager import ExecutionContext


def register_approvals_tools(
    server: FastMCP,
    context: ExecutionContext,
) -> None:
    """Register read-only approval status lookup with the MCP server."""

    executor = create_approvals_executor(context)

    @server.tool
    async def get_approval_statuses() -> dict[str, Any]:
        """Read approval statuses visible to the authenticated user.

        This tool never requests, approves, rejects, cancels, or executes approvals.
        """

        return await executor.execute(
            tool_name=APPROVALS_TOOL_NAME,
            arguments={},
            context=context,
        )
