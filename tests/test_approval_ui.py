
import pytest

from voiceops.ui.approval_messages import approval_outcome_message


@pytest.mark.parametrize(
    ("status", "failure_reason", "expected_type", "expected_text"),
    [
        (
            "executed",
            None,
            "success",
            "Approved and executed. The order status is now approved.",
        ),
        ("rejected", None, "info", "Request rejected."),
        (
            "failed",
            "Order contents changed.",
            "warning",
            "Approved by you but NOT executed: Order contents changed.",
        ),
        (
            "expired",
            None,
            "warning",
            "This request has expired. Nothing was executed.",
        ),
    ],
)
def test_approval_outcome_message(
    status,
    failure_reason,
    expected_type,
    expected_text,
):
    assert approval_outcome_message(status, failure_reason) == (
        expected_type,
        expected_text,
    )
