import asyncio
import sys
from uuid import uuid4

from fastmcp import Client

from voiceops.agents.inventory_tools import (
    INVENTORY_TOOL_NAME,
    _get_inventory_stock,
    create_inventory_executor,
)
from voiceops.database.connection import AsyncSessionLocal, engine
from voiceops.harness.context_manager import ContextManager, ExecutionContext
from voiceops.mcp.harness_adapter import create_mcp_tool_executor
from voiceops.mcp.server import create_mcp_server

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

CASES = [("SKU-0001", "WH-PUN-01"), ("SKU-0001", "PUN-01"), ("SKU-0001", "Pune")]


def chain(exc):
    seen, lines = set(), []
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        lines.append(f"{type(exc).__module__}.{type(exc).__name__}: {exc}")
        exc = exc.__cause__ or exc.__context__
    return lines


async def main():
    print("DB:", engine.url.render_as_string(hide_password=True))
    ctx = ContextManager.create_context(
        user_id=uuid4(), user_role="admin", request_text="diagnostic"
    )
    rt = ExecutionContext.model_validate(ctx.model_dump(mode="json"))
    print("context round-trip equal:", rt == ctx)

    inner = create_inventory_executor(ctx)
    async with Client(create_mcp_server(ctx)) as client:
        outer = create_mcp_tool_executor(client, trusted_context=ctx)
        for sku, wh in CASES:
            print(f"\n=== sku={sku!r} warehouse_code={wh!r}")
            args = {"sku": sku, "warehouse_code": wh}
            layers = [
                ("A direct handler", lambda: _get_inventory_stock(
                    sku=sku, warehouse_code=wh, context=ctx,
                    session_factory=AsyncSessionLocal)),
                ("B inner executor", lambda: inner.execute(
                    tool_name=INVENTORY_TOOL_NAME, arguments=args, context=ctx)),
                ("C outer->MCP->inner", lambda: outer.execute(
                    tool_name=INVENTORY_TOOL_NAME, arguments=args, context=ctx)),
            ]
            for label, run in layers:
                try:
                    print(label, "OK", await run())
                except Exception as exc:
                    print(label, "FAILED")
                    for line in chain(exc):
                        print("    ", line)
    await engine.dispose()


asyncio.run(main())
