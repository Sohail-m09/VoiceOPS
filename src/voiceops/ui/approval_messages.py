
def approval_outcome_message(
    approval_status: str,
    failure_reason: str | None = None,
) -> tuple[str, str]:
    """Return the correct UI message for an approval outcome."""

    if approval_status == "executed":
        return (
            "success",
            "Approved and executed. The order status is now approved.",
        )

    if approval_status == "rejected":
        return "info", "Request rejected."

    if approval_status == "failed":
        reason = failure_reason or "The backend could not execute the approval."
        return (
            "warning",
            f"Approved by you but NOT executed: {reason}",
        )

    if approval_status == "expired":
        return (
            "warning",
            "This request has expired. Nothing was executed.",
        )

    return (
        "info",
        f"Approval request status: {approval_status}.",
    )
