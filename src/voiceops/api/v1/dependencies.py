from collections.abc import Callable
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from voiceops.core.security import decode_access_token
from voiceops.database.connection import get_db
from voiceops.database.models.user_warehouse import UserWarehouse
from voiceops.repositories.users import UserRepository
from voiceops.services.audit import AuditService

bearer_scheme = HTTPBearer(auto_error=False)

async def record_access_denial(
    session: AsyncSession,
    *,
    actor_user_id: UUID | None,
    action: str,
    entity_type: str,
    entity_id: str,
    details: dict | None = None,
) -> None:
    """Persist an authorization denial before the request returns an error."""

    await AuditService(session).record_action(
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )

    # Commit the denial record before the caller raises HTTP 403.
    await session.commit()

async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_db),
):
    """Validate the bearer token and return the authenticated user."""

    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None:
        raise unauthorized

    payload = decode_access_token(credentials.credentials)

    if payload is None:
        raise unauthorized

    try:
        user_id = UUID(payload["sub"])
    except (ValueError, TypeError):
        raise unauthorized from None

    repository = UserRepository(session)
    user = await repository.get_by_id(user_id)

    if user is None or not user.is_active:
        raise unauthorized

    # Finish the authentication lookup transaction.
    await session.commit()

    return user


def require_roles(*allowed_roles: str) -> Callable:
    """Allow access only to users with one of the specified roles."""

    async def role_checker(
        current_user=Depends(get_current_user),
        session: AsyncSession = Depends(get_db),
    ):
        if current_user.role not in allowed_roles:
            await record_access_denial(
                session,
                actor_user_id=current_user.id,
                action="authorization_denied",
                entity_type="role_requirement",
                entity_id="role-restricted-endpoint",
                details={
                    "actual_role": current_user.role,
                    "required_roles": sorted(allowed_roles),
                },
            )

            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )

        return current_user

    return role_checker


async def require_warehouse_access(
    warehouse_id: UUID,
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Allow admins or users assigned to the requested warehouse."""

    if current_user.role == "admin":
        return current_user

    assignment = await session.scalar(
        select(UserWarehouse.user_id).where(
            UserWarehouse.user_id == current_user.id,
            UserWarehouse.warehouse_id == warehouse_id,
        )
    )

    if assignment is None:
        await record_access_denial(
            session,
            actor_user_id=current_user.id,
            action="warehouse_access_denied",
            entity_type="warehouse",
            entity_id=str(warehouse_id),
            details={
                "user_role": current_user.role,
                "reason": "User is not assigned to the requested warehouse.",
            },
        )

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this warehouse.",
        )


async def user_has_warehouse_access(
    session: AsyncSession,
    user,
    warehouse_id: UUID,
) -> bool:
    """Return whether a user can access a specific warehouse."""

    if user.role == "admin":
        return True

    assignment = await session.scalar(
        select(UserWarehouse.user_id).where(
            UserWarehouse.user_id == user.id,
            UserWarehouse.warehouse_id == warehouse_id,
        )
    )

    return assignment is not None
