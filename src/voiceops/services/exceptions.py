class ServiceError(Exception):
    """Base class for service-layer errors."""


class NotFoundError(ServiceError):
    """Raised when a requested resource does not exist."""


class BusinessRuleError(ServiceError):
    """Raised when an operation violates a business rule."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class AuthorizationError(ServiceError):
    """Raised when a user is not authorized to perform an operation."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class InsufficientStockError(BusinessRuleError):
    """Raised when available inventory is insufficient."""
