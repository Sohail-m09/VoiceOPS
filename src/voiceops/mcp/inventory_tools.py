from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from voiceops.agents.inventory_tools import (
    INVENTORY_ACCESS_DENIED_MARKER,
    INVENTORY_NOT_FOUND_MARKER,
    INVENTORY_TOOL_NAME,
    InventoryAccessDeniedError,
    InventoryLookupError,
    create_inventory_executor,
)
from voiceops.harness.context_manager import ExecutionContext
from voiceops.harness.executor import ToolExecutionError


def register_inventory_tools(
    server: FastMCP,
    context: ExecutionContext,
) -> None:
    """Register inventory tools with the MCP server."""

    executor = create_inventory_executor(context)

    @server.tool
    async def get_inventory_stock(
        sku: str,
        warehouse_code: str,
    ) -> dict[str, Any]:
        """Retrieve actual stock quantities for a product at a warehouse."""

        try:
            return await executor.execute(
                tool_name=INVENTORY_TOOL_NAME,
                arguments={
                    "sku": sku,
                    "warehouse_code": warehouse_code,
                },
                context=context,
            )
        except ToolExecutionError as exc:
            cause = exc.__cause__

            # Keep the real reason visible to the client. Only these two
            # known, user-safe errors are labelled; anything else is re-raised.
            if isinstance(cause, InventoryAccessDeniedError):
                raise ToolError(INVENTORY_ACCESS_DENIED_MARKER) from exc

            if isinstance(cause, InventoryLookupError):
                raise ToolError(f"{INVENTORY_NOT_FOUND_MARKER}: {cause}") from exc

            raise
