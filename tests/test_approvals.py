
import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from voiceops.database.models.approval import Approval
from voiceops.services import approvals
from voiceops.services.approvals import (
    approve_order,
    create_payload_hash,
    reject_order,
    request_order_approval,
)
from voiceops.services.exceptions import (
    AuthorizationError,
    BusinessRuleError,
)


class AsyncTransaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakeSession:
    """Small asynchronous session double for approval service tests."""

    def __init__(self, scalar_values=None):
        self.scalar = AsyncMock(side_effect=scalar_values or [])
        self.execute = AsyncMock()
        self.added = []
        self.add = MagicMock(side_effect=self.added.append)
        self.begin = MagicMock(return_value=AsyncTransaction())
        self.flush = AsyncMock(side_effect=self._flush)

    async def _flush(self):
        for item in self.added:
            if isinstance(item, Approval) and item.id is None:
                item.id = uuid4()


@pytest.fixture
def audit_mock(monkeypatch):
    mock = AsyncMock()
    monkeypatch.setattr(
        "voiceops.services.approvals.AuditService.record_action",
        mock,
    )
    return mock


def make_order(*, status="draft"):
    return SimpleNamespace(
        id=uuid4(),
        order_number="TRF-TEST-001",
        source_warehouse_id=uuid4(),
        destination_warehouse_id=uuid4(),
        status=status,
    )


def make_approval(
    *,
    requester_id=None,
    status="pending",
    snapshot=None,
    expires_at=None,
):
    snapshot = snapshot or {
        "order_id": str(uuid4()),
        "order_number": "TRF-TEST-001",
        "source_warehouse_id": str(uuid4()),
        "destination_warehouse_id": str(uuid4()),
        "items": [
            {
                "product_id": str(uuid4()),
                "quantity_ordered": 5,
            }
        ],
    }

    return SimpleNamespace(
        id=uuid4(),
        action_type="order_approval",
        status=status,
        order_id=uuid4(),
        warehouse_id=uuid4(),
        requested_by=requester_id or uuid4(),
        decided_by=None,
        decision_reason=None,
        failure_reason=None,
        request_payload=snapshot,
        payload_hash=create_payload_hash(snapshot),
        result_reference=None,
        expires_at=expires_at or datetime.now(UTC) + timedelta(hours=1),
        decided_at=None,
        executed_at=None,
    )


def test_payload_hash_is_deterministic():
    snapshot = {
        "order_id": "order-1",
        "items": [
            {"product_id": "product-1", "quantity_ordered": 5},
        ],
    }

    assert create_payload_hash(snapshot) == create_payload_hash(snapshot)


def test_payload_hash_changes_when_order_contents_change():
    original = {
        "order_id": "order-1",
        "items": [
            {"product_id": "product-1", "quantity_ordered": 5},
        ],
    }

    modified = {
        "order_id": "order-1",
        "items": [
            {"product_id": "product-1", "quantity_ordered": 10},
        ],
    }

    assert create_payload_hash(original) != create_payload_hash(modified)


def test_payload_hash_is_independent_of_dictionary_key_order():
    first = {"order_id": "order-1", "quantity": 5}
    second = {"quantity": 5, "order_id": "order-1"}

    assert create_payload_hash(first) == create_payload_hash(second)


def test_request_order_approval_creates_pending_request(monkeypatch, audit_mock):
    order = make_order()
    requester_id = uuid4()
    snapshot = {
        "order_id": str(order.id),
        "order_number": order.order_number,
        "source_warehouse_id": str(order.source_warehouse_id),
        "destination_warehouse_id": str(order.destination_warehouse_id),
        "items": [],
    }

    session = FakeSession([order, requester_id, None])

    monkeypatch.setattr(
        approvals,
        "build_order_snapshot",
        AsyncMock(return_value=snapshot),
    )

    result = asyncio.run(
        request_order_approval(
            session,
            order_id=order.id,
            requester_id=requester_id,
            requester_role="operator",
        )
    )

    assert result.status == "pending"
    assert result.order_id == order.id
    assert result.warehouse_id == order.source_warehouse_id
    assert result.requested_by == requester_id
    assert result.payload_hash == create_payload_hash(snapshot)
    assert result.expires_at > datetime.now(UTC)
    assert result in session.added
    audit_mock.assert_awaited_once()


