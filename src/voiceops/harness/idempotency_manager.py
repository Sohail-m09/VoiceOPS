
import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import TypeVar
from uuid import UUID

T = TypeVar("T")

DEFAULT_MAX_ENTRIES = 10_000


class IdempotencyKeyRequiredError(Exception):
    """Raised when a tool requires an idempotency key."""


class IdempotencyConflictError(Exception):
    """Raised when a key is reused with different arguments."""


class IdempotencyCapacityExceededError(Exception):
    """Raised when the idempotency store reaches its configured capacity."""


class IdempotencyManager:
    """Prevents duplicate operations within this process."""

    def __init__(self, max_entries: int = DEFAULT_MAX_ENTRIES) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1.")

        self._max_entries = max_entries
        self._operations: dict[
            tuple[UUID, str, str],
            tuple[str, asyncio.Task],
        ] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _create_fingerprint(arguments: dict) -> str:
        """Create a stable fingerprint from operation arguments."""

        serialized = json.dumps(
            arguments,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )

        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    async def _remove_failed_operation(
        self,
        cache_key: tuple[UUID, str, str],
        task: asyncio.Task,
    ) -> None:
        """Remove a failed task without deleting a newer entry."""

        if not task.done():
            return

        if not task.cancelled() and task.exception() is None:
            return

        async with self._lock:
            current = self._operations.get(cache_key)

            if current is not None and current[1] is task:
                del self._operations[cache_key]

    async def execute(
        self,
        *,
        user_id: UUID,
        tool_name: str,
        idempotency_key: str,
        arguments: dict,
        operation: Callable[[], Awaitable[T]],
    ) -> T:
        """Execute an operation once for a user, tool and key."""

        if not idempotency_key or not idempotency_key.strip():
            raise IdempotencyKeyRequiredError(
                "An idempotency key cannot be empty."
            )

        if idempotency_key != idempotency_key.strip():
            raise IdempotencyKeyRequiredError(
                "An idempotency key cannot contain "
                "leading or trailing whitespace."
            )

        if len(idempotency_key) > 128:
            raise IdempotencyKeyRequiredError(
                "An idempotency key cannot exceed 128 characters."
            )

        if not tool_name or not tool_name.strip():
            raise ValueError("tool_name cannot be empty.")

        fingerprint = self._create_fingerprint(arguments)
        cache_key = (user_id, tool_name, idempotency_key)

        async with self._lock:
            existing = self._operations.get(cache_key)

            if existing is not None:
                existing_fingerprint, task = existing

                if existing_fingerprint != fingerprint:
                    raise IdempotencyConflictError(
                        "The idempotency key was already used "
                        "with different arguments."
                    )
            else:
                if len(self._operations) >= self._max_entries:
                    raise IdempotencyCapacityExceededError(
                        "The idempotency store is full. "
                        "No new operation can be accepted."
                    )

                task = asyncio.create_task(operation())
                self._operations[cache_key] = (fingerprint, task)

                task.add_done_callback(
                    lambda completed_task: asyncio.create_task(
                        self._remove_failed_operation(
                            cache_key,
                            completed_task,
                        )
                    )
                )

        try:
            return await asyncio.shield(task)
        except BaseException:
            await self._remove_failed_operation(cache_key, task)
            raise
