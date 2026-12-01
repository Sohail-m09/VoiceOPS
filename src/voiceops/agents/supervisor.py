
import re

from voiceops.agents.state import (
    AgentName,
    RequestIntent,
    VoiceOpsState,
    get_effective_request,
)


class SupervisorAgent:
    """Classifies requests and selects warehouse specialist agents."""

    INVENTORY_KEYWORDS = {
        "inventory",
        "stock",
        "quantity",
        "available",
        "availability",
        "warehouse",
        "product",
        "sku",
        "replenishment",
        "adjustment",
    }

    ORDER_KEYWORDS = {
        "order",
        "orders",
        "purchase",
        "purchased",
        "ord-",
    }

    SHIPMENT_KEYWORDS = {
        "shipment",
        "shipments",
        "shipping",
        "delivery",
        "deliveries",
        "delayed",
        "delay",
        "tracking",
        "dispatch",
        "transit",
        "dispatched",
        "shipped",
        "arrival",
    }

    KNOWLEDGE_KEYWORDS = {
        "sop",
        "procedure",
        "procedures",
        "policy",
        "policies",
        "guideline",
        "guidelines",
        "protocol",
        "protocols",
        "process",
        "processes",
        "work instruction",
        "standard operating procedure",
    }

    PROCEDURAL_PATTERNS = (
        # Questions asking what an operator or staff member should do.
        r"\bwhat\s+should\s+(?:an?\s+)?"
        r"(?:operator|staff|employee|worker|user)\s+do\b",

        # Questions asking what should happen in a particular situation.
        r"\bwhat\s+should\s+happen\b",
        r"\bwhat\s+happens\s+if\b",
        r"\bwhat\s+to\s+do\s+if\b",

        # Questions asking how an operational task should be performed.
        r"\bhow\s+should\s+(?:an?\s+)?"
        r"(?:operator|staff|employee|worker)\b",

        # Permission, authorization, or restrictions on operational actions.
        r"\b(?:can|may|should|must)\b"
        r".{0,100}\b(?:directly|adjust|modify|change|"
        r"update|override|approve|reconcile)\b",

        # Requests for steps or instructions.
        r"\bsteps?\s+to\b",
        r"\bhow\s+to\s+(?:perform|handle|process|manage)\b",
    )

    @staticmethod
    def _contains_keyword(text: str, keywords: set[str]) -> bool:
        """Check whether a request contains any configured keyword."""

        for keyword in keywords:
            if keyword.endswith("-"):
                if keyword in text:
                    return True
            else:
                pattern = rf"\b{re.escape(keyword)}\b"
                if re.search(pattern, text):
                    return True

        return False

    @staticmethod
    def _has_procedural_intent(text: str) -> bool:
        """Detect procedural or policy questions without requiring SOP keywords."""

        return any(
            re.search(pattern, text)
            for pattern in SupervisorAgent.PROCEDURAL_PATTERNS
        )

    def classify_request(
        self,
        request_text: str,
    ) -> tuple[RequestIntent, list[AgentName]]:
        """Determine the request intent and required specialist agents."""

        normalized_text = request_text.lower().strip()

        if not normalized_text:
            return "unknown", []

        # Approval-related requests are handled by a dedicated read-only
        # specialist. It never performs approval mutations.
        if self._contains_keyword(
            normalized_text,
            {"approval", "approvals"},
        ):
            return "approvals", ["approvals"]

        selected_agents: list[AgentName] = []

        has_explicit_knowledge = self._contains_keyword(
            normalized_text,
            self.KNOWLEDGE_KEYWORDS,
        )

        has_procedural_intent = self._has_procedural_intent(
            normalized_text
        )

        has_knowledge = has_explicit_knowledge or has_procedural_intent

        # Explicit operational actions should still select Inventory,
        # even when the same request also asks about an SOP.
        inventory_action_pattern = (
            r"\b(check|show|get|find|lookup|look up|"
            r"how many|calculate|verify)\b"
            r".{0,60}\b(inventory|stock|quantity|sku|product)\b"
        )

        has_inventory_action = bool(
            re.search(inventory_action_pattern, normalized_text)
        )

        has_inventory = self._contains_keyword(
            normalized_text,
            self.INVENTORY_KEYWORDS,
        )

        if has_inventory and (
            not has_knowledge or has_inventory_action
        ):
            selected_agents.append("inventory")

        has_order = self._contains_keyword(
            normalized_text,
            self.ORDER_KEYWORDS,
        )

        has_shipment = self._contains_keyword(
            normalized_text,
            self.SHIPMENT_KEYWORDS,
        )

        if has_order:
            selected_agents.append("order")

        if has_shipment or (
            has_order
            and any(
                keyword in normalized_text
                for keyword in ("delay", "delayed", "delivery", "tracking")
            )
        ):
            if "shipment" not in selected_agents:
                selected_agents.append("shipment")

        if has_knowledge:
            selected_agents.append("knowledge")

        if not selected_agents:
            return "unknown", []

        if len(selected_agents) > 1:
            return "mixed", selected_agents

        return selected_agents[0], selected_agents

    def run(self, state: VoiceOpsState) -> dict:
        """Return the Supervisor's state updates."""

        request_text = get_effective_request(state)

        intent, selected_agents = self.classify_request(
            request_text
        )

        return {
            "intent": intent,
            "selected_agents": selected_agents,
        }
