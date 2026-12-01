from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

import voiceops.api.v1.approvals as approvals_api
import voiceops.api.v1.router as router_module
from voiceops.api.v1.dependencies import get_current_user, get_db
from voiceops.main import app
from voiceops.services.exceptions import (
    AuthorizationError,
    BusinessRuleError,
    NotFoundError,
)

client = TestClient(app)


@pytest.fixture(autouse=True)
def authenticated_api_tests():
    """Override authentication for API validation tests."""

    test_user = SimpleNamespace(
        id="00000000-0000-0000-0000-000000000001",
        full_name="Test Operator",
        email="operator@voiceops.demo",
        role="admin",
        is_active=True,
    )

    app.dependency_overrides[get_current_user] = lambda: test_user

    yield

    app.dependency_overrides.pop(get_current_user, None)


def test_api_routes_are_registered():
    response = client.get("/openapi.json")

    assert response.status_code == 200

    paths = response.json()["paths"]

    expected_paths = [
        "/api/v1/users",
        "/api/v1/users/{user_id}",
        "/api/v1/warehouses",
        "/api/v1/warehouses/{warehouse_id}",
        "/api/v1/products",
        "/api/v1/products/{product_id}",
        "/api/v1/inventory/{warehouse_id}",
        "/api/v1/orders/{order_number}",
        "/api/v1/orders/transfer",
        "/api/v1/shipments/{shipment_number}",
        "/api/v1/chat",
        "/api/v1/approvals",
        "/api/v1/approvals/{approval_id}",
        "/api/v1/approvals/{approval_id}/cancel",
        "/api/v1/approvals/orders/{order_id}/request",
        "/api/v1/approvals/{approval_id}/approve",
        "/api/v1/approvals/{approval_id}/reject",
    ]

    for path in expected_paths:
        assert path in paths


def test_invalid_user_uuid_returns_422():
    response = client.get("/api/v1/users/not-a-valid-uuid")

    assert response.status_code == 422


def test_transfer_order_rejects_missing_fields():
    response = client.post("/api/v1/orders/transfer", json={})

    assert response.status_code == 422


def test_transfer_order_rejects_invalid_uuid():
    response = client.post(
        "/api/v1/orders/transfer",
        json={
            "source_warehouse_id": "invalid-id",
            "destination_warehouse_id": "invalid-id",
            "items": [],
        },
    )

    assert response.status_code == 422


def test_transfer_order_rejects_non_list_items():
    response = client.post(
        "/api/v1/orders/transfer",
        json={
            "source_warehouse_id": "00000000-0000-0000-0000-000000000001",
            "destination_warehouse_id": "00000000-0000-0000-0000-000000000002",
            "items": "not-a-list",
        },
    )

    assert response.status_code == 422

@pytest.fixture
def warehouse_api_client(request):
    role = getattr(request, "param", "operator")
    test_user = SimpleNamespace(
        id=UUID("00000000-0000-0000-0000-000000000001"),
        full_name="Test Operator",
        email="operator@voiceops.demo",
        role=role,
        is_active=True,
    )

    session = SimpleNamespace(
        scalar=AsyncMock(),
        execute=AsyncMock(),
        add=Mock(),
        flush=AsyncMock(),
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )

    async def override_get_db():
        yield session

    previous_user_override = app.dependency_overrides.get(get_current_user)
    previous_db_override = app.dependency_overrides.get(get_db)

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db] = override_get_db

    try:
        with TestClient(app) as test_client:
            yield test_client, session, test_user
    finally:
        if previous_user_override is None:
            app.dependency_overrides.pop(get_current_user, None)
        else:
            app.dependency_overrides[get_current_user] = previous_user_override

        if previous_db_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous_db_override


def make_order():
    return SimpleNamespace(
        id=UUID("10000000-0000-0000-0000-000000000001"),
        order_number="ORD-TEST-001",
        source_warehouse_id=UUID("20000000-0000-0000-0000-000000000001"),
        destination_warehouse_id=UUID("30000000-0000-0000-0000-000000000001"),
    )


def make_order_response():
    now = datetime.now(UTC)

    return {
        "id": UUID("10000000-0000-0000-0000-000000000001"),
        "order_number": "ORD-TEST-001",
        "source_warehouse_id": UUID("20000000-0000-0000-0000-000000000001"),
        "destination_warehouse_id": UUID("30000000-0000-0000-0000-000000000001"),
        "status": "draft",
        "created_at": now,
        "items": [],
    }


