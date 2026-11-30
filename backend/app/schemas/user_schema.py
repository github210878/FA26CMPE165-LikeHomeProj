# app/schemas/user.py
from datetime import datetime
from pydantic import BaseModel, ConfigDict, EmailStr, Field, UUID4


class RegisterUserRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=20)
    full_name: str | None = Field(default=None, max_length=100)
    phone: str | None = Field(default=None, max_length=30)


class RegisterUserResponse(BaseModel):
    user_id: int
    email: EmailStr
    full_name: str | None = None
    phone: str | None = None


class LoginUserRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=20)


class LoginUserResponse(BaseModel):
    user_id: int
    email: EmailStr
    full_name: str | None = None
    phone: str | None = None
    access_token: str
    token_type: str = "bearer"


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    old_password: str = Field(max_length=20)
    new_password: str = Field(min_length=8, max_length=20)


class DeleteUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(max_length=20)

class RewardHistoryItem(BaseModel):
    transaction_id: int
    points_change: int
    transaction_type: str
    created_at: datetime


class RewardHistoryResponse(BaseModel):
    status: bool = True
    reward_points: int
    history: list[RewardHistoryItem]


class RewardTransactionPreviewRequest(BaseModel):
    """Request to preview a wallet reward-point redemption."""

    model_config = ConfigDict(extra="forbid")

    amount: int = Field(gt=0)


class RewardTransactionPreviewResponse(BaseModel):
    """Projected account state for a reward redemption; no writes are made."""

    status: bool = True
    transaction_type: str = "redeem"
    points: int
    current_reward_points: int
    projected_reward_points: int
    current_balance: float
    projected_balance: float
    converted_amount: float


class WalletRedemptionRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: int = Field(strict=True, gt=0, le=2_147_483_647)  # Signed MySQL INT.
    request_id: UUID4


class WalletRedemptionResponse(BaseModel):
    status: bool
    message: str
    new_reward_points: int
    new_balance: float
    request_id: UUID4
    redemption_id: int
