
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ApprovalRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class ApprovalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    action_type: str
    status: str
    order_id: UUID | None
    warehouse_id: UUID
    requested_by: UUID
    decided_by: UUID | None
    decision_reason: str | None
    failure_reason: str | None
    result_reference: str | None
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    executed_at: datetime | None
