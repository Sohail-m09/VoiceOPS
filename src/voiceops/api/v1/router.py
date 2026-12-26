import asyncio
import base64
import json
import logging
import re
import secrets
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastmcp import Client
from google import genai
from google.genai.errors import ServerError
from livekit import api
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from voiceops.agents.context_resolver import resolve_conversation_request
from voiceops.agents.graph import build_agent_graph
from voiceops.agents.inventory import InventoryAgent
from voiceops.agents.state import create_initial_state
from voiceops.api.v1.dependencies import (
    get_current_user,
    record_access_denial,
    require_roles,
    require_warehouse_access,
    user_has_warehouse_access,
)
from voiceops.api.v1.rate_limit import (
    chat_rate_limit,
    login_rate_limit,
    transcribe_rate_limit,
    voice_internal_rate_limit,
    voice_token_rate_limit,
)
from voiceops.config import get_settings
from voiceops.core.security import create_access_token
from voiceops.database.connection import get_db
from voiceops.database.models.orders import Order
from voiceops.database.models.user_warehouse import UserWarehouse
from voiceops.database.models.warehouse import Warehouse
from voiceops.guards.errors import GuardBlocked
from voiceops.guards.input_guard import guard_user_input
from voiceops.harness.context_manager import ContextManager
from voiceops.mcp.server import create_mcp_server
from voiceops.observability.tracing import (
    get_trace_channel,
    reset_trace_channel,
    set_trace_channel,
)
from voiceops.repositories.audit_logs import AuditRepository
from voiceops.repositories.products import ProductRepository
from voiceops.repositories.shipments import ShipmentRepository
from voiceops.repositories.users import UserRepository
from voiceops.repositories.warehouses import WarehouseRepository
from voiceops.schemas import (
    AuditLogResponse,
    InventoryResponse,
    OrderResponse,
    ProductResponse,
    ShipmentResponse,
    TransferOrderCreate,
    UserResponse,
    WarehouseResponse,
)
from voiceops.schemas.auth import LoginRequest, TokenResponse
from voiceops.schemas.chat import ChatRequest, ChatResponse
from voiceops.schemas.voice import LiveKitTokenResponse, VoiceChatRequest
from voiceops.services.audit import AuditService
from voiceops.services.auth import AuthService
from voiceops.services.conversations import (
    create_conversation,
    get_conversation_history,
    save_conversation_message,
)
from voiceops.services.exceptions import BusinessRuleError, NotFoundError
from voiceops.services.inventory import InventoryService
from voiceops.services.orders import OrderService

logger = logging.getLogger(__name__)
MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB
router = APIRouter(
    dependencies=[Depends(get_current_user)],
)

auth_router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
)

voice_internal_router = APIRouter(
    prefix="/voice/internal",
    tags=["Voice internal"],
)



async def transcribe_audio(
    *,
    audio_bytes: bytes,
    mime_type: str,
) -> str:
    """Transcribe uploaded audio using Gemini 3.5 Transcribe."""

    settings = get_settings()

    if settings.gemini_api_key is None:
        raise RuntimeError("Gemini API key is not configured.")

    def generate_transcript() -> str:
        client = genai.Client(
            api_key=settings.gemini_api_key.get_secret_value(),
            http_options={"api_version": "v1beta"},
        )

        temporary_path = None
        uploaded_file = None

        try:
            with tempfile.NamedTemporaryFile(
                suffix=".wav",
                delete=False,
            ) as temporary_file:
                temporary_file.write(audio_bytes)
                temporary_path = temporary_file.name

            uploaded_file = client.files.upload(
                file=temporary_path,
            )

            interaction = client.interactions.create(
                model=settings.gemini_audio_model,
                input=[
                    {
                        "type": "audio",
                        "uri": uploaded_file.uri,
                        "mime_type": uploaded_file.mime_type or mime_type,
                    }
                ],
                generation_config={
                    "transcription_config": {
                        "mode": "verbatim",
                    }
                },
            )

            transcript = interaction.output_text or ""

            logger.info(
                "Gemini transcription response: status=%s, "
                "transcript_present=%s, transcript_length=%d, usage=%s",
                getattr(interaction, "status", None),
                bool(transcript.strip()),
                len(transcript),
                getattr(interaction, "usage", None),
            )

            return transcript

        finally:
            if uploaded_file is not None:
                try:
                    client.files.delete(name=uploaded_file.name)
                except Exception:
                    logging.warning(
                        "Could not delete temporary Gemini audio file.",
                    )

            if temporary_path is not None:
                Path(temporary_path).unlink(missing_ok=True)

    transcript = await asyncio.to_thread(generate_transcript)

    if not isinstance(transcript, str) or not transcript.strip():
        raise RuntimeError("Gemini returned an empty transcription.")

    return transcript.strip()