def test_request_order_approval_rejects_non_draft_order(audit_mock):
    order = make_order(status="approved")
    session = FakeSession([order])

    with pytest.raises(BusinessRuleError, match="Only draft"):
        asyncio.run(
            request_order_approval(
                session,
                order_id=order.id,
                requester_id=uuid4(),
                requester_role="operator",
            )
        )

    session.add.assert_not_called()
    audit_mock.assert_not_awaited()


def test_request_order_approval_rejects_unassigned_requester(
    monkeypatch,
    audit_mock,
):
    order = make_order()
    session = FakeSession([order])

    monkeypatch.setattr(
        approvals,
        "has_warehouse_access",
        AsyncMock(return_value=False),
    )

    with pytest.raises(AuthorizationError, match="not assigned"):
        asyncio.run(
            request_order_approval(
                session,
                order_id=order.id,
                requester_id=uuid4(),
                requester_role="operator",
            )
        )

    session.add.assert_not_called()
    audit_mock.assert_not_awaited()


def test_request_order_approval_rejects_existing_open_request(audit_mock):
    order = make_order()
    existing_approval = make_approval()
    requester_id = uuid4()

    session = FakeSession([order, requester_id, existing_approval])

    with pytest.raises(BusinessRuleError, match="already has an open"):
        asyncio.run(
            request_order_approval(
                session,
                order_id=order.id,
                requester_id=requester_id,
                requester_role="operator",
            )
        )

    session.add.assert_not_called()
    audit_mock.assert_not_awaited()


def test_approve_order_advances_order_and_records_execution(
    monkeypatch,
    audit_mock,
):
    requester_id = uuid4()
    approver_id = uuid4()
    order = make_order()
    snapshot = {
        "order_id": str(order.id),
        "order_number": order.order_number,
        "source_warehouse_id": str(order.source_warehouse_id),
        "destination_warehouse_id": str(order.destination_warehouse_id),
        "items": [],
    }
    approval = make_approval(
        requester_id=requester_id,
        snapshot=snapshot,
    )
    approval.order_id = order.id
    approval.warehouse_id = order.source_warehouse_id

    session = FakeSession([approval, order])

    monkeypatch.setattr(
        approvals,
        "has_warehouse_access",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        approvals,
        "build_order_snapshot",
        AsyncMock(return_value=snapshot),
    )

    result = asyncio.run(
        approve_order(
            session,
            approval_id=approval.id,
            approver_id=approver_id,
            approver_role="warehouse_manager",
        )
    )

    assert result.status == "executed"
    assert result.decided_by == approver_id
    assert result.executed_at is not None
    assert result.result_reference == str(order.id)
    assert order.status == "approved"
    audit_mock.assert_awaited_once()


def test_approve_order_prevents_self_approval(audit_mock):
    requester_id = uuid4()
    approval = make_approval(requester_id=requester_id)
    session = FakeSession([approval])

    with pytest.raises(AuthorizationError, match="own approval"):
        asyncio.run(
            approve_order(
                session,
                approval_id=approval.id,
                approver_id=requester_id,
                approver_role="warehouse_manager",
            )
        )

    audit_mock.assert_not_awaited()


def test_approve_order_rejects_operator_role(audit_mock):
    approval = make_approval()
    session = FakeSession([approval])

    with pytest.raises(AuthorizationError, match="Only warehouse managers"):
        asyncio.run(
            approve_order(
                session,
                approval_id=approval.id,
                approver_id=uuid4(),
                approver_role="operator",
            )
        )

    audit_mock.assert_not_awaited()


def test_approve_order_rejects_manager_without_warehouse_access(
    monkeypatch,
    audit_mock,
):
    approval = make_approval()
    session = FakeSession([approval])

    monkeypatch.setattr(
        approvals,
        "has_warehouse_access",
        AsyncMock(return_value=False),
    )

    with pytest.raises(AuthorizationError, match="not assigned"):
        asyncio.run(
            approve_order(
                session,
                approval_id=approval.id,
                approver_id=uuid4(),
                approver_role="warehouse_manager",
            )
        )

    audit_mock.assert_not_awaited()


