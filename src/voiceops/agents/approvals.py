import re
from typing import Any

from voiceops.agents.approvals_tools import (
    APPROVALS_TOOL_NAME,
    create_approvals_executor,
)
from voiceops.agents.state import AgentResult, EvidenceItem, get_effective_request
from voiceops.harness.context_manager import ExecutionContext
from voiceops.harness.executor import ToolExecutionError, ToolExecutor
from voiceops.harness.policy_engine import PolicyDeniedError


class ApprovalsAgent:
    """Read-only specialist for authenticated approval status queries."""

    # Chat and voice are read-only. A message is a mutation REQUEST when any
    # clause of it starts (after optional politeness) with a mutation verb.
    # Status questions start with words like "has", "what", "show", "is".
    LEADING_POLITENESS_PATTERN = re.compile(
        r"^\s*"
        r"(?:(?:please|kindly)\s+)?"
        r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?"
        r"(?:(?:i|we)\s+(?:want|need|would\s+like)\s+to\s+)?"
        r"(?:go\s+ahead\s+and\s+)?"
        r"(?:please\s+)?",
        re.IGNORECASE,
    )

    MUTATION_COMMAND_PATTERN = re.compile(
        r"(?:request(?!\s+(?:the\s+)?(?:status|update|details?|info))"
        r"|submit|create|approve|reject|cancel|execute|confirm)\b",
        re.IGNORECASE,
    )

    CLAUSE_SPLIT_PATTERN = re.compile(
        r"[.,;!?]|\b(?:and|then|but|also)\b",
        re.IGNORECASE,
    )

    @classmethod
    def is_mutation_request(cls, text: str) -> bool:
        """Return True when the message asks to change an approval."""

        for clause in cls.CLAUSE_SPLIT_PATTERN.split(text):
            command = cls.LEADING_POLITENESS_PATTERN.sub(
                "",
                clause.strip(),
                count=1,
            )

            if cls.MUTATION_COMMAND_PATTERN.match(command):
                return True

        return False

    def __init__(self, tool_executor: ToolExecutor | None = None) -> None:
        self.tool_executor = tool_executor

    @staticmethod
    def _status_text(approval: dict[str, Any]) -> str:
        status = approval.get("status")
        order_number = approval.get("order_number") or approval.get("approval_id")
        reason = approval.get("failure_reason") or approval.get("decision_reason")

        if status == "pending":
            text = f"{order_number}: awaiting approval — NOT executed yet"
        elif status == "executed":
            text = f"{order_number}: approved and executed"
        elif status == "approved":
            text = f"{order_number}: approved, but execution is not yet confirmed"
        elif status == "rejected":
            text = f"{order_number}: rejected"
        elif status == "cancelled":
            text = f"{order_number}: cancelled"
        elif status == "expired":
            text = f"{order_number}: expired; nothing was executed"
        elif status == "failed":
            text = f"{order_number}: approval execution failed"
        else:
            text = f"{order_number}: status is {status or 'unknown'}"

        if reason and status in {"rejected", "failed"}:
            text += f" (reason: {reason})"

        return text

    @staticmethod
    def _failure(summary: str, error: str) -> dict[str, Any]:
        result: AgentResult = {
            "status": "failed",
            "summary": summary,
            "data": {},
        }
        return {
            "approvals_result": result,
            "completed_agents": ["approvals"],
            "evidence": [],
            "errors": [error],
        }

    async def run(self, state: dict[str, Any]) -> dict[str, Any]:
        request_text = get_effective_request(state)
        context_data = state.get("execution_context")

        if not isinstance(request_text, str) or not request_text.strip():
            return self._failure(
                "The approval status request is empty.",
                "Approval status request text is missing.",
            )

        if self.is_mutation_request(request_text):
            result: AgentResult = {
                "status": "success",
                "summary": (
                    "I can only read approval statuses in chat and voice. "
                    "To request, approve, reject, or cancel an approval, use the "
                    "authenticated Approval Center workflow."
                ),
                "data": {"read_only": True, "approvals": []},
            }
            return {
                "approvals_result": result,
                "completed_agents": ["approvals"],
                "evidence": [],
                "errors": [],
            }

        if not isinstance(context_data, dict):
            return self._failure(
                "The approval status request has no trusted execution context.",
                "Execution context is missing.",
            )

        try:
            context = ExecutionContext.model_validate(context_data)
        except Exception:
            return self._failure(
                "The approval status request has an invalid execution context.",
                "Execution context validation failed.",
            )

        try:
            executor = self.tool_executor or create_approvals_executor(context)
            result_data = await executor.execute(
                tool_name=APPROVALS_TOOL_NAME,
                arguments={},
                context=context,
            )
        except PolicyDeniedError:
            return self._failure(
                "Your role is not permitted to view approval requests.",
                "Approval status tool access was denied.",
            )
        except ToolExecutionError:
            return self._failure(
                "Approval statuses could not be retrieved.",
                "Approval status tool execution failed.",
            )
        except Exception:
            return self._failure(
                "Approval statuses could not be retrieved.",
                "Approval status investigation failed.",
            )

        approvals = result_data.get("approvals", [])
        if not approvals:
            summary = "There are no approval requests visible to your account."
        else:
            summary = "Approval status:\n" + "\n".join(
                f"- {self._status_text(item)}" for item in approvals
            )

        result: AgentResult = {
            "status": "success",
            "summary": summary,
            "data": result_data,
        }
        evidence: EvidenceItem = {
            "source": "postgresql.approvals",
            "description": (
                "Approval statuses retrieved using the existing role-scoped "
                "list_approvals service."
            ),
            "data": result_data,
        }

        return {
            "approvals_result": result,
            "completed_agents": ["approvals"],
            "evidence": [evidence],
            "errors": [],
        }
