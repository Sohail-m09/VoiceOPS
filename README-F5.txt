# VoiceOps F5 — Read-only approval status in chat and voice

## What this patch changes

F5 adds one read-only approval-status capability to the existing LangGraph + MCP flow.

- Adds `get_approval_statuses`, a no-argument MCP tool.
- Uses the existing `list_approvals()` service, so visibility follows the established rules:
  - admin: all approval requests;
  - warehouse manager: requests in assigned warehouses plus their own requests;
  - operator: their own requests;
  - analyst: no approval records are returned.
- Derives the user ID and role from the trusted `ExecutionContext`. The tool accepts no user ID or warehouse ID from the model.
- Routes approval-related questions to a dedicated `ApprovalsAgent`.
- Reports `pending` as **awaiting approval — NOT executed yet** and `executed` as **approved and executed**.
- Reports `approved` without claiming execution has happened.
- Includes rejection/failure reasons when present.
- If the user asks chat/voice to request, approve, reject, or cancel an approval, the agent declines and directs them to the authenticated Approval Center workflow.
- Does not register any approval mutation tools.
- Calls the existing role-scoped list service with expiry transitions disabled, so reading status from chat/voice does not update approval records or create expiry audit events.
- If the user explicitly asks for pending approvals, the tool filters to pending records. Otherwise, it returns all visible statuses.

No database migration is required.

## Apply the patch

Extract the ZIP into your project root, `D:\VOICEOPS`, and allow it to overwrite the listed files.

PowerShell:

```powershell
Expand-Archive `
  -LiteralPath "$env:USERPROFILE\Downloads\VoiceOPS-F5-changes.zip" `
  -DestinationPath "D:\VOICEOPS" `
  -Force
```

The ZIP paths are relative to the project root (`src\...` and `tests\...`).

## Verify

Run these from `D:\VOICEOPS`:

```powershell
uv run pytest -v tests\test_approvals_agent.py tests\test_supervisor.py tests\test_agent_graph.py
uv run pytest -v tests\test_mcp_server.py tests\test_mcp_harness_adapter.py
uv run ruff check src\voiceops\agents\approvals.py src\voiceops\agents\approvals_tools.py src\voiceops\agents\graph.py src\voiceops\agents\response.py src\voiceops\agents\state.py src\voiceops\agents\supervisor.py src\voiceops\mcp\approvals_tools.py src\voiceops\mcp\harness_adapter.py src\voiceops\mcp\server.py tests\test_approvals_agent.py tests\test_agent_graph.py tests\test_agent_response.py tests\test_mcp_harness_adapter.py tests\test_mcp_server.py tests\test_supervisor.py
uv run pytest -v
uv run ruff check .
uv run alembic check
```

Send me the output if any command fails. Do not create or apply a migration for F5.
