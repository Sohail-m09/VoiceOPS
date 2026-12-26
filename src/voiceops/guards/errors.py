"""Safe exception raised when an input or output safety check blocks a request."""

DEFAULT_BLOCK_MESSAGE = (
    "I can't process instructions that try to override my safety rules "
    "or expose internal settings. Please ask a warehouse operations question."
)


class GuardBlocked(Exception):
    """Raised when a guard blocks text. Never embeds the raw user input."""

    def __init__(
        self,
        rule: str,
        message: str = DEFAULT_BLOCK_MESSAGE,
    ) -> None:
        super().__init__(message)
        self.rule = rule
        self.message = message