def make_shipment():
    now = datetime.now(UTC)

    return SimpleNamespace(
        id=UUID("40000000-0000-0000-0000-000000000001"),
        shipment_number="SHP-TEST-001",
        order_id=UUID("10000000-0000-0000-0000-000000000001"),
        status="pending",
        delivered_at=None,
        received_at=None,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.parametrize(
    "access_results",
    [
        [False, False],
        [True, False],
        [False, True],
    ],
)
def test_order_read_denied_without_access_to_both_warehouses(
    warehouse_api_client,
    monkeypatch,
    access_results,
):
    client, session, _ = warehouse_api_client
    session.scalar.return_value = make_order()

    access_check = AsyncMock(side_effect=access_results)
    monkeypatch.setattr(
        router_module,
        "user_has_warehouse_access",
        access_check,
    )

    response = client.get("/api/v1/orders/ORD-TEST-001")

    assert response.status_code == 403
    assert access_check.await_count == 2
    audit_record = session.add.call_args.args[0]
    assert audit_record.action == "order_read_denied"
    assert audit_record.entity_type == "order"
    session.commit.assert_awaited_once()


@pytest.mark.parametrize(
    "access_results",
    [
        [True, True],
    ],
)
def test_order_read_allowed_with_access_to_both_warehouses(
    warehouse_api_client,
    monkeypatch,
    access_results,
):
    client, session, _ = warehouse_api_client
    session.scalar.return_value = make_order()

    access_check = AsyncMock(side_effect=access_results)
    monkeypatch.setattr(
        router_module,
        "user_has_warehouse_access",
        access_check,
    )

    class FakeOrderService:
        def __init__(self, db_session):
            self.session = db_session

        async def get_order_details(self, order):
            return make_order_response()

    monkeypatch.setattr(
        router_module,
        "OrderService",
        FakeOrderService,
    )

    response = client.get("/api/v1/orders/ORD-TEST-001")

    assert response.status_code == 200
    assert response.json()["order_number"] == "ORD-TEST-001"


@pytest.mark.parametrize(
    "access_results",
    [
        [False, False],
        [True, False],
        [False, True],
    ],
)
def test_shipment_read_denied_without_access_to_both_warehouses(
    warehouse_api_client,
    monkeypatch,
    access_results,
):
    client, session, _ = warehouse_api_client
    session.scalar.return_value = make_order()

    class FakeShipmentRepository:
        def __init__(self, db_session):
            self.session = db_session

        async def get_by_shipment_number(self, shipment_number):
            return make_shipment()

    monkeypatch.setattr(
        router_module,
        "ShipmentRepository",
        FakeShipmentRepository,
    )

    access_check = AsyncMock(side_effect=access_results)
    monkeypatch.setattr(
        router_module,
        "user_has_warehouse_access",
        access_check,
    )

    response = client.get("/api/v1/shipments/SHP-TEST-001")

    assert response.status_code == 403
    assert access_check.await_count == 2
    audit_record = session.add.call_args.args[0]
    assert audit_record.action == "shipment_read_denied"
    assert audit_record.entity_type == "shipment"
    session.commit.assert_awaited_once()


@pytest.mark.parametrize(
    "access_results",
    [
        [True, True],
    ],
)
def test_shipment_read_allowed_with_access_to_both_warehouses(
    warehouse_api_client,
    monkeypatch,
    access_results,
):
    client, session, _ = warehouse_api_client
    session.scalar.return_value = make_order()

    class FakeShipmentRepository:
        def __init__(self, db_session):
            self.session = db_session

        async def get_by_shipment_number(self, shipment_number):
            return make_shipment()

    monkeypatch.setattr(
        router_module,
        "ShipmentRepository",
        FakeShipmentRepository,
    )

    access_check = AsyncMock(side_effect=access_results)
    monkeypatch.setattr(
        router_module,
        "user_has_warehouse_access",
        access_check,
    )

    response = client.get("/api/v1/shipments/SHP-TEST-001")

    assert response.status_code == 200
    assert response.json()["shipment_number"] == "SHP-TEST-001"


def test_transfer_creation_denied_without_source_warehouse_access(
    warehouse_api_client,
    monkeypatch,
):
    client, session, _ = warehouse_api_client

    access_check = AsyncMock(return_value=False)
    monkeypatch.setattr(
        router_module,
        "user_has_warehouse_access",
        access_check,
    )

    response = client.post(
        "/api/v1/orders/transfer",
        json={
            "source_warehouse_id": "20000000-0000-0000-0000-000000000001",
            "destination_warehouse_id": "30000000-0000-0000-0000-000000000001",
            "items": [
                {
                    "product_id": "50000000-0000-0000-0000-000000000001",
                    "quantity_ordered": 5,
                }
            ],
        },
    )

    assert response.status_code == 403
    session.add.assert_called_once()


def test_admin_can_read_order_without_warehouse_assignment(
    warehouse_api_client,
    monkeypatch,
):
    client, session, test_user = warehouse_api_client
    test_user.role = "admin"
    session.scalar.return_value = make_order()

    class FakeOrderService:
        def __init__(self, db_session):
            self.session = db_session

        async def get_order_details(self, order):
            return make_order_response()

    monkeypatch.setattr(
        router_module,
        "OrderService",
        FakeOrderService,
    )

    response = client.get("/api/v1/orders/ORD-TEST-001")

    assert response.status_code == 200
    assert response.json()["order_number"] == "ORD-TEST-001"


def test_admin_can_read_shipment_without_warehouse_assignment(
    warehouse_api_client,
    monkeypatch,
):
    client, session, test_user = warehouse_api_client
    test_user.role = "admin"
    session.scalar.return_value = make_order()

    class FakeShipmentRepository:
        def __init__(self, db_session):
            self.session = db_session

        async def get_by_shipment_number(self, shipment_number):
            return make_shipment()

    monkeypatch.setattr(
        router_module,
        "ShipmentRepository",
        FakeShipmentRepository,
    )

    response = client.get("/api/v1/shipments/SHP-TEST-001")

    assert response.status_code == 200
    assert response.json()["shipment_number"] == "SHP-TEST-001"


def make_approval_response():
    now = datetime.now(UTC)

    return {
        "id": UUID("60000000-0000-0000-0000-000000000001"),
        "action_type": "order_approval",
        "status": "pending",
        "order_id": UUID("10000000-0000-0000-0000-000000000001"),
        "warehouse_id": UUID("20000000-0000-0000-0000-000000000001"),
        "requested_by": UUID("00000000-0000-0000-0000-000000000001"),
        "decided_by": None,
        "decision_reason": None,
        "failure_reason": None,
        "result_reference": None,
        "created_at": now,
        "expires_at": now + timedelta(hours=24),
        "decided_at": None,
        "executed_at": None,
    }


def test_request_approval_returns_created_response(
    warehouse_api_client,
    monkeypatch,
):
    client, _, test_user = warehouse_api_client
    expected = make_approval_response()

    request_mock = AsyncMock(return_value=expected)
    monkeypatch.setattr(
        approvals_api,
        "request_order_approval",
        request_mock,
    )

    response = client.post(
        "/api/v1/approvals/orders/10000000-0000-0000-0000-000000000001/request"
    )

    assert response.status_code == 201
    assert response.json()["status"] == "pending"

    request_mock.assert_awaited_once()
    assert request_mock.await_args.kwargs["requester_id"] == test_user.id
    assert request_mock.await_args.kwargs["requester_role"] == test_user.role


@pytest.mark.parametrize(
    ("service_exception", "expected_status"),
    [
        (NotFoundError("Order not found"), 404),
        (AuthorizationError("Warehouse access denied"), 403),
        (BusinessRuleError("Approval request already exists"), 409),
    ],
)
def test_request_approval_translates_service_errors(
    warehouse_api_client,
    monkeypatch,
    service_exception,
    expected_status,
):
    client, _, _ = warehouse_api_client

    request_mock = AsyncMock(side_effect=service_exception)
    monkeypatch.setattr(
        approvals_api,
        "request_order_approval",
        request_mock,
    )

    response = client.post(
        "/api/v1/approvals/orders/10000000-0000-0000-0000-000000000001/request"
    )

    assert response.status_code == expected_status


def test_list_approvals_returns_results_and_passes_pagination(
    warehouse_api_client,
    monkeypatch,
):
    client, _, test_user = warehouse_api_client

    list_mock = AsyncMock(return_value=[make_approval_response()])
    monkeypatch.setattr(
        approvals_api,
        "list_approvals",
        list_mock,
    )

    response = client.get("/api/v1/approvals?limit=20&offset=10")

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["status"] == "pending"

    list_mock.assert_awaited_once()
    assert list_mock.await_args.kwargs["user_id"] == test_user.id
    assert list_mock.await_args.kwargs["user_role"] == test_user.role
    assert list_mock.await_args.kwargs["limit"] == 20
    assert list_mock.await_args.kwargs["offset"] == 10


@pytest.mark.parametrize(
    "query",
    [
        "?limit=0",
        "?limit=101",
        "?offset=-1",
    ],
)
def test_list_approvals_rejects_invalid_pagination(
    warehouse_api_client,
    monkeypatch,
    query,
):
    client, _, _ = warehouse_api_client

    list_mock = AsyncMock(return_value=[])
    monkeypatch.setattr(
        approvals_api,
        "list_approvals",
        list_mock,
    )

    response = client.get(f"/api/v1/approvals{query}")

    assert response.status_code == 422
    list_mock.assert_not_awaited()

@pytest.mark.parametrize(
    "warehouse_api_client",
    ["admin"],
    indirect=True,
)
def test_approve_request_returns_executed_approval(
    warehouse_api_client,
    monkeypatch,
):
    client, _, test_user = warehouse_api_client

    expected = make_approval_response()
    expected["status"] = "executed"
    expected["decided_by"] = test_user.id
    expected["decided_at"] = datetime.now(UTC)
    expected["executed_at"] = datetime.now(UTC)
    expected["result_reference"] = "ORD-TEST-001"

    approve_mock = AsyncMock(return_value=expected)
    monkeypatch.setattr(
        approvals_api,
        "approve_order",
        approve_mock,
    )

    response = client.post(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001/approve"
    )

    assert response.status_code == 200
    assert response.json()["status"] == "executed"

    approve_mock.assert_awaited_once()
    assert approve_mock.await_args.kwargs["approver_id"] == test_user.id
    assert approve_mock.await_args.kwargs["approver_role"] == test_user.role

@pytest.mark.parametrize(
    "warehouse_api_client",
    ["admin"],
    indirect=True,
)
@pytest.mark.parametrize(
    ("service_exception", "expected_status"),
    [
        (NotFoundError("Approval not found"), 404),
        (AuthorizationError("Self-approval is prohibited"), 403),
        (BusinessRuleError("Approval is no longer pending"), 409),
    ],
)
def test_approve_request_translates_service_errors(
    warehouse_api_client,
    monkeypatch,
    service_exception,
    expected_status,
):
    client, _, _ = warehouse_api_client

    approve_mock = AsyncMock(side_effect=service_exception)
    monkeypatch.setattr(
        approvals_api,
        "approve_order",
        approve_mock,
    )

    response = client.post(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001/approve"
    )

    assert response.status_code == expected_status

@pytest.mark.parametrize(
    "warehouse_api_client",
    ["admin"],
    indirect=True,
)
def test_reject_request_returns_rejected_approval(
    warehouse_api_client,
    monkeypatch,
):
    client, _, test_user = warehouse_api_client

    expected = make_approval_response()
    expected["status"] = "rejected"
    expected["decided_by"] = test_user.id
    expected["decision_reason"] = "Stock discrepancy requires investigation."
    expected["decided_at"] = datetime.now(UTC)

    reject_mock = AsyncMock(return_value=expected)
    monkeypatch.setattr(
        approvals_api,
        "reject_order",
        reject_mock,
    )

    response = client.post(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001/reject",
        json={"reason": "Stock discrepancy requires investigation."},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"

    reject_mock.assert_awaited_once()
    assert reject_mock.await_args.kwargs["approver_id"] == test_user.id
    assert reject_mock.await_args.kwargs["approver_role"] == test_user.role
    assert (
        reject_mock.await_args.kwargs["reason"]
        == "Stock discrepancy requires investigation."
    )

@pytest.mark.parametrize(
    "warehouse_api_client",
    ["admin"],
    indirect=True,
)
def test_reject_request_translates_service_errors(
    warehouse_api_client,
    monkeypatch,
):
    client, _, _ = warehouse_api_client

    reject_mock = AsyncMock(
        side_effect=AuthorizationError("Self-approval is prohibited")
    )
    monkeypatch.setattr(
        approvals_api,
        "reject_order",
        reject_mock,
    )

    response = client.post(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001/reject",
        json={"reason": "Invalid transfer request."},
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"reason": ""},
        {"reason": "x" * 501},
    ],
)
@pytest.mark.parametrize(
    "warehouse_api_client",
    ["admin"],
    indirect=True,
)
def test_reject_request_validates_reason(
    warehouse_api_client,
    monkeypatch,
    payload,
):
    client, _, _ = warehouse_api_client

    reject_mock = AsyncMock(return_value=make_approval_response())
    monkeypatch.setattr(
        approvals_api,
        "reject_order",
        reject_mock,
    )

    response = client.post(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001/reject",
        json=payload,
    )

    assert response.status_code == 422
    reject_mock.assert_not_awaited()


