from decimal import Decimal, InvalidOperation

from fastapi import Depends, HTTPException
from pwdlib import PasswordHash
from sqlalchemy import exists
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from datetime import datetime
from decimal import ROUND_FLOOR
from uuid import UUID

from app.models.payment import Payment
from app.models.redeem_history import RedeemHistory
from app.models.reservation import Reservation
from app.models.wallet_redemption_request import WalletRedemptionRequest

from app.config.constants import Constants
from app.repositories import user_dao
from app.repositories.booking_dao import lock_active_user_for_payment
from app.schemas.user_schema import (
    ChangePasswordRequest,
    DeleteUserRequest,
    LoginUserRequest,
    LoginUserResponse,
    RegisterUserRequest,
    RegisterUserResponse,
)
from app.utilities.auth import create_access_token, get_current_user_id

PASSWORD_HASHER = PasswordHash.recommended()
REWARD_POINT_CONVERSION_RATE = Constants.REWARD_POINTS_PER_DOLLAR
_WALLET_CENT = Decimal("0.01")
_MAX_WALLET_BALANCE = Decimal("99999999.99")  # user_balances.balance is DECIMAL(10, 2).


def _is_duplicate_user_email(error: IntegrityError) -> bool:
    original = error.orig
    if getattr(original, "sqlite_errorname", None) == "SQLITE_CONSTRAINT_UNIQUE":
        return str(original) == "UNIQUE constraint failed: users.email"

    # MySQL reports the unique index name after the duplicate value.
    if len(original.args) == 2 and original.args[0] == 1062:
        _, separator, key = str(original.args[1]).rpartition(" for key ")
        return bool(separator) and key.strip("'`") in {"email", "users.email"}
    return False


def register_user(user_info: RegisterUserRequest, db: Session) -> RegisterUserResponse:
    email = user_info.email.lower()
    try:
        if user_dao.get_user_by_email(db=db, email=email):
            raise HTTPException(status_code=409, detail="Email already registered")

        password_hash = PASSWORD_HASHER.hash(user_info.password)
        try:
            new_user = user_dao.create_user(
                db=db,
                email=email,
                password_hash=password_hash,
                full_name=user_info.full_name,
                phone=user_info.phone,
            )
        except IntegrityError as error:
            if _is_duplicate_user_email(error):
                raise HTTPException(status_code=409, detail="Email already registered") from error
            raise

        user_dao.create_user_balance(db=db, user_id=new_user.user_id)
        response = RegisterUserResponse(
            user_id=new_user.user_id,
            email=new_user.email,
            full_name=new_user.full_name,
            phone=new_user.phone,
        )
        db.commit()
        return response
    except Exception:
        db.rollback()
        raise


def login_user(login_info: LoginUserRequest, db: Session):
    user = user_dao.get_user_by_email(db=db, email=login_info.email.lower())

    if (
        not user
        or user.status != "active"
        or not PASSWORD_HASHER.verify(login_info.password, user.password_hash)
    ):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    access_token = create_access_token(
        user.user_id,
        session_version=getattr(user, "session_version", 0),
        subject_type="user",
    )

    return LoginUserResponse(
        user_id=user.user_id,
        email=user.email,
        full_name=user.full_name,
        phone=user.phone,
        access_token=access_token,
        token_type="bearer",
    )


def change_password(
    change_password_info: ChangePasswordRequest,
    db: Session,
    user_id: int,
):
    user = user_dao.get_user_by_id(db=db, user_id=user_id)

    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if not PASSWORD_HASHER.verify(
        change_password_info.old_password, user.password_hash
    ):
        raise HTTPException(status_code=401, detail="Old password is incorrect")

    new_password_hash = PASSWORD_HASHER.hash(change_password_info.new_password)
    user_dao.update_user_password(
        db=db, user_id=user_id, new_password_hash=new_password_hash
    )

    return {"status": True, "message": "Password changed successfully"}


