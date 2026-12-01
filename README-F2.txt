VoiceOps Phase 7 Remediation - F2 patch

This patch contains four updated files. Extract the ZIP into the root of your
D:\VoiceOPS project and allow the four files to be overwritten.

Changes:
- Expire overdue pending/approved approvals transactionally.
- Write one system-attributed audit record per expired approval.
- Run expiry during new approval requests, approval listing, approval lookup,
  and cancellation.
- Add GET /api/v1/approvals/{approval_id} with role-scoped visibility:
  admin = all; warehouse_manager = assigned warehouses or own requests;
  operator = own requests; analyst/other roles = none.
- Add POST /api/v1/approvals/{approval_id}/cancel; only the original requester
  can cancel a pending request. Cancellation locks the row and audits it.
- Audit denied approval lookup/cancellation attempts in the API layer.
- Add service and API tests for expiry, visibility, cancellation and errors.

No migration is included or required by these changes; the existing Approval
model already contains the fields used by the implementation.

Verification note:
The Python files passed compileall and all added lines are within the configured
100-character limit. I could not execute the pytest suite in this environment:
the uploaded project dependencies (including pgvector) and its DATABASE_URL
configuration are not available here. Run the verification commands in the
README response from your own project environment before committing.