# ---------------------------------------------------------------------------
# Response serialization helpers
# ---------------------------------------------------------------------------


def serialize_user(user: Any) -> dict[str, Any]:
    """Return public user fields without exposing the password hash."""
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role,
        "is_active": user.is_active,
        "created_at": user.created_at,
        "updated_at": user.updated_at,
    }


def serialize_warehouse(warehouse: Any) -> dict[str, Any]:
    return {
        "id": warehouse.id,
        "name": warehouse.name,
        "code": warehouse.code,
        "address": warehouse.address,
        "city": warehouse.city,
        "state": warehouse.state,
        "is_active": warehouse.is_active,
        "created_at": warehouse.created_at,
        "updated_at": warehouse.updated_at,
    }


def serialize_product(product: Any) -> dict[str, Any]:
    return {
        "id": product.id,
        "sku": product.sku,
        "name": product.name,
        "description": product.description,
        "unit_of_measure": product.unit_of_measure,
        "is_active": product.is_active,
        "created_at": product.created_at,
        "updated_at": product.updated_at,
    }


def serialize_inventory(item: Any) -> dict[str, Any]:
    return {
        "warehouse_id": item.warehouse_id,
        "product_id": item.product_id,
        "quantity_on_hand": item.quantity_on_hand,
        "quantity_reserved": item.quantity_reserved,
        "available_quantity": item.quantity_on_hand - item.quantity_reserved,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


def serialize_shipment(shipment: Any) -> dict[str, Any]:
    return {
        "id": shipment.id,
        "shipment_number": shipment.shipment_number,
        "order_id": shipment.order_id,
        "status": shipment.status,
        "delivered_at": shipment.delivered_at,
        "received_at": shipment.received_at,
        "created_at": shipment.created_at,
        "updated_at": shipment.updated_at,
    }


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


@auth_router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(login_rate_limit)],
)
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_db),
):
    """Authenticate a user, record the login, and return a JWT."""

    service = AuthService(session)

    user = await service.authenticate_user(
        email=str(payload.email),
        password=payload.password,
    )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Record successful login.
    audit_service = AuditService(session)
    await audit_service.record_action(
        actor_user_id=user.id,
        action="login_succeeded",
        entity_type="user",
        entity_id=str(user.id),
        details={"email": user.email},
    )

    # Commit the audit record.
    await session.commit()

    settings = get_settings()

    access_token = create_access_token(
        subject=str(user.id),
    )

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": settings.jwt_access_token_expire_minutes * 60,
        "user": user,
    }


# ---------------------------------------------------------------------------
# Users - Admin only
# ---------------------------------------------------------------------------


