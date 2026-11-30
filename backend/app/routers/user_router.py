from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config.database import get_db
from app.schemas.user_schema import (
    ChangePasswordRequest,
    DeleteUserRequest,
    LoginUserRequest,
    LoginUserResponse,
    RegisterUserRequest,
    RegisterUserResponse,
    RewardTransactionPreviewRequest,
    RewardTransactionPreviewResponse,
    WalletRedemptionRequestBody,
    WalletRedemptionResponse,
)
from app.services import user_service
from app.utilities.auth import get_current_user_id

router = APIRouter(prefix="/users", tags=["Users"])


@router.post("/register", response_model=RegisterUserResponse, status_code=201)
def register_user(user_info: RegisterUserRequest, db: Session = Depends(get_db)):
    return user_service.register_user(user_info, db)


@router.post("/login", response_model=LoginUserResponse)
def login_user(login_info: LoginUserRequest, db: Session = Depends(get_db)):
    return user_service.login_user(login_info, db)


@router.post("/change-password")
def change_password(
    change_password_info: ChangePasswordRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    return user_service.change_password(change_password_info, db, user_id)


@router.delete("/delete")
def delete_user(
    delete_user_info: DeleteUserRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    return user_service.delete_user(delete_user_info, db, user_id)


@router.post("/logout")
def logout_user(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Invalidate all currently issued access tokens for the user."""

    return user_service.logout_user(db, user_id)


@router.get("/me")
def get_current_user(
    user_id: int = Depends(get_current_user_id),
):
    return {
        "message": "Protected route accessed successfully",
        "user_id": user_id,
    }


@router.get("/get-reward-points")
def get_reward_points(
        db: Session = Depends(get_db),
        user_id: int = Depends(get_current_user_id),
):
    return user_service.get_my_reward_points(db, user_id)


@router.get("/get-balance")
def get_balance(
    db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)
):
    return user_service.get_balance(db, user_id)


@router.post(
    "/rewards/transactions/preview",
    response_model=RewardTransactionPreviewResponse,
)
def preview_reward_transaction(
    preview: RewardTransactionPreviewRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Preview a reward-point redemption without changing account state."""
    return user_service.preview_reward_transaction(db, user_id, preview.amount)


class WalletExecutionRoute(APIRoute):
    """Apply no-store to execution responses, including dependency and schema errors."""

    def get_route_handler(self):
        route = super().get_route_handler()

        async def handle(request: Request):
            try:
                response = await route(request)
            except RequestValidationError as exc:
                # Some invalid JSON inputs (for example NaN) cannot be
                # serialized back into a JSON validation response.
                errors = [
                    {key: error[key] for key in ("type", "loc", "msg")}
                    for error in exc.errors()
                ]
                response = JSONResponse(status_code=422, content={"detail": errors})
            except StarletteHTTPException as exc:
                exc.headers = {**(exc.headers or {}), "Cache-Control": "no-store"}
                raise
            except Exception as exc:
                raise HTTPException(
                    status_code=500, detail="Failed to update user account",
                    headers={"Cache-Control": "no-store"},
                ) from exc
            response.headers["Cache-Control"] = "no-store"
            return response

        return handle


wallet_execution = APIRouter(route_class=WalletExecutionRoute)


@wallet_execution.post("/redeem-reward-points", response_model=WalletRedemptionResponse)
def redeem_reward_points(
    redemption: WalletRedemptionRequestBody,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    return user_service.redeem_reward_points(db, user_id, redemption.amount, redemption.request_id)


@wallet_execution.get("/redeem-reward-points/{amount}", status_code=410)
def retired_wallet_redemption(amount: str, user_id: int = Depends(get_current_user_id)):
    raise HTTPException(status_code=410, detail={
        "code": "legacy_redemption_endpoint_retired",
        "message": "Use POST /users/redeem-reward-points with a request_id.",
    })


router.include_router(wallet_execution)


@router.get("/get-payment-history")
def get_payment_history(
    db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)
):
    return user_service.get_payment_history(db, user_id)


@router.get("/get-reward-points-history")
def get_reward_points_history(
    db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)
):
    return user_service.get_reward_points_history(db, user_id)

@router.get("/rewards/history")
def get_reward_history(
        db: Session = Depends(get_db),
        user_id: int = Depends(get_current_user_id),
):
    """Get reward history for the authenticated user."""
    return user_service.get_my_reward_history(db, user_id)