VoiceOps F6 — Final approval security and regression tests

This patch updates only:
  tests/test_approvals.py

F6 coverage added:
- Approving an already-rejected request is denied as a duplicate decision.
- Rejecting an already-executed request is denied.
- Approve and reject return NotFoundError for unknown approval IDs.
- list_approvals query scoping is checked for admin, warehouse_manager,
  operator, and analyst roles.
- Pagination clauses are asserted in the generated list query.

The uploaded project already contains tests for:
- Approval authorization-denial audit records and allowlisted audit details
  (tests/test_api.py).
- MCP tool allowlist and absence of approval mutation tools
  (tests/test_mcp_server.py).
- Approval status wording, trusted context scope, and chat mutation refusal
  (tests/test_approvals_agent.py).

Apply this file over the existing test file in D:\VOICEOPS.

PowerShell:
  Copy-Item `
    -LiteralPath "$env:USERPROFILE\Downloads\VoiceOPS-F6-changes\tests\test_approvals.py" `
    -Destination "D:\VOICEOPS\tests\test_approvals.py" `
    -Force

Then run:
  uv run pytest -v tests\test_approvals.py
  uv run pytest -v tests\test_api.py tests\test_mcp_server.py tests\test_approvals_agent.py
  uv run pytest -v
  uv run ruff check .
  uv run alembic check

No production code or database migration is changed in this F6 patch.