@router.get(
    "/users",
    response_model=list[UserResponse],
    dependencies=[Depends(require_roles("admin"))],
)
async def list_users(
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    repository = UserRepository(session)
    users = await repository.get_all(limit=limit, offset=offset)
    return [serialize_user(user) for user in users]


@router.get(
    "/users/{user_id}",
    response_model=UserResponse,
    dependencies=[Depends(require_roles("admin"))],
)
async def get_user(
    user_id: UUID,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    repository = UserRepository(session)
    user = await repository.get_by_id(user_id)

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    return serialize_user(user)


# ---------------------------------------------------------------------------
# Warehouses
# ---------------------------------------------------------------------------


@router.get(
    "/warehouses",
    response_model=list[WarehouseResponse],
    dependencies=[Depends(require_roles("admin"))],
)
async def list_warehouses(
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    repository = WarehouseRepository(session)
    warehouses = await repository.get_all(limit=limit, offset=offset)
    return [serialize_warehouse(warehouse) for warehouse in warehouses]


@router.get(
    "/warehouses/{warehouse_id}",
    response_model=WarehouseResponse,
    dependencies=[Depends(require_warehouse_access)],
)
async def get_warehouse(
    warehouse_id: UUID,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    repository = WarehouseRepository(session)
    warehouse = await repository.get_by_id(warehouse_id)

    if warehouse is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Warehouse not found.",
        )

    return serialize_warehouse(warehouse)


# ---------------------------------------------------------------------------
# Products - All authenticated roles can read
# ---------------------------------------------------------------------------


@router.get("/products", response_model=list[ProductResponse])
async def list_products(
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    repository = ProductRepository(session)
    products = await repository.get_all(limit=limit, offset=offset)
    return [serialize_product(product) for product in products]


@router.get("/products/{product_id}", response_model=ProductResponse)
async def get_product(
    product_id: UUID,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    repository = ProductRepository(session)
    product = await repository.get_by_id(product_id)

    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )

    return serialize_product(product)


# ---------------------------------------------------------------------------
# Inventory - Warehouse assignment required
# ---------------------------------------------------------------------------


@router.get(
    "/inventory/{warehouse_id}",
    response_model=list[InventoryResponse],
    dependencies=[Depends(require_warehouse_access)],
)
async def list_warehouse_inventory(
    warehouse_id: UUID,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    warehouse_repository = WarehouseRepository(session)
    warehouse = await warehouse_repository.get_by_id(warehouse_id)

    if warehouse is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Warehouse not found.",
        )

    service = InventoryService(session)
    inventory = await service.list_warehouse_inventory(
        warehouse_id=warehouse_id,
        limit=limit,
        offset=offset,
    )

    return [serialize_inventory(item) for item in inventory]


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------


@router.get("/orders/{order_number}", response_model=OrderResponse)
async def get_order(
    order_number: str,
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    order = await session.scalar(
        select(Order).where(Order.order_number == order_number)
    )

    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )

    source_access = await user_has_warehouse_access(
        session,
        current_user,
        order.source_warehouse_id,
    )
    destination_access = await user_has_warehouse_access(
        session,
        current_user,
        order.destination_warehouse_id,
    )

    # Match the agent-tool policy: users must be assigned to both
    # the source and destination warehouses. Admins bypass both checks.
    if not source_access or not destination_access:
        await record_access_denial(
            session,
            actor_user_id=current_user.id,
            action="order_read_denied",
            entity_type="order",
            entity_id=str(order.id),
            details={
                "order_number": order_number,
                "source_warehouse_id": str(order.source_warehouse_id),
                "destination_warehouse_id": str(order.destination_warehouse_id),
            },
        )

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this order.",
        )
    service = OrderService(session)
    return await service.get_order_details(order_number)


@router.post(
    "/orders/transfer",
    status_code=status.HTTP_201_CREATED,
    response_model=OrderResponse,
    dependencies=[Depends(require_roles("admin", "warehouse_manager", "operator"))],
)
async def create_transfer_order(
    payload: TransferOrderCreate,
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    source_access = await user_has_warehouse_access(
        session,
        current_user,
        payload.source_warehouse_id,
    )

    if not source_access:
        await record_access_denial(
            session,
            actor_user_id=current_user.id,
            action="transfer_order_create_denied",
            entity_type="warehouse",
            entity_id=str(payload.source_warehouse_id),
            details={
                "destination_warehouse_id": str(payload.destination_warehouse_id),
                "reason": "User is not assigned to the source warehouse.",
            },
        )

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not assigned to the source warehouse.",
        )

    # End the authorization lookup transaction before OrderService
    # starts its own transaction.
    await session.commit()

    service = OrderService(session)

    try:
        order = await service.create_transfer_order(
            source_warehouse_id=payload.source_warehouse_id,
            destination_warehouse_id=payload.destination_warehouse_id,
            items=[item.model_dump() for item in payload.items],
            actor_user_id=current_user.id,
        )

        return await service.get_order_details(order.order_number)

    except NotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    except BusinessRuleError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


# ---------------------------------------------------------------------------
# Audit Logs - Admin only
# ---------------------------------------------------------------------------


@router.get(
    "/audit-logs",
    response_model=list[AuditLogResponse],
    dependencies=[Depends(require_roles("admin"))],
)
async def list_audit_logs(
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
):
    """Return recent audit records. Accessible only to admins."""
    repository = AuditRepository(session)

    return await repository.get_recent(
        limit=limit,
        offset=offset,
    )


# ---------------------------------------------------------------------------
# Shipments
# ---------------------------------------------------------------------------


@router.get(
    "/shipments/{shipment_number}",
    response_model=ShipmentResponse,
)
async def get_shipment(
    shipment_number: str,
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    repository = ShipmentRepository(session)
    shipment = await repository.get_by_shipment_number(shipment_number)

    if shipment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shipment not found.",
        )

    order = await session.scalar(
        select(Order).where(Order.id == shipment.order_id)
    )

    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shipment order not found.",
        )

    source_access = await user_has_warehouse_access(
        session,
        current_user,
        order.source_warehouse_id,
    )
    destination_access = await user_has_warehouse_access(
        session,
        current_user,
        order.destination_warehouse_id,
    )

    # Match the agent-tool policy: users must be assigned to both
    # the source and destination warehouses. Admins bypass both checks.
    if not source_access or not destination_access:
        await record_access_denial(
            session,
            actor_user_id=current_user.id,
            action="shipment_read_denied",
            entity_type="shipment",
            entity_id=str(shipment.id),
            details={
                "shipment_number": shipment_number,
                "order_id": str(order.id),
                "source_warehouse_id": str(order.source_warehouse_id),
                "destination_warehouse_id": str(order.destination_warehouse_id),
            },
        )

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this shipment.",
        )

    return serialize_shipment(shipment)

PENDING_WAREHOUSE_MARKER = "[[VOICEOPS_PENDING_WAREHOUSE:"


def encode_pending_warehouse_request(original_request: str) -> str:
    """Encode the original request for a pending warehouse selection."""

    payload = json.dumps(
        {"original_request": original_request},
        separators=(",", ":"),
    ).encode("utf-8")

    return base64.urlsafe_b64encode(payload).decode("ascii")


def decode_pending_warehouse_request(
    assistant_message: str,
) -> dict[str, str] | None:
    """Read pending warehouse metadata from a stored assistant message."""

    if PENDING_WAREHOUSE_MARKER not in assistant_message:
        return None

    try:
        encoded = assistant_message.rsplit(
            PENDING_WAREHOUSE_MARKER,
            1,
        )[1].split("]]", 1)[0]

        payload = json.loads(
            base64.urlsafe_b64decode(encoded).decode("utf-8")
        )

        original_request = payload.get("original_request")

        if not isinstance(original_request, str) or not original_request.strip():
            return None

        return {"original_request": original_request}

    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def attach_pending_warehouse_metadata(
    answer: str,
    original_request: str,
) -> str:
    """Append internal metadata to a stored clarification message."""

    encoded = encode_pending_warehouse_request(original_request)

    return (
        f"{answer}\n\n"
        f"{PENDING_WAREHOUSE_MARKER}{encoded}]]"
    )


def remove_pending_warehouse_metadata(content: str) -> str:
    """Return only the user-visible part of a stored assistant message."""

    if PENDING_WAREHOUSE_MARKER not in content:
        return content

    return content.split(PENDING_WAREHOUSE_MARKER, 1)[0].strip()


async def get_available_warehouses(
    session: AsyncSession,
    current_user: Any,
) -> list[Warehouse]:
    """Retrieve active warehouses available to the authenticated user."""

    statement = select(Warehouse).where(
        Warehouse.is_active.is_(True)
    )

    if current_user.role != "admin":
        statement = (
            statement
            .join(
                UserWarehouse,
                UserWarehouse.warehouse_id == Warehouse.id,
            )
            .where(UserWarehouse.user_id == current_user.id)
        )

    statement = statement.order_by(Warehouse.code)

    result = await session.scalars(statement)

    return list(result.all())



def extract_selected_warehouse_code(
    message: str,
    warehouses: list[Warehouse],
) -> str | None:
    """Identify exactly one available warehouse from a code or warehouse name."""

    matches = []

    def phrase_pattern(value: str) -> str:
        """Build a flexible pattern for a name or city."""
        parts = re.findall(r"[A-Za-z0-9]+", value)
        return r"(?<![A-Za-z0-9])" + r"[\s_-]+".join(
            re.escape(part)
            for part in parts
        ) + r"(?![A-Za-z0-9])"

    for warehouse in warehouses:
        matched = False

        # Match the canonical code, allowing missing separators in speech.
        normalized_code = re.sub(
            r"[^A-Z0-9]",
            "",
            warehouse.code.upper(),
        )

        code_pattern = (
            r"(?<![A-Z0-9])"
            + r"[\s_-]*".join(
                re.escape(character)
                for character in normalized_code
            )
            + r"(?![A-Z0-9])"
        )

        if re.search(code_pattern, message, re.IGNORECASE):
            matched = True

        # Match the complete warehouse name.
        if not matched and re.search(
            phrase_pattern(warehouse.name),
            message,
            re.IGNORECASE,
        ):
            matched = True

        # A city is accepted only when the user also says "warehouse".
        # This avoids treating "Pune please" as a valid selection.
        city = getattr(warehouse, "city", None)

        if (
            not matched
            and city
            and re.search(phrase_pattern(city), message, re.IGNORECASE)
            and re.search(r"\bwarehouse\b", message, re.IGNORECASE)
        ):
            matched = True

        if matched:
            matches.append(warehouse.code)

    if len(matches) != 1:
        return None

    return matches[0]



def build_warehouse_clarification(
    warehouses: list[Warehouse],
) -> str:
    """Create a clear warehouse selection prompt."""

    options = "\n".join(
        f"- {warehouse.code} — {warehouse.name}"
        for warehouse in warehouses
    )

    return (
        "I found more than one available warehouse for this lookup.\n\n"
        "Please reply with exactly one warehouse code:\n\n"
        f"{options}"
    )

# ---------------------------------------------------------------------------
# Text Chat - Authenticated users
# ---------------------------------------------------------------------------


@router.post(
    "/chat",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(chat_rate_limit)],
)
async def chat(
    payload: ChatRequest,
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> ChatResponse:
    """Process an authenticated message within a stored conversation."""

    try:
        # ---------------------------------------------------------
        # 0. Screen user input before persisting or calling any LLM
        # ---------------------------------------------------------
        try:
            safe_message = guard_user_input(payload.message, kind="chat")
        except GuardBlocked as exc:
            return ChatResponse(
                request_id=uuid4(),
                conversation_id=payload.conversation_id or uuid4(),
                status="failed",
                answer=exc.message,
                clarification_required=False,
                agent_results=[],
                evidence=[],
                errors=[f"Blocked by guardrail: {exc.rule}"],
            )

        if safe_message != payload.message:
            payload = payload.model_copy(update={"message": safe_message})

        # ---------------------------------------------------------
        # 1. Create or retrieve the user's conversation
        # ---------------------------------------------------------

        if payload.conversation_id is None:
            conversation = await create_conversation(
                session=session,
                user_id=current_user.id,
                title=payload.message[:200],
            )

            conversation_id = conversation.id
            conversation_history = []

        else:
            conversation_id = payload.conversation_id

            previous_messages = await get_conversation_history(
                session=session,
                conversation_id=conversation_id,
                user_id=current_user.id,
                limit=20,
            )

            conversation_history = [
                {
                    "role": message.role,
                    "content": message.content,
                }
                for message in previous_messages
            ]

        # ---------------------------------------------------------
        # 2. Detect a pending warehouse clarification
        # ---------------------------------------------------------

        pending_warehouse = None

        if conversation_history:
            last_message = conversation_history[-1]

            if last_message["role"] == "assistant":
                pending_warehouse = decode_pending_warehouse_request(
                    last_message["content"]
                )

        # Remove internal metadata before passing history to Gemini.
        clean_history = [
            {
                "role": message["role"],
                "content": remove_pending_warehouse_metadata(
                    message["content"]
                ),
            }
            for message in conversation_history
        ]

        # ---------------------------------------------------------
        # 3. Load trusted warehouse access from PostgreSQL
        # ---------------------------------------------------------

        warehouse_ids = ()

        if current_user.role != "admin":
            result = await session.scalars(
                select(UserWarehouse.warehouse_id).where(
                    UserWarehouse.user_id == current_user.id
                )
            )

            warehouse_ids = tuple(result.all())

        # ---------------------------------------------------------
        # 4. Create the execution context
        # ---------------------------------------------------------

        context = ContextManager.create_context(
            user_id=current_user.id,
            user_role=current_user.role,
            warehouse_ids=warehouse_ids,
            request_text=payload.message,
            conversation_id=conversation_id,
            metadata={"source": "streamlit_chat"},
        )

        # ---------------------------------------------------------
        # 5. Persist the user's message
        # ---------------------------------------------------------

        await save_conversation_message(
            session=session,
            conversation_id=conversation_id,
            user_id=current_user.id,
            request_id=context.request_id,
            role="user",
            content=payload.message,
        )

        await session.commit()

        # ---------------------------------------------------------
        # 6. Resolve a pending warehouse selection, if one exists
        # ---------------------------------------------------------

        resolved_request = None

        if pending_warehouse is not None:
            original_request = pending_warehouse["original_request"]

            available_warehouses = await get_available_warehouses(
                session,
                current_user,
            )

            if not available_warehouses:
                answer = (
                    "There are currently no active warehouses available "
                    "to your account. Please contact an administrator."
                )

                await save_conversation_message(
                    session=session,
                    conversation_id=conversation_id,
                    user_id=current_user.id,
                    request_id=context.request_id,
                    role="assistant",
                    content=answer,
                )

                await session.commit()

                return ChatResponse(
                    request_id=context.request_id,
                    conversation_id=conversation_id,
                    status="failed",
                    answer=answer,
                    clarification_required=False,
                    agent_results=[],
                    evidence=[],
                    errors=["No active warehouse is available."],
                )

            selected_code = extract_selected_warehouse_code(
                payload.message,
                available_warehouses,
            )

            if selected_code is None:
                answer = (
                    "I couldn't identify one valid warehouse code from "
                    "your reply.\n\n"
                    "Please reply with exactly one of these codes:\n\n"
                    + "\n".join(
                        f"- {warehouse.code}"
                        for warehouse in available_warehouses
                    )
                )

                stored_answer = attach_pending_warehouse_metadata(
                    answer,
                    original_request,
                )

                await save_conversation_message(
                    session=session,
                    conversation_id=conversation_id,
                    user_id=current_user.id,
                    request_id=context.request_id,
                    role="assistant",
                    content=stored_answer,
                )

                await session.commit()

                return ChatResponse(
                    request_id=context.request_id,
                    conversation_id=conversation_id,
                    status="not_required",
                    answer=answer,
                    clarification_required=True,
                    agent_results=[],
                    evidence=[],
                    errors=[],
                )

            resolved_request = (
                f"{original_request} at warehouse code {selected_code}"
            )

        else:
            # -----------------------------------------------------
            # 7. Resolve the message using conversation history
            # -----------------------------------------------------

            resolution = await resolve_conversation_request(
                current_message=payload.message,
                conversation_history=clean_history,
            )

            if resolution["needs_clarification"]:
                answer = resolution["clarification_question"]

                await save_conversation_message(
                    session=session,
                    conversation_id=conversation_id,
                    user_id=current_user.id,
                    request_id=context.request_id,
                    role="assistant",
                    content=answer,
                )

                await session.commit()

                return ChatResponse(
                    request_id=context.request_id,
                    conversation_id=conversation_id,
                    status="not_required",
                    answer=answer,
                    clarification_required=True,
                    agent_results=[],
                    evidence=[],
                    errors=[],
                )

            resolved_request = resolution["resolved_request"]

            # -----------------------------------------------------
            # 8. Handle an inventory request without a warehouse
            # -----------------------------------------------------

            sku, warehouse_code = InventoryAgent.extract_identifiers(
                resolved_request
            )

            if sku and not warehouse_code:
                available_warehouses = await get_available_warehouses(
                    session,
                    current_user,
                )

                if not available_warehouses:
                    answer = (
                        "There are currently no active warehouses available "
                        "to your account. Please contact an administrator."
                    )

                    await save_conversation_message(
                        session=session,
                        conversation_id=conversation_id,
                        user_id=current_user.id,
                        request_id=context.request_id,
                        role="assistant",
                        content=answer,
                    )

                    await session.commit()

                    return ChatResponse(
                        request_id=context.request_id,
                        conversation_id=conversation_id,
                        status="failed",
                        answer=answer,
                        clarification_required=False,
                        agent_results=[],
                        evidence=[],
                        errors=["No active warehouse is available."],
                    )

                # A non-admin with exactly one active assignment
                # can safely use that warehouse automatically.
                if (
                    current_user.role != "admin"
                    and len(available_warehouses) == 1
                ):
                    selected_code = available_warehouses[0].code

                    resolved_request = (
                        f"{resolved_request} "
                        f"at warehouse code {selected_code}"
                    )

                else:
                    answer = build_warehouse_clarification(
                        available_warehouses
                    )

                    stored_answer = attach_pending_warehouse_metadata(
                        answer,
                        resolved_request,
                    )

                    await save_conversation_message(
                        session=session,
                        conversation_id=conversation_id,
                        user_id=current_user.id,
                        request_id=context.request_id,
                        role="assistant",
                        content=stored_answer,
                    )

                    await session.commit()

                    return ChatResponse(
                        request_id=context.request_id,
                        conversation_id=conversation_id,
                        status="not_required",
                        answer=answer,
                        clarification_required=True,
                        agent_results=[],
                        evidence=[],
                        errors=[],
                    )

        # ---------------------------------------------------------
        # 9. Create the initial LangGraph state
        # ---------------------------------------------------------

        initial_state = create_initial_state(
            context,
            conversation_history=clean_history,
            resolved_request=resolved_request,
        )

        # ---------------------------------------------------------
        # 10. Run the existing MCP + LangGraph workflow
        # ---------------------------------------------------------

        mcp_server = create_mcp_server(context)

        async with Client(mcp_server) as mcp_client:
            graph = build_agent_graph(
                mcp_client=mcp_client,
                execution_context=context,
            )

            graph_result = await graph.ainvoke(
                initial_state,
                config={
                    "configurable": {
                        "thread_id": str(conversation_id),
                    },
                    "run_name": "VoiceOps Agent Workflow",
                    "tags": [
                        "voiceops",
                        "agent-workflow",
                        get_trace_channel(),
                    ],
                    "metadata": {
                        "request_id": str(context.request_id),
                        "conversation_id": str(conversation_id),
                        "user_role": str(current_user.role),
                        "channel": get_trace_channel(),
                        "source": (
                            "voice_internal"
                            if get_trace_channel() == "voice"
                            else "streamlit_chat"
                        ),
                    },
                },
            )

        final_result = graph_result.get("final_result")

        if not isinstance(final_result, dict):
            raise RuntimeError(
                "The agent graph did not return a valid final result."
            )

        answer = final_result.get("answer")

        if not isinstance(answer, str) or not answer.strip():
            raise RuntimeError(
                "The agent graph returned an invalid answer."
            )

        # ---------------------------------------------------------
        # 11. Save the assistant's response
        # ---------------------------------------------------------

        await save_conversation_message(
            session=session,
            conversation_id=conversation_id,
            user_id=current_user.id,
            request_id=context.request_id,
            role="assistant",
            content=answer,
        )

        await session.commit()

        # ---------------------------------------------------------
        # 12. Return the response
        # ---------------------------------------------------------

        return ChatResponse(
            request_id=context.request_id,
            conversation_id=conversation_id,
            clarification_required=False,
            **final_result,
        )

    except NotFoundError as exc:
        await session.rollback()

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    except HTTPException:
        await session.rollback()
        raise

    except Exception as exc:
        await session.rollback()

        logger.exception(
            "Chat request failed. user_id=%s",
            current_user.id,
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The chat request could not be completed.",
        ) from exc

# ---------------------------------------------------------------------------
# LiveKit Voice Connection - Authenticated users
# ---------------------------------------------------------------------------


@router.post(
    "/voice/token",
    response_model=LiveKitTokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(voice_token_rate_limit)],
)
async def create_voice_token(
    current_user=Depends(get_current_user),
) -> LiveKitTokenResponse:
    """Generate a short-lived LiveKit token for the authenticated user."""

    settings = get_settings()

    if (
        not settings.livekit_url
        or not settings.livekit_api_key
        or not settings.livekit_api_secret
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LiveKit is not configured.",
        )

    # Room names are generated by the server, never supplied by the client.
    room_name = f"voiceops-{uuid4().hex}"

    # The participant identity comes from the authenticated database user.
    participant_identity = f"user-{current_user.id}"

    try:
        token = (
            api.AccessToken(
                settings.livekit_api_key.get_secret_value(),
                settings.livekit_api_secret.get_secret_value(),
            )
            .with_identity(participant_identity)
            .with_name(f"VoiceOps User {str(current_user.id)[:8]}")
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=room_name,
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_data=False,
                )
            )
            .with_ttl(timedelta(minutes=10))
            .to_jwt()
        )

    except Exception as exc:
        logger.exception("Failed to generate a LiveKit participant token.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not create a voice connection.",
        ) from exc

    return LiveKitTokenResponse(
        server_url=settings.livekit_url,
        room_name=room_name,
        participant_identity=participant_identity,
        participant_token=token,
        ttl_seconds=600,
    )