def delete_user(
    delete_user_info: DeleteUserRequest,
    db: Session,
    user_id: int,
):
    user = user_dao.get_user_by_id(db=db, user_id=user_id)

    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if not PASSWORD_HASHER.verify(delete_user_info.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Password is incorrect")

    deleted_user = user_dao.delete_user(db=db, user_id=user_id)
    if not deleted_user or deleted_user.status != "deleted":
        raise HTTPException(status_code=500, detail="Failed to delete user")
    else:
        return {"status": True, "message": "User deleted successfully"}


def logout_user(db: Session, user_id: int):
    """Invalidate all currently issued access tokens for a user."""

    user = user_dao.invalidate_user_sessions(db=db, user_id=user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    return {"status": True, "message": "Logged out successfully"}



def get_my_reward_points(db: Session, user_id: int):
    """Return the authenticated user's current reward points."""

    user = user_dao.get_user_by_id(
        db=db,
        user_id=user_id,
    )

    if not user:
        raise HTTPException(
            status_code=404,
            detail="User not found",
        )

    return {
        "status": True,
        "reward_points": user.reward_points,
    }
def get_balance(db: Session, user_id: int = Depends(get_current_user_id)):
    """Query balance by the user_id via user_dao"""

    user = user_dao.get_user_by_id(user_id=user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user_balance = user_dao.get_user_balance(db=db, user_id=user_id)
    return {
        "status": True,
        "balance": user_balance,
    }


def _validate_reward_redemption_amount(amount: int) -> None:
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be greater than zero")


def _reward_redemption_projection(
    reward_points: int, current_balance: float | Decimal | None, amount: int
):
    """Calculate a redemption from account values provided by the caller."""
    if reward_points < amount:
        raise HTTPException(
            status_code=400, detail="Insufficient reward points to redeem"
        )

    if current_balance is None:
        raise HTTPException(status_code=404, detail="User balance not found")

    # The ORM exposes a float even though the wallet stores decimal cents.
    try:
        current_balance = Decimal(str(current_balance))
    except InvalidOperation:
        raise HTTPException(status_code=500, detail="Invalid wallet balance") from None
    if (
        not current_balance.is_finite()
        or abs(current_balance) > _MAX_WALLET_BALANCE
        or current_balance != current_balance.quantize(_WALLET_CENT)
    ):
        raise HTTPException(status_code=500, detail="Invalid wallet balance")

    converted_amount = Decimal(amount) / Decimal(str(REWARD_POINT_CONVERSION_RATE))
    new_balance = current_balance + converted_amount
    if new_balance > _MAX_WALLET_BALANCE:
        raise HTTPException(status_code=400, detail="Redemption would exceed the wallet balance limit")

    return {
        "current_reward_points": reward_points,
        "new_reward_points": reward_points - amount,
        "current_balance": current_balance,
        "new_balance": new_balance,
        "converted_amount": converted_amount,
    }


def preview_reward_transaction(db: Session, user_id: int, amount: int):
    """Preview a wallet reward redemption without performing any database writes."""
    _validate_reward_redemption_amount(amount)
    user = user_dao.get_user_by_id(db=db, user_id=user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    projection = _reward_redemption_projection(
        user.reward_points, user_dao.get_user_balance(db=db, user_id=user_id), amount
    )
    return {
        "status": True,
        "transaction_type": "redeem",
        "points": amount,
        "current_reward_points": projection["current_reward_points"],
        "projected_reward_points": projection["new_reward_points"],
        "current_balance": projection["current_balance"],
        "projected_balance": projection["new_balance"],
        "converted_amount": projection["converted_amount"],
    }


def _wallet_redemption_response(request: WalletRedemptionRequest) -> dict:
    return {
        "status": True,
        "message": f"Successfully redeemed {request.amount} reward points",
        "new_reward_points": request.result_reward_points,
        "new_balance": float(request.result_wallet_balance),
        "request_id": request.request_id,
        "redemption_id": request.redemption_id,
    }


def _replay_wallet_redemption(db: Session, user_id: int, request_id: str, amount: int):
    result = user_dao.get_wallet_redemption_request(db, user_id, request_id)
    if result is None:
        return None

    request, history = result
    if (
        history is None
        or history.user_id != user_id
        or history.redemption_type != "wallet"
        or history.reward_points_redeemed != request.amount
        or history.payment_id is not None
        or history.reservation_id is not None
    ):
        raise RuntimeError("Invalid wallet redemption history association")
    if request.amount != amount:
        raise HTTPException(status_code=409, detail={
            "code": "idempotency_conflict",
            "message": "This request_id has already been used with a different redemption amount.",
        })
    return _wallet_redemption_response(request)


def _lock_wallet_reward_owner(db: Session, user_id: int):
    user = lock_active_user_for_payment(db, user_id)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="User is inactive or does not exist",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def _is_duplicate_wallet_request_identity(error: IntegrityError) -> bool:
    original = error.orig
    if getattr(original, "sqlite_errorname", None) == "SQLITE_CONSTRAINT_PRIMARYKEY":
        return str(original) == (
            "UNIQUE constraint failed: wallet_redemption_requests.user_id, "
            "wallet_redemption_requests.request_id"
        )
    if len(original.args) == 2 and original.args[0] == 1062:
        _, separator, key = str(original.args[1]).rpartition(" for key ")
        return bool(separator) and key.strip("'`") in {"PRIMARY", "wallet_redemption_requests.PRIMARY"}
    return False


def redeem_reward_points(db: Session, user_id: int, amount: int, request_id: UUID):
    """Commit one wallet redemption and its immutable result under the owner lock."""
    identity = str(request_id)
    try:
        _validate_reward_redemption_amount(amount)
        # Authentication's ordinary read may have opened a REPEATABLE READ
        # snapshot. It made no writes. Reset it so the first consistent read
        # follows the current owner lock and sees any preceding redemption.
        # No gap lock on an absent identity is needed across different users.
        db.rollback()
        user = _lock_wallet_reward_owner(db, user_id)
        response = _replay_wallet_redemption(db, user_id, identity, amount)
        if response is not None:
            db.rollback()
            return response

        wallet = user_dao.lock_user_balance(db, user_id)
        projection = _reward_redemption_projection(
            user.reward_points, wallet.balance if wallet is not None else None, amount
        )
        user.reward_points = projection["new_reward_points"]
        wallet.balance = projection["new_balance"]
        history = user_dao.create_redeem_history(
            db=db, user_id=user_id, reward_points_redeemed=amount,
            redemption_type="wallet", commit=False,
        )
        request = WalletRedemptionRequest(
            user_id=user_id,
            request_id=identity,
            amount=amount,
            redemption_id=history.redeem_id,
            result_reward_points=projection["new_reward_points"],
            result_wallet_balance=projection["new_balance"],
        )
        db.add(request)
        try:
            db.flush()
        except IntegrityError as exc:
            # All earlier writes already flushed. Only this INSERT can fail
            # here, and only its composite primary key can indicate a replay.
            if not _is_duplicate_wallet_request_identity(exc):
                raise
            db.rollback()
            _lock_wallet_reward_owner(db, user_id)
            response = _replay_wallet_redemption(db, user_id, identity, amount)
            if response is None:
                raise
            db.rollback()
            return response

        response = _wallet_redemption_response(request)
        db.commit()
        return response
    except Exception as exc:
        try:
            db.rollback()
        except SQLAlchemyError as rollback_error:
            exc.add_note(f"Wallet rollback failed with {type(rollback_error).__name__}")
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(status_code=500, detail="Failed to update user account") from exc


def get_redeem_history(db: Session, user_id: int):
    """Get redeem history for a user"""

    user = user_dao.get_user_by_id(user_id=user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    redeem_history = user_dao.get_redeem_history(db=db, user_id=user_id)
    return {
        "status": True,
        "redeem_history": redeem_history,
    }


def get_reservation_history(db: Session, user_id: int):
    """Get reservation history for a user"""

    user = user_dao.get_user_by_id(user_id=user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    reservations = user_dao.get_reservation_history(db=db, user_id=user_id)
    return {
        "status": True,
        "reservations": reservations,
    }


def get_payment_history(db: Session, user_id: int):
    """Get payment history for a user"""

    user = user_dao.get_user_by_id(user_id=user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    payments = user_dao.get_payment_history(db=db, user_id=user_id)
    return {
        "status": True,
        "payments": payments,
    }


def get_reward_points_history(db: Session, user_id: int):
    """Get reward points history for a user."""
    user = user_dao.get_user_by_id(db=db, user_id=user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    reward_points_history = []
    payment_history = user_dao.get_payment_history(db=db, user_id=user_id)
    redeem_history = user_dao.get_redeem_history(db=db, user_id=user_id)
    # Keep the legacy DAO's payment selection and use only this user's redemptions.
    redeemed_bookings = {
        (redeem.payment_id, redeem.reservation_id)
        for redeem in redeem_history
        if redeem.redemption_type == "free_stay"
    }

    for payment in payment_history:
        if payment.payment_status != "paid":
            continue
        if (
            payment.payment_type == "booking"
            and (payment.payment_id, payment.reservation_id) in redeemed_bookings
        ):
            continue
        reward_points_history.append(
            {
                "reward_points_change": Decimal(str(payment.amount))
                * Decimal(str(REWARD_POINT_CONVERSION_RATE)),
                "type": "earned",
                "created_at": payment.created_at,
            }
        )

    for redeem in redeem_history:
        reward_points_history.append(
            {
                "reward_points_change": -redeem.reward_points_redeemed,
                "type": "redeemed",
                "created_at": redeem.created_at,
            }
        )

    # Compare ORM datetimes and ISO strings without changing the response values.
    def history_date(entry):
        created_at = entry["created_at"]
        return datetime.fromisoformat(created_at) if isinstance(created_at, str) else created_at

    reward_points_history.sort(key=history_date, reverse=True)

    return {
        "status": True,
        "reward_points_history": reward_points_history,
    }


def get_my_reward_history(db: Session, user_id: int):
    """Return the authenticated user's earned and redeemed reward history."""

    user = user_dao.get_user_by_id(db=db, user_id=user_id)

    if user is None:
        raise HTTPException(
            status_code=404,
            detail="User not found",
        )

    history = []

    # Earned points from paid booking payments belonging to this user.
    payments = (
        db.query(Payment)
        .join(
            Reservation,
            Payment.reservation_id == Reservation.reservation_id,
            )
        .filter(
            Reservation.user_id == user_id,
            Payment.payment_type == "booking",
            Payment.payment_status == "paid",
            ~exists().where(
                RedeemHistory.payment_id == Payment.payment_id,
                RedeemHistory.reservation_id == Reservation.reservation_id,
                RedeemHistory.user_id == Reservation.user_id,
                RedeemHistory.redemption_type == "free_stay",
            ),
        )
        .all()
    )

    for payment in payments:
        # Booking payments currently award one point
        # per completed dollar, not 100 points per dollar.
        points = int(
            Decimal(str(payment.amount)).to_integral_value(
                rounding=ROUND_FLOOR
            )
        )

        history.append({
            "transaction_id": payment.payment_id,
            "points_change": points,
            "transaction_type": "earned",
            "created_at": payment.created_at,
        })

    # Redeemed points from Jesse's existing database table.
    redemptions = user_dao.get_redeem_history(
        db=db,
        user_id=user_id,
    ) or []

    for redemption in redemptions:
        created_at = redemption.created_at

        # The existing SQLAlchemy redemption model stores
        # timestamps as strings, while the SQL table uses TIMESTAMP.
        if isinstance(created_at, str):
            created_at = datetime.fromisoformat(created_at)

        history.append({
            # Negative IDs distinguish redemption entries
            # from payment IDs without creating another ledger.
            "transaction_id": -redemption.redeem_id,
            "points_change": -redemption.reward_points_redeemed,
            "transaction_type": "redeemed",
            "created_at": created_at,
        })

    history.sort(
        key=lambda item: item["created_at"],
        reverse=True,
    )

    return {
        "status": True,
        "reward_points": user.reward_points,
        "history": history,
    }