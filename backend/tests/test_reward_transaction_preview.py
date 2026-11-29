from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.services import user_service


@pytest.fixture
def db():
    return Mock()


@pytest.fixture
def user():
    return SimpleNamespace(user_id=1, reward_points=1000)


def _forbid_writes(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Reward preview must not perform database writes")

    monkeypatch.setattr(
        user_service.user_dao,
        "update_user_reward_points_and_balance",
        forbidden,
    )
    monkeypatch.setattr(
        user_service.user_dao,
        "create_redeem_history",
        forbidden,
    )


def test_preview_reward_transaction_returns_projection_without_writes(
    monkeypatch, db, user
):
    monkeypatch.setattr(
        user_service.user_dao, "get_user_by_id", Mock(return_value=user)
    )
    monkeypatch.setattr(
        user_service.user_dao,
        "get_user_balance",
        Mock(return_value=Decimal("50.00")),
    )
    _forbid_writes(monkeypatch)

    result = user_service.preview_reward_transaction(db, user_id=1, amount=200)

    assert result == {
        "status": True,
        "transaction_type": "redeem",
        "points": 200,
        "current_reward_points": 1000,
        "projected_reward_points": 800,
        "current_balance": Decimal("50.00"),
        "projected_balance": Decimal("52.00"),
        "converted_amount": Decimal("2"),
    }
    # The in-memory user is unchanged too, not merely the persisted row.
    assert user.reward_points == 1000


def test_repeated_previews_are_side_effect_free(monkeypatch, db, user):
    monkeypatch.setattr(
        user_service.user_dao, "get_user_by_id", Mock(return_value=user)
    )
    monkeypatch.setattr(
        user_service.user_dao,
        "get_user_balance",
        Mock(return_value=Decimal("50.00")),
    )
    _forbid_writes(monkeypatch)

    first = user_service.preview_reward_transaction(db, 1, 200)
    second = user_service.preview_reward_transaction(db, 1, 200)

    assert first == second
    assert user.reward_points == 1000


@pytest.mark.parametrize("amount", [1001, 5000])
def test_preview_rejects_insufficient_points_without_writes(
    monkeypatch, db, user, amount
):
    monkeypatch.setattr(
        user_service.user_dao, "get_user_by_id", Mock(return_value=user)
    )
    _forbid_writes(monkeypatch)

    with pytest.raises(HTTPException) as exc_info:
        user_service.preview_reward_transaction(db, 1, amount)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Insufficient reward points to redeem"
    assert user.reward_points == 1000


def test_preview_missing_user_returns_404_without_writes(monkeypatch, db):
    monkeypatch.setattr(
        user_service.user_dao, "get_user_by_id", Mock(return_value=None)
    )
    _forbid_writes(monkeypatch)

    with pytest.raises(HTTPException) as exc_info:
        user_service.preview_reward_transaction(db, 999, 200)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "User not found"


def test_preview_missing_wallet_balance_returns_404_without_writes(
    monkeypatch, db, user
):
    monkeypatch.setattr(
        user_service.user_dao, "get_user_by_id", Mock(return_value=user)
    )
    monkeypatch.setattr(
        user_service.user_dao, "get_user_balance", Mock(return_value=None)
    )
    _forbid_writes(monkeypatch)

    with pytest.raises(HTTPException) as exc_info:
        user_service.preview_reward_transaction(db, 1, 200)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "User balance not found"


def test_execution_and_preview_share_the_same_projection_rules(
    monkeypatch, db, user
):
    monkeypatch.setattr(
        user_service.user_dao, "get_user_by_id", Mock(return_value=user)
    )
    monkeypatch.setattr(
        user_service.user_dao,
        "get_user_balance",
        Mock(return_value=Decimal("50.00")),
    )
    update = Mock(
        return_value=(
            SimpleNamespace(user_id=1, reward_points=800),
            SimpleNamespace(user_id=1, balance=Decimal("52.00")),
        )
    )
    history = Mock()
    monkeypatch.setattr(
        user_service.user_dao, "update_user_reward_points_and_balance", update
    )
    monkeypatch.setattr(user_service.user_dao, "create_redeem_history", history)

    preview = user_service.preview_reward_transaction(db, 1, 200)
    executed = user_service.redeem_reward_points(db, 1, 200)

    assert executed["new_reward_points"] == preview["projected_reward_points"]
    assert executed["new_balance"] == preview["projected_balance"]
    update.assert_called_once_with(
        db=db,
        user_id=1,
        new_reward_points=preview["projected_reward_points"],
        new_balance=preview["projected_balance"],
    )
    history.assert_called_once_with(db=db, user_id=1, reward_points_redeemed=200)