@voice_internal_router.post(
    "/chat",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(voice_internal_rate_limit)],
)
async def voice_internal_chat(
    payload: VoiceChatRequest,
    x_voice_worker_secret: str | None = Header(
        default=None,
        alias="X-Voice-Worker-Secret",
    ),
    session: AsyncSession = Depends(get_db),
) -> ChatResponse:
    """Verify the LiveKit participant and process a voice message securely."""

    settings = get_settings()

    # 1. Require a configured worker secret.
    if settings.voice_worker_secret is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Voice worker authentication is not configured.",
        )

    expected_secret = settings.voice_worker_secret.get_secret_value()

    # 2. Authenticate the LiveKit worker.
    if (
        not x_voice_worker_secret
        or not secrets.compare_digest(
            x_voice_worker_secret,
            expected_secret,
        )
    ):
        await record_access_denial(
            session,
            actor_user_id=None,
            action="voice_worker_authentication_denied",
            entity_type="voice_worker",
            entity_id="internal-chat",
            details={
                "reason": "Invalid or missing worker credentials.",
            },
        )

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid voice worker credentials.",
        )

    # 3. Accept only room names generated by the VoiceOps token endpoint.
    if not re.fullmatch(r"voiceops-[0-9a-f]{32}", payload.room_name):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid VoiceOps room name.",
        )

    # 4. Derive the user ID from the server-issued participant identity.
    if not payload.participant_identity.startswith("user-"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid participant identity.",
        )

    user_id_text = payload.participant_identity.removeprefix("user-")

    try:
        user_id = UUID(user_id_text)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid participant identity.",
        ) from exc

    if payload.participant_identity != f"user-{user_id}":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid participant identity.",
        )

    # 5. Check that the user is actually connected to this LiveKit room.
    if (
        not settings.livekit_url
        or not settings.livekit_api_key
        or not settings.livekit_api_secret
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LiveKit is not configured.",
        )

    try:
        async with api.LiveKitAPI(
            url=settings.livekit_url,
            api_key=settings.livekit_api_key.get_secret_value(),
            api_secret=settings.livekit_api_secret.get_secret_value(),
        ) as livekit_client:
            participant_response = (
                await livekit_client.room.list_participants(
                    api.ListParticipantsRequest(
                        room=payload.room_name,
                    )
                )
            )

    except Exception as exc:
        logger.exception(
            "Could not verify LiveKit participant. room=%s",
            payload.room_name,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to verify the LiveKit voice session.",
        ) from exc

    participant_is_present = any(
        participant.identity == payload.participant_identity
        for participant in participant_response.participants
    )

    if not participant_is_present:
        await record_access_denial(
            session,
            actor_user_id=None,
            action="voice_participant_verification_denied",
            entity_type="voice_session",
            entity_id=payload.room_name,
            details={
                "reason": "Participant is not connected to the LiveKit room.",
                "claimed_participant_identity": payload.participant_identity,
            },
        )

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The participant is not connected to this voice session.",
        )

    # 6. Resolve the actual user from PostgreSQL.
    current_user = await UserRepository(session).get_by_id(user_id)

    if current_user is None or not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The VoiceOps user is unavailable or inactive.",
        )

    # 7. Reuse the existing authenticated chat workflow.
    # This preserves conversation history, warehouse permissions,
    # LangGraph routing, MCP tools, and existing response handling.

    trace_token = set_trace_channel("voice")

    try:
        return await chat(
            payload=ChatRequest(
                message=payload.message,
                conversation_id=payload.conversation_id,
            ),
            current_user=current_user,
            session=session,
        )
    finally:
        reset_trace_channel(trace_token)


