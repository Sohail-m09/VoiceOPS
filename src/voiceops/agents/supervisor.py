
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
        "workflow",
        "workflows",
        "work instruction",
        "standard operating procedure",
        "receiving",
        "putaway",
        "quarantine",
        "safety",
        "responsibilities",
        "fulfillment",
    }

    PROCEDURAL_PATTERNS = (
        # Questions asking what an operator or staff member should do.
        r"\bwhat\s+should\s+(?:an?\s+)?"
        r"(?:operator|staff|employee|worker|user)\s+do\b",

        # Explanations of how employees should manage operational situations.
        r"\b(?:explain|describe)\s+how\b"
        r".{0,100}\b(?:should|must|can)\b"
        r".{0,100}\b(?:manage|handle|prevent|control|process)\b",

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

                # Explanatory requests about operational workflows.
        r"\b(?:explain|describe|outline)\b"
        r".{0,100}\b(?:workflow|process|procedure|"
        r"receiving|putaway|quarantine|fulfillment|safety)\b",

        # General questions about how warehouse employees should work.
        r"\bhow\s+should\b"
        r".{0,100}\b(?:warehouse\s+)?"
        r"(?:employees?|staff|operators?|workers?)\b",

        # Questions asking how a warehouse workflow operates.
        r"\bhow\s+does\b"
        r".{0,100}\b(?:warehouse|receiving|putaway|"
        r"quarantine|fulfillment)\b",

        # Requests for an explanation of responsibilities.
        r"\b(?:explain|describe)\b"
        r".{0,100}\b(?:responsibilities|duties|roles)\b",

    )

    # Questions about WHO may approve something are policy (SOP) questions.
    # They are noun-independent on purpose: "orders", "shipments" and
    # "adjustments" must not be needed in the pattern.
    AUTHORITY_PATTERNS = (
        r"\bwho\s+(?:can\s+|must\s+|should\s+)?"
        r"(?:approves?|authori[sz]es?|signs?\s+off)\b",
        r"\bwho\s+(?:gives|grants|provides)\s+(?:the\s+)?"
        r"(?:final\s+)?approval\b",
        r"\bwho\s+(?:is|are)\s+(?:responsible|authori[sz]ed)\s+"
        r"(?:for|to)\s+approv",
        r"\b(?:what|which)\s+approvals?\s+(?:is|are)\s+"
        r"(?:needed|required|necessary)\b",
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

    @staticmethod
    def _has_authority_intent(text: str) -> bool:
        """Detect 'who approves ...' style policy questions."""

        return any(
            re.search(pattern, text)
            for pattern in SupervisorAgent.AUTHORITY_PATTERNS
        )

    @staticmethod
    def _remove_authority_clause(text: str) -> str:
        """Keep authority-question nouns from triggering operational agents."""

        authority_match = next(
            (
                match
                for pattern in SupervisorAgent.AUTHORITY_PATTERNS
                if (match := re.search(pattern, text)) is not None
            ),
            None,
        )
        if authority_match is None:
            return text

        separators = list(
            re.finditer(r"\b(?:and|but|also|then)\b|[,;.!?]", text, re.IGNORECASE)
        )
        previous = next(
            (item for item in reversed(separators) if item.end() <= authority_match.start()),
            None,
        )
        following = None
        for item in separators:
            if item.start() < authority_match.end():
                continue

            if item.group().lower() in {"and", "but", "also", "then"}:
                remaining_clause = text[item.end() :]
                if not re.match(
                    r"\s*(?:please\s+)?"
                    r"(?:check|show|get|find|lookup|look\s+up|track|"
                    r"verify|retrieve|calculate|how\s+many)\b",
                    remaining_clause,
                    re.IGNORECASE,
                ):
                    continue

            following = item
            break

        clause_start = previous.end() if previous else 0
        clause_end = following.end() if following else len(text)
        remaining = f"{text[:clause_start]} {text[clause_end:]}"
        return remaining.strip(" ,;.!?")

    def classify_request(
        self,
        request_text: str,
    ) -> tuple[RequestIntent, list[AgentName]]:
        """Determine the request intent and required specialist agents."""

        normalized_text = request_text.lower().strip()

        if not normalized_text:
            return "unknown", []

        selected_agents: list[AgentName] = []

        has_explicit_knowledge = self._contains_keyword(
            normalized_text,
            self.KNOWLEDGE_KEYWORDS,
        )

        has_procedural_intent = self._has_procedural_intent(
            normalized_text
        )

        has_authority_intent = self._has_authority_intent(normalized_text)

        has_knowledge = (
            has_explicit_knowledge
            or has_procedural_intent
            or has_authority_intent
        )
        routing_text = (
            self._remove_authority_clause(normalized_text)
            if has_authority_intent
            else normalized_text
        )

        has_approval_intent = self._contains_keyword(
            normalized_text,
            {"approval", "approvals"},
        )

        inventory_action_pattern = (
            r"\b(check|show|get|find|lookup|look up|"
            r"how many|calculate|verify)\b"
            r".{0,60}\b(inventory|stock|quantity|sku|product)\b"
        )

        order_action_pattern = (
            r"\b(check|show|get|find|lookup|look up|"
            r"retrieve|verify)\b"
            r".{0,60}\b(order|orders|purchase)\b"
        )

        order_status_pattern = (
            r"\b(?:what\s+is|show|check|get|find)\b"
            r".{0,40}\bstatus\b"
            r".{0,40}\b(?:order|orders|ord-\w+)\b"
        )

        shipment_action_pattern = (
            r"\b(track|check|show|get|find|lookup|look up|"
            r"verify)\b"
            r".{0,60}\b(shipment|shipments|delivery|deliveries)\b"
        )

        has_inventory_action = bool(
            re.search(inventory_action_pattern, routing_text)
        )
        has_order_action = bool(
            re.search(order_action_pattern, routing_text)
            or re.search(order_status_pattern, routing_text)
        )
        has_shipment_action = bool(
            re.search(shipment_action_pattern, routing_text)
        )

        has_explicit_operational_action = (
            has_inventory_action
            or has_order_action
            or has_shipment_action
        )

        # Authority-only questions are policy questions.
        # If another operational intent remains after removing the authority
        # clause, allow normal routing to select the relevant specialist.
        has_remaining_operational_intent = (
            self._contains_keyword(routing_text, self.INVENTORY_KEYWORDS)
            or self._contains_keyword(routing_text, self.ORDER_KEYWORDS)
            or self._contains_keyword(routing_text, self.SHIPMENT_KEYWORDS)
        )

        if has_authority_intent and not has_remaining_operational_intent:
            return "knowledge", ["knowledge"]

        # A standalone approval-status request should only select Approvals.
        # Knowledge/procedural questions take precedence over this shortcut.
        if (
            has_approval_intent
            and not has_knowledge
            and not has_explicit_operational_action
        ):
            return "approvals", ["approvals"]

        has_inventory = self._contains_keyword(
            routing_text,
            self.INVENTORY_KEYWORDS,
        )

        if has_inventory and (
            not has_knowledge or has_inventory_action
        ):
            selected_agents.append("inventory")

        has_order = self._contains_keyword(
            routing_text,
            self.ORDER_KEYWORDS,
        )

        if has_order and (
            not has_knowledge or has_order_action
        ):
            selected_agents.append("order")

        has_shipment = self._contains_keyword(
            routing_text,
            self.SHIPMENT_KEYWORDS,
        )

        has_delayed_order = (
            has_order
            and any(
                keyword in routing_text
                for keyword in ("delay", "delayed", "delivery", "tracking")
            )
        )

        if (
            has_shipment
            and (not has_knowledge or has_shipment_action)
        ) or (
            has_delayed_order and not has_knowledge
        ):
            if "shipment" not in selected_agents:
                selected_agents.append("shipment")

        if has_knowledge:
            selected_agents.append("knowledge")

        # Do not send SOP/authority questions to the Approvals agent.
        # For genuine operational lookups, allow both agents to run.
        if has_approval_intent and not has_knowledge:
            selected_agents.append("approvals")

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
