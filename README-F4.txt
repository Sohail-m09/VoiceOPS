VoiceOps F4 - Both-warehouse REST authorization

Contents:
- src/voiceops/api/v1/router.py
- tests/test_api.py

Apply from D:\VoiceOPS by extracting this ZIP into the project root.

Behavior:
- Non-admin users must have access to BOTH source and destination warehouses
  to read an order or shipment.
- Access to source only, destination only, or neither is denied.
- Admin bypass remains in user_has_warehouse_access.
- Denials are recorded as order_read_denied or shipment_read_denied.
- Transfer-order creation behavior is unchanged.
- No database migration is included or expected.

Verification:
  uv run pytest -v tests\test_api.py
  uv run ruff check src\voiceops\api\v1\router.py tests\test_api.py
  uv run pytest -v
  uv run ruff check .
  uv run alembic check

The ZIP was syntax-checked and checked for the configured 100-character
line limit. Runtime tests must be run in the project's local environment.