# ---------------------------------------------------------------------------
# Audio Transcription - Authenticated users
# ---------------------------------------------------------------------------


def _is_valid_wav_header(data: bytes) -> bool:
    """Verify the RIFF/WAVE magic bytes instead of trusting Content-Type alone."""

    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


@router.post(
    "/transcribe",
    dependencies=[Depends(transcribe_rate_limit)],
)
async def transcribe(
    audio: UploadFile = File(...),
) -> dict[str, str]:
    """Transcribe an uploaded WAV audio recording."""

    supported_mime_types = {
        "audio/wav",
        "audio/x-wav",
    }

    if audio.content_type not in supported_mime_types:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported audio format. Please upload a WAV file.",
        )

    try:
        audio_bytes = await audio.read(MAX_AUDIO_BYTES + 1)

        if not audio_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The uploaded audio file is empty.",
            )

        if len(audio_bytes) > MAX_AUDIO_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="Audio file exceeds the 10 MB limit.",
            )

        if not _is_valid_wav_header(audio_bytes):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="Uploaded file is not a valid WAV audio recording.",
            )

        transcript = await transcribe_audio(
            audio_bytes=audio_bytes,
            mime_type=audio.content_type,
        )

        return {"transcript": transcript}

    except HTTPException:
        raise

    except ServerError as exc:
        logger.exception("Gemini transcription service is unavailable.")

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The transcription service is temporarily unavailable. "
                "Please try again."
            ),
        ) from exc

    except Exception as exc:
        logger.exception("Audio transcription failed.")

        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Audio transcription could not be completed.",
        ) from exc

    finally:
        await audio.close()
