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
    cancel_approval,
    create_payload_hash,
    expire_overdue_approvals,
    get_approval,
    reject_order,
    request_order_approval,
)
from voiceops.services.exceptions import (
    AuthorizationError,
    BusinessRuleError,
    NotFoundError,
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
        self.execute = AsyncMock(
            return_value=SimpleNamespace(all=MagicMock(return_value=[]))
        )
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


def test_request_order_approval_rejects_non_draft_order(monkeypatch, audit_mock):
    order = make_order(status="approved")
    session = FakeSession([order])
    monkeypatch.setattr(
        approvals,
        "has_warehouse_access",
        AsyncMock(return_value=True),
    )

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
    ) as error:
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
    assert error.value.code == "role_not_permitted"



def test_expire_overdue_approvals_updates_and_audits(audit_mock):
    approval_id = uuid4()
    order_id = uuid4()
    warehouse_id = uuid4()
    session = FakeSession()
    session.execute.return_value.all.return_value = [
        SimpleNamespace(
            id=approval_id,
            order_id=order_id,
            warehouse_id=warehouse_id,
        )
    ]
    now = datetime.now(UTC)

    expired_count = asyncio.run(expire_overdue_approvals(session, now))

    assert expired_count == 1
    audit_mock.assert_awaited_once()
    assert audit_mock.await_args.kwargs["actor_user_id"] is None
    assert audit_mock.await_args.kwargs["action"] == "order_approval_expired"
    assert audit_mock.await_args.kwargs["entity_id"] == str(approval_id)


def test_get_approval_allows_operator_to_view_own_request():
    requester_id = uuid4()
    approval = make_approval(requester_id=requester_id)
    session = FakeSession([approval])
    session.execute.return_value.all.return_value = []

    result = asyncio.run(
        get_approval(
            session,
            approval_id=approval.id,
            user_id=requester_id,
            user_role="operator",
        )
    )

    assert result is approval


def test_get_approval_denies_analyst_even_for_own_request():
    requester_id = uuid4()
    approval = make_approval(requester_id=requester_id)
    session = FakeSession([approval])
    session.execute.return_value.all.return_value = []

    with pytest.raises(AuthorizationError, match="permission to view"):
        asyncio.run(
            get_approval(
                session,
                approval_id=approval.id,
                user_id=requester_id,
                user_role="analyst",
            )
        )


def test_get_approval_allows_manager_to_view_own_request():
    requester_id = uuid4()
    approval = make_approval(requester_id=requester_id)
    session = FakeSession([approval])
    session.execute.return_value.all.return_value = []

    result = asyncio.run(
        get_approval(
            session,
            approval_id=approval.id,
            user_id=requester_id,
            user_role="warehouse_manager",
        )
    )

    assert result is approval


def test_get_approval_rejects_operator_viewing_another_users_request():
    approval = make_approval()
    session = FakeSession([approval])
    session.execute.return_value.all.return_value = []

    with pytest.raises(AuthorizationError, match="permission to view"):
        asyncio.run(
            get_approval(
                session,
                approval_id=approval.id,
                user_id=uuid4(),
                user_role="operator",
            )
        )


def test_cancel_approval_allows_original_requester_and_audits(audit_mock):
    requester_id = uuid4()
    approval = make_approval(requester_id=requester_id)
    session = FakeSession([approval])
    session.execute.return_value.all.return_value = []

    result = asyncio.run(
        cancel_approval(
            session,
            approval_id=approval.id,
            requester_id=requester_id,
        )
    )

    assert result.status == "cancelled"
    assert result.decided_by == requester_id
    assert result.decided_at is not None
    audit_mock.assert_awaited_once()
    assert audit_mock.await_args.kwargs["action"] == "order_approval_cancelled"


def test_cancel_approval_rejects_non_requester():
    approval = make_approval()
    session = FakeSession([approval])
    session.execute.return_value.all.return_value = []

    with pytest.raises(AuthorizationError, match="original requester"):
        asyncio.run(
            cancel_approval(
                session,
                approval_id=approval.id,
                requester_id=uuid4(),
            )
        )


def test_cancel_approval_rejects_non_pending_status():
    requester_id = uuid4()
    approval = make_approval(requester_id=requester_id, status="executed")
    session = FakeSession([approval])
    session.execute.return_value.all.return_value = []

    with pytest.raises(BusinessRuleError, match="Only pending"):
        asyncio.run(
            cancel_approval(
                session,
                approval_id=approval.id,
                requester_id=requester_id,
            )
        )


def test_get_approval_returns_not_found_for_unknown_id():
    session = FakeSession([None])
    session.execute.return_value.all.return_value = []

    with pytest.raises(NotFoundError, match="Approval request not found"):
        asyncio.run(
            get_approval(
                session,
                approval_id=uuid4(),
                user_id=uuid4(),
                user_role="admin",
            )
        )


