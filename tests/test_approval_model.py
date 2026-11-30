
from sqlalchemy import CheckConstraint

from voiceops.database.base import Base
from voiceops.database.models import Approval


def test_approval_model_is_registered_in_metadata():
    assert "approvals" in Base.metadata.tables


def test_approval_has_expected_columns():
    expected_columns = {
        "id",
        "action_type",
        "status",
        "order_id",
        "warehouse_id",
        "requested_by",
        "decided_by",
        "decision_reason",
        "request_payload",
        "payload_hash",
        "result_reference",
        "failure_reason",
        "created_at",
        "expires_at",
        "decided_at",
        "executed_at",
    }

    assert expected_columns == set(Approval.__table__.columns.keys())


def test_approval_foreign_keys_use_restrict():
    targets = {
        foreign_key.parent.name: foreign_key.target_fullname
        for foreign_key in Approval.__table__.foreign_keys
    }

    assert targets == {
        "order_id": "orders.id",
        "warehouse_id": "warehouses.id",
        "requested_by": "users.id",
        "decided_by": "users.id",
    }

    for foreign_key in Approval.__table__.foreign_keys:
        assert foreign_key.ondelete == "RESTRICT"


def test_approval_status_constraint_lists_every_lifecycle_state():
    constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in Approval.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }

    status_rule = constraints["ck_approvals_status"]

    for status in (
        "pending",
        "approved",
        "rejected",
        "cancelled",
        "expired",
        "executed",
        "failed",
    ):
        assert f"'{status}'" in status_rule


def test_approval_has_business_rule_constraints():
    names = {
        constraint.name
        for constraint in Approval.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }

    assert {
        "ck_approvals_action_type",
        "ck_approvals_status",
        "ck_approvals_order_reference",
        "ck_approvals_rejection_reason",
    } <= names


def test_approval_indexes_exist():
    indexes = {
        index.name: index
        for index in Approval.__table__.indexes
    }

    status_index = indexes["ix_approvals_status_warehouse_id"]

    assert tuple(
        column.name for column in status_index.columns
    ) == ("status", "warehouse_id")

    requester_index = indexes["ix_approvals_requested_by_created_at"]

    assert tuple(
        column.name for column in requester_index.columns
    ) == ("requested_by", "created_at")


def test_only_one_open_approval_is_allowed_per_order():
    indexes = {
        index.name: index
        for index in Approval.__table__.indexes
    }

    open_index = indexes["uq_approvals_one_open_per_order"]

    assert open_index.unique is True

    assert tuple(
        column.name for column in open_index.columns
    ) == ("order_id",)

    where_clause = str(
        open_index.dialect_options["postgresql"]["where"]
    )

    assert "pending" in where_clause
    assert "approved" in where_clause
    assert "rejected" not in where_clause


def test_approval_stores_no_secret_columns():
    columns = set(Approval.__table__.columns.keys())

    assert not {"password", "token", "api_key", "secret"} & columns