@pytest.mark.parametrize(
    "warehouse_api_client",
    ["operator", "warehouse_manager", "admin"],
    indirect=True,
)
def test_supported_roles_can_request_approval(
    warehouse_api_client,
    monkeypatch,
):
    client, _, _ = warehouse_api_client

    request_mock = AsyncMock(return_value=make_approval_response())
    monkeypatch.setattr(
        approvals_api,
        "request_order_approval",
        request_mock,
    )

    response = client.post(
        "/api/v1/approvals/orders/"
        "10000000-0000-0000-0000-000000000001/request"
    )

    assert response.status_code == 201
    request_mock.assert_awaited_once()

@pytest.mark.parametrize(
    "warehouse_api_client",
    ["analyst"],
    indirect=True,
)
def test_analyst_cannot_request_approval_and_denial_is_audited(
    warehouse_api_client,
    monkeypatch,
):
    client, session, _ = warehouse_api_client

    request_mock = AsyncMock(return_value=make_approval_response())
    monkeypatch.setattr(
        approvals_api,
        "request_order_approval",
        request_mock,
    )

    response = client.post(
        "/api/v1/approvals/orders/"
        "10000000-0000-0000-0000-000000000001/request"
    )

    assert response.status_code == 403
    request_mock.assert_not_awaited()

    session.commit.assert_awaited_once()

    audit_record = session.add.call_args.args[0]
    assert audit_record.action == "authorization_denied"