@pytest.mark.parametrize(
    ("role", "requester_is_actor", "warehouse_access", "expected_code"),
    [
        ("operator", False, True, "role_not_permitted"),
        ("warehouse_manager", True, True, "self_approval"),
        ("warehouse_manager", False, False, "warehouse_not_assigned"),
    ],
)
def test_approve_authorization_is_checked_before_status(
    monkeypatch,
    role,
    requester_is_actor,
    warehouse_access,
    expected_code,
):
    actor_id = uuid4()
    approval = make_approval(
        requester_id=actor_id if requester_is_actor else uuid4(),
        status="executed",
    )
    session = FakeSession([approval])
    access_mock = AsyncMock(return_value=warehouse_access)
    monkeypatch.setattr(approvals, "has_warehouse_access", access_mock)

    with pytest.raises(AuthorizationError) as error:
        asyncio.run(
            approve_order(
                session,
                approval_id=approval.id,
                approver_id=actor_id,
                approver_role=role,
            )
        )

    assert error.value.code == expected_code
    if role == "warehouse_manager" and not requester_is_actor:
        access_mock.assert_awaited_once()


def test_request_authorization_is_checked_before_order_status(monkeypatch):
    order = make_order(status="approved")
    session = FakeSession([order])
    access_mock = AsyncMock(return_value=False)
    monkeypatch.setattr(approvals, "has_warehouse_access", access_mock)

    with pytest.raises(AuthorizationError) as error:
        asyncio.run(
            request_order_approval(
                session,
                order_id=order.id,
                requester_id=uuid4(),
                requester_role="operator",
            )
        )

    assert error.value.code == "warehouse_not_assigned"
    access_mock.assert_awaited_once()


def test_reject_order_returns_code_for_non_pending_status(monkeypatch):
    actor_id = uuid4()
    approval = make_approval(requester_id=uuid4(), status="rejected")
    session = FakeSession([approval])
    monkeypatch.setattr(
        approvals,
        "has_warehouse_access",
        AsyncMock(return_value=True),
    )

    with pytest.raises(BusinessRuleError) as error:
        asyncio.run(
            reject_order(
                session,
                approval_id=approval.id,
                approver_id=actor_id,
                approver_role="warehouse_manager",
                reason="Duplicate decision.",
            )
        )

    assert error.value.code == "status_not_pending"


# F6 regression coverage: duplicate decisions, missing references, and list scoping.


def test_approve_order_rejects_approval_already_rejected():
    approval = make_approval(status="rejected")
    session = FakeSession([approval])

    with pytest.raises(BusinessRuleError) as error:
        asyncio.run(
            approve_order(
                session,
                approval_id=approval.id,
                approver_id=uuid4(),
                approver_role="admin",
            )
        )

    assert error.value.code == "status_not_pending"
    assert "rejected" in str(error.value)


def test_reject_order_rejects_approval_already_executed():
    approval = make_approval(status="executed")
    session = FakeSession([approval])

    with pytest.raises(BusinessRuleError) as error:
        asyncio.run(
            reject_order(
                session,
                approval_id=approval.id,
                approver_id=uuid4(),
                approver_role="admin",
                reason="Duplicate decision.",
            )
        )

    assert error.value.code == "already_executed"
    assert "executed" in str(error.value)


@pytest.mark.parametrize("operation", ["approve", "reject"])
def test_decision_returns_not_found_for_unknown_approval_id(operation):
    session = FakeSession([None])
    approval_id = uuid4()
    actor_id = uuid4()

    with pytest.raises(NotFoundError, match="Approval request not found"):
        if operation == "approve":
            asyncio.run(
                approve_order(
                    session,
                    approval_id=approval_id,
                    approver_id=actor_id,
                    approver_role="admin",
                )
            )
        else:
            asyncio.run(
                reject_order(
                    session,
                    approval_id=approval_id,
                    approver_id=actor_id,
                    approver_role="admin",
                    reason="Not approved.",
                )
            )

    session.scalar.assert_awaited_once()
    session.flush.assert_not_awaited()


def _scalar_result(values):
    return SimpleNamespace(
        scalars=MagicMock(
            return_value=SimpleNamespace(
                all=MagicMock(return_value=values)
            )
        )
    )


@pytest.mark.parametrize(
    ("role", "expected_result_count", "expected_where"),
    [
        ("admin", 2, None),
        ("warehouse_manager", 1, ("requested_by", "warehouse_id")),
        ("operator", 1, ("requested_by",)),
        ("analyst", 0, ("id IS NULL",)),
    ],
)
def test_list_approvals_applies_role_visibility_scope(
    role,
    expected_result_count,
    expected_where,
):
    user_id = uuid4()
    warehouse_id = uuid4()
    visible_approvals = [make_approval(), make_approval()]

    session = FakeSession()
    if role == "warehouse_manager":
        session.execute.side_effect = [
            _scalar_result([warehouse_id]),
            _scalar_result(visible_approvals[:1]),
        ]
    else:
        session.execute.return_value = _scalar_result(
            visible_approvals if role == "admin" else (
                visible_approvals[:1] if role == "operator" else []
            )
        )

    result = asyncio.run(
        approvals.list_approvals(
            session,
            user_id=user_id,
            user_role=role,
            limit=25,
            offset=5,
            expire_overdue=False,
        )
    )

    assert len(result) == expected_result_count

    final_statement = session.execute.await_args_list[-1].args[0]
    statement_text = str(final_statement)

    if expected_where is None:
        assert "WHERE" not in statement_text
    else:
        for fragment in expected_where:
            assert fragment in statement_text

    assert "LIMIT" in statement_text
    assert "OFFSET" in statement_text