def test_approve_order_marks_expired_request(
    monkeypatch,
    audit_mock,
):
    approver_id = uuid4()
    order = make_order()
    approval = make_approval(
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    approval.order_id = order.id
    approval.warehouse_id = order.source_warehouse_id

    session = FakeSession([approval, order])

    monkeypatch.setattr(
        approvals,
        "has_warehouse_access",
        AsyncMock(return_value=True),
    )

    result = asyncio.run(
        approve_order(
            session,
            approval_id=approval.id,
            approver_id=approver_id,
            approver_role="warehouse_manager",
        )
    )

    assert result.status == "expired"
    assert result.decided_by == approver_id
    assert order.status == "draft"
    audit_mock.assert_awaited_once()


def test_approve_order_marks_changed_snapshot_as_failed(
    monkeypatch,
    audit_mock,
):
    approver_id = uuid4()
    order = make_order()
    original_snapshot = {
        "order_id": str(order.id),
        "order_number": order.order_number,
        "source_warehouse_id": str(order.source_warehouse_id),
        "destination_warehouse_id": str(order.destination_warehouse_id),
        "items": [],
    }
    changed_snapshot = {
        **original_snapshot,
        "items": [
            {
                "product_id": str(uuid4()),
                "quantity_ordered": 99,
            }
        ],
    }

    approval = make_approval(snapshot=original_snapshot)
    approval.order_id = order.id
    approval.warehouse_id = order.source_warehouse_id

    session = FakeSession([approval, order])

    monkeypatch.setattr(
        approvals,
        "has_warehouse_access",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        approvals,
        "build_order_snapshot",
        AsyncMock(return_value=changed_snapshot),
    )

    result = asyncio.run(
        approve_order(
            session,
            approval_id=approval.id,
            approver_id=approver_id,
            approver_role="warehouse_manager",
        )
    )

    assert result.status == "failed"
    assert "changed" in result.failure_reason
    assert order.status == "draft"
    audit_mock.assert_awaited_once()


def test_approve_order_marks_non_draft_order_as_failed(
    monkeypatch,
    audit_mock,
):
    approver_id = uuid4()
    order = make_order(status="cancelled")
    approval = make_approval()
    approval.order_id = order.id
    approval.warehouse_id = order.source_warehouse_id

    session = FakeSession([approval, order])

    monkeypatch.setattr(
        approvals,
        "has_warehouse_access",
        AsyncMock(return_value=True),
    )

    result = asyncio.run(
        approve_order(
            session,
            approval_id=approval.id,
            approver_id=approver_id,
            approver_role="warehouse_manager",
        )
    )

    assert result.status == "failed"
    assert "no longer a draft" in result.failure_reason
    audit_mock.assert_awaited_once()


def test_reject_order_records_rejection_reason(audit_mock):
    approver_id = uuid4()
    approval = make_approval()
    session = FakeSession([approval])

    result = asyncio.run(
        reject_order(
            session,
            approval_id=approval.id,
            approver_id=approver_id,
            approver_role="admin",
            reason="Insufficient supporting information.",
        )
    )

    assert result.status == "rejected"
    assert result.decided_by == approver_id
    assert result.decision_reason == "Insufficient supporting information."
    audit_mock.assert_awaited_once()


def test_reject_order_rejects_blank_reason(audit_mock):
    session = FakeSession()

    with pytest.raises(BusinessRuleError, match="reason is required"):
        asyncio.run(
            reject_order(
                session,
                approval_id=uuid4(),
                approver_id=uuid4(),
                approver_role="admin",
                reason="   ",
            )
        )

    session.scalar.assert_not_awaited()
    audit_mock.assert_not_awaited()


def test_reject_order_marks_expired_request_and_audits(audit_mock):
    approver_id = uuid4()
    approval = make_approval(
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    session = FakeSession([approval])

    result = asyncio.run(
        reject_order(
            session,
            approval_id=approval.id,
            approver_id=approver_id,
            approver_role="admin",
            reason="Not approved.",
        )
    )

    assert result.status == "expired"
    assert result.decided_by == approver_id
    audit_mock.assert_awaited_once()


def test_request_order_approval_rejects_analyst_role():
    session = FakeSession()

    with pytest.raises(
        AuthorizationError,
        match="Only admins, warehouse managers, or operators",
    ):
        asyncio.run(
            request_order_approval(
                session,
                order_id=uuid4(),
                requester_id=uuid4(),
                requester_role="analyst",
            )
        )

    session.scalar.assert_not_awaited()
    session.add.assert_not_called()
