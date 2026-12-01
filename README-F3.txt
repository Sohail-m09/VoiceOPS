VoiceOps Phase 7 Remediation - F3

Apply this patch from the root of D:\VOICEOPS. It contains five updated files:

- src/voiceops/services/exceptions.py
- src/voiceops/services/approvals.py
- src/voiceops/api/v1/approvals.py
- tests/test_approvals.py
- tests/test_api.py

Changes:
- BusinessRuleError and AuthorizationError now accept an optional `code` while
  preserving existing one-argument construction.
- Approval authorization denials receive stable reason codes:
  self_approval, role_not_permitted, warehouse_not_assigned.
- Duplicate/status denials receive status_not_pending or already_executed.
- Missing approval references are audited as approval_reference_invalid.
- API handlers write denial audit rows after the service transaction rolls
  back, then commit the audit row in a fresh transaction.
- Audit details are restricted to approval_id, action, actor_role, reason_code.
  Error messages, secrets, and request payloads are not copied into audit JSON.
- Authorization checks in request/approve/reject happen before state checks so
  unauthorized users do not learn the approval/order state.
- Approval GET and cancellation denials use the same safe audit structure.

No database migration is included or required.

Run from D:\VOICEOPS:

uv run pytest -v tests\test_approvals.py tests\test_api.py
uv run ruff check src\voiceops\services\exceptions.py src\voiceops\services\approvals.py src\voiceops\api\v1\approvals.py tests\test_approvals.py tests\test_api.py
uv run pytest -v
uv run ruff check .
uv run alembic check

The approval service test module was run in an isolated environment: 32 passed.
The API test module could not be executed in that environment because the
project's FastMCP and async database dependencies are not installed there.
Run all commands above in the project's own uv environment before committing.