def test_get_approval_returns_visible_approval(warehouse_api_client, monkeypatch):
    client, _, test_user = warehouse_api_client
    expected = make_approval_response()
    get_mock = AsyncMock(return_value=expected)
    monkeypatch.setattr(approvals_api, "get_approval", get_mock)

    response = client.get(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001"
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(expected["id"])
    get_mock.assert_awaited_once()
    assert get_mock.await_args.kwargs["approval_id"] == UUID(
        "60000000-0000-0000-0000-000000000001"
    )
    assert get_mock.await_args.kwargs["user_id"] == test_user.id
    assert get_mock.await_args.kwargs["user_role"] == test_user.role


def test_get_approval_denial_is_audited(warehouse_api_client, monkeypatch):
    client, session, _ = warehouse_api_client
    get_mock = AsyncMock(side_effect=AuthorizationError("Not visible"))
    monkeypatch.setattr(approvals_api, "get_approval", get_mock)

    response = client.get(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001"
    )

    assert response.status_code == 403
    audit_record = session.add.call_args.args[0]
    assert audit_record.action == "approval_authorization_denied"
    assert audit_record.entity_type == "approval"
    assert session.commit.await_count == 1


def test_get_approval_rejects_invalid_uuid(warehouse_api_client):
    client, _, _ = warehouse_api_client

    response = client.get("/api/v1/approvals/not-a-uuid")

    assert response.status_code == 422


def test_cancel_approval_returns_cancelled_request(warehouse_api_client, monkeypatch):
    client, _, test_user = warehouse_api_client
    expected = make_approval_response()
    expected["status"] = "cancelled"
    cancel_mock = AsyncMock(return_value=expected)
    monkeypatch.setattr(approvals_api, "cancel_approval", cancel_mock)

    response = client.post(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001/cancel"
    )

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    cancel_mock.assert_awaited_once()
    assert cancel_mock.await_args.kwargs["requester_id"] == test_user.id


@pytest.mark.parametrize(
    ("service_exception", "expected_status"),
    [
        (NotFoundError("Approval request not found"), 404),
        (AuthorizationError("Only the requester can cancel"), 403),
        (BusinessRuleError("Only pending approvals can be cancelled"), 409),
    ],
)
def test_cancel_approval_translates_service_errors(
    warehouse_api_client,
    monkeypatch,
    service_exception,
    expected_status,
):
    client, _, _ = warehouse_api_client
    cancel_mock = AsyncMock(side_effect=service_exception)
    monkeypatch.setattr(approvals_api, "cancel_approval", cancel_mock)

    response = client.post(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001/cancel"
    )

    assert response.status_code == expected_status


def test_cancel_approval_denial_is_audited(warehouse_api_client, monkeypatch):
    client, session, _ = warehouse_api_client
    cancel_mock = AsyncMock(side_effect=AuthorizationError("Not requester"))
    monkeypatch.setattr(approvals_api, "cancel_approval", cancel_mock)

    response = client.post(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001/cancel"
    )

    assert response.status_code == 403
    audit_record = session.add.call_args.args[0]
    assert audit_record.action == "approval_authorization_denied"
    assert session.commit.await_count == 1


@pytest.mark.parametrize(
    ("service_error", "expected_action", "expected_reason"),
    [
        (
            AuthorizationError("Sensitive self-approval detail", code="self_approval"),
            "approval_authorization_denied",
            "self_approval",
        ),
        (
            AuthorizationError("Sensitive role detail", code="role_not_permitted"),
            "approval_authorization_denied",
            "role_not_permitted",
        ),
        (
            AuthorizationError("Sensitive warehouse detail", code="warehouse_not_assigned"),
            "approval_authorization_denied",
            "warehouse_not_assigned",
        ),
        (
            BusinessRuleError("Sensitive status detail", code="status_not_pending"),
            "approval_duplicate_decision_denied",
            "status_not_pending",
        ),
        (
            BusinessRuleError("Sensitive execution detail", code="already_executed"),
            "approval_duplicate_decision_denied",
            "already_executed",
        ),
        (
            NotFoundError("Approval request not found"),
            "approval_reference_invalid",
            "approval_not_found",
        ),
    ],
)
@pytest.mark.parametrize(
    "warehouse_api_client",
    ["admin"],
    indirect=True,
)
def test_approval_service_denials_are_audited_with_allowlisted_details(
    warehouse_api_client,
    monkeypatch,
    service_error,
    expected_action,
    expected_reason,
):
    client, session, _ = warehouse_api_client
    monkeypatch.setattr(
        approvals_api,
        "approve_order",
        AsyncMock(side_effect=service_error),
    )

    response = client.post(
        "/api/v1/approvals/60000000-0000-0000-0000-000000000001/approve"
    )

    assert response.status_code in {403, 404, 409}
    audit_record = session.add.call_args.args[0]
    assert audit_record.action == expected_action
    assert audit_record.entity_type == "approval"
    assert audit_record.entity_id == "60000000-0000-0000-0000-000000000001"
    assert audit_record.details == {
        "approval_id": "60000000-0000-0000-0000-000000000001",
        "action": "approve",
        "actor_role": "admin",
        "reason_code": expected_reason,
    }
    assert "Sensitive" not in str(audit_record.details)
    session.commit.assert_awaited_once()


def test_approval_request_duplicate_is_audited(warehouse_api_client, monkeypatch):
    client, session, _ = warehouse_api_client
    monkeypatch.setattr(
        approvals_api,
        "request_order_approval",
        AsyncMock(
            side_effect=BusinessRuleError(
                "This order already has an open approval request.",
                code="approval_already_open",
            )
        ),
    )

    response = client.post(
        "/api/v1/approvals/orders/10000000-0000-0000-0000-000000000001/request"
    )

    assert response.status_code == 409
    audit_record = session.add.call_args.args[0]
    assert audit_record.action == "approval_duplicate_decision_denied"
    assert audit_record.details["action"] == "request_approval"
    assert audit_record.details["reason_code"] == "approval_already_open"
    session.commit.assert_awaited_once()
