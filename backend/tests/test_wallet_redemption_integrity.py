"""Exercise wallet monetary projection and persistence through the real API."""

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.user import User
from app.models.user_balance import UserBalance
from app.repositories import user_dao
from test_reward_history_funding import (
    HISTORY,
    add_payment,
    financial_state,
    headers,
    reward_client as reward_client,
)

PREVIEW = "/users/rewards/transactions/preview"
REDEEM = "/users/redeem-reward-points"


def redeem(client, amount, auth_headers, request_id=None, *, suffix=""):
    return client.post(
        REDEEM + suffix, json={"amount": amount, "request_id": str(request_id or uuid4())},
        headers=auth_headers,
    )


def set_wallet(engine, points, balance):
    with Session(engine) as db:
        db.get(User, 1).reward_points = points
        wallet = db.get(UserBalance, 1)
        if balance is None:
            db.delete(wallet)
        else:
            wallet.balance = balance
        db.commit()


@pytest.mark.parametrize(
    ("starting_balance", "points", "amount", "expected"),
    [(0.0, 1000, 1, "0.01"), (50.0, 1000, 500, "55.00"),
     (12.34, 123, 123, "13.57"), (99_999_999.98, 10, 1, "99999999.99")],
    ids=["zero-and-one-point", "whole-dollars", "odd-and-exact-points", "storage-limit"],
)
def test_preview_and_execution_preserve_cents(reward_client, starting_balance, points, amount, expected):
    client, engine = reward_client
    set_wallet(engine, points, starting_balance)
    with Session(engine) as db:
        assert type(db.get(UserBalance, 1).balance) is float

    before = financial_state(engine)
    preview = client.post(PREVIEW, json={"amount": amount}, headers=headers())
    assert preview.status_code == 200, preview.text
    projection = preview.json()
    assert projection == {
        "status": True, "transaction_type": "redeem", "points": amount,
        "current_reward_points": points, "projected_reward_points": points - amount,
        "current_balance": starting_balance, "converted_amount": float(Decimal(amount) / 100),
        "projected_balance": float(Decimal(expected)),
    }
    assert client.post(PREVIEW, json={"amount": amount}, headers=headers()).json() == projection
    assert financial_state(engine) == before

    executed = redeem(client, amount, headers())
    assert executed.status_code == 200, executed.text
    assert executed.json()["new_reward_points"] == points - amount
    assert type(executed.json()["new_balance"]) is float
    assert Decimal(str(executed.json()["new_balance"])) == Decimal(expected)
    after = financial_state(engine)
    assert len(after["wallet_redemption_requests"]) == 1
    assert executed.json()["redemption_id"] == after["redeem_histories"][0][0]
    assert Decimal(str(dict(after["user_balances"])[1])) == Decimal(expected)
    assert [row[1:6] for row in after["redeem_histories"]] == [(1, amount, "wallet", None, None)]


@pytest.mark.parametrize(("balance", "code", "detail"), [
    (None, 404, "User balance not found"),
    (float("inf"), 500, "Invalid wallet balance"),
    (12.345, 500, "Invalid wallet balance"),
    (99_999_999.99, 400, "Redemption would exceed the wallet balance limit"),
])
def test_invalid_or_overflowing_wallet_is_unchanged(reward_client, balance, code, detail):
    client, engine = reward_client
    set_wallet(engine, 1000, balance)
    before = financial_state(engine)
    for response in (
        client.post(PREVIEW, json={"amount": 1}, headers=headers()),
        redeem(client, 1, headers()),
    ):
        assert response.status_code == code
        assert response.json() == {"detail": detail}
    assert financial_state(engine) == before


def test_wallet_validates_preview_payload_and_execution_amount_distinctly(reward_client):
    client, engine = reward_client
    set_wallet(engine, 1000, 50)
    before = financial_state(engine)
    for payload in ({"amount": 0}, {"amount": -1}, {"amount": 1.5}, {"amount": "invalid"}, {}, {"amount": 1, "user_id": 2}):
        assert client.post(PREVIEW, json=payload, headers=headers()).status_code == 422
    for amount in (0, -1):
        assert redeem(client, amount, headers()).status_code == 422
    assert redeem(client, 1001, headers()).status_code == 400
    assert client.post(PREVIEW, json={"amount": 1001}, headers=headers()).status_code == 400
    assert redeem(client, "invalid", headers()).status_code == 422
    assert financial_state(engine) == before


@pytest.mark.parametrize("auth_headers", [{}, {"Authorization": "Bearer invalid"}, "missing", "stale"])
def test_wallet_requires_current_authentication(reward_client, auth_headers):
    client, engine = reward_client
    if auth_headers == "missing":
        auth_headers = headers(999)
    elif auth_headers == "stale":
        auth_headers = headers(2)
    before = financial_state(engine)
    assert client.post(PREVIEW, json={"amount": 1}, headers=auth_headers).status_code == 401
    assert redeem(client, 1, auth_headers).status_code == 401
    assert financial_state(engine) == before


def test_repeated_small_wallet_credits_only_affect_the_authenticated_user(reward_client):
    client, engine = reward_client
    set_wallet(engine, 1000, 50)
    with Session(engine) as db:
        db.add(UserBalance(user_id=2, balance=0))
        db.commit()

    for amount in range(1, 4):
        response = redeem(client, 1, headers(2, version=1), suffix="?user_id=1")
        assert response.status_code == 200
        assert Decimal(str(response.json()["new_balance"])) == Decimal(amount) / 100
    after = financial_state(engine)
    assert dict(after["user_balances"]) == {1: 50, 2: 0.03}
    assert dict((row[0], row[5]) for row in after["users"]) == {1: 1000, 2: 497}
    assert [row[1:6] for row in after["redeem_histories"]] == [(2, 1, "wallet", None, None)] * 3


def test_wallet_preview_does_not_reserve_points(reward_client):
    client, engine = reward_client
    set_wallet(engine, 1000, 50)
    assert client.post(PREVIEW, json={"amount": 600}, headers=headers()).status_code == 200
    assert redeem(client, 500, headers()).status_code == 200
    before = financial_state(engine)
    rejected = redeem(client, 600, headers())
    assert rejected.status_code == 400
    assert financial_state(engine) == before


def test_wallet_credit_and_booking_payment_keep_distinct_reward_history(reward_client):
    client, engine = reward_client
    set_wallet(engine, 1000, 12.34)
    with Session(engine) as db:
        add_payment(db, 1, 80.99, status="pending")
        add_payment(db, 2, 6, status="pending")
        db.commit()
    assert redeem(client, 123, headers()).status_code == 200
    adjusted = client.post("/bookings/apply-balance/1/5", headers=headers())
    assert adjusted.status_code == 200
    assert adjusted.json()["amount"] == 75.99
    assert client.post("/bookings/pay/1", headers=headers()).status_code == 200
    assert client.get("/bookings/pay-with-reward-points/2", headers=headers()).status_code == 200

    stored = financial_state(engine)
    assert Decimal(str(dict(stored["user_balances"])[1])) == Decimal("8.57")
    assert [row[1:6] for row in stored["redeem_histories"]] == [
        (1, 123, "wallet", None, None), (1, 600, "free_stay", 2, 2),
    ]
    response = client.get(HISTORY, headers=headers()).json()
    assert response["reward_points"] == 352
    assert sorted((entry["transaction_type"], entry["points_change"]) for entry in response["history"]) == [
        ("earned", 75), ("redeemed", -600), ("redeemed", -123),
    ]
    assert financial_state(engine) == stored


@pytest.mark.parametrize(
    "statement_prefix", ["UPDATE USERS", "UPDATE USER_BALANCES", "INSERT INTO REDEEM_HISTORIES"],
    ids=["points", "wallet", "history"],
)
def test_failed_write_rolls_back_the_entire_redemption(reward_client, statement_prefix):
    client, engine = reward_client
    set_wallet(engine, 1000, 50)
    before = financial_state(engine)
    failures = []

    def fail_write(_connection, _cursor, statement, *_):
        if statement.upper().startswith(statement_prefix):
            failures.append(statement_prefix)
            raise RuntimeError("Synthetic write failure")

    event.listen(engine, "before_cursor_execute", fail_write)
    try:
        response = redeem(client, 500, headers())
    finally:
        event.remove(engine, "before_cursor_execute", fail_write)

    assert failures == [statement_prefix]
    assert response.status_code == 500
    assert response.json() == {"detail": "Failed to update user account"}
    assert financial_state(engine) == before


def test_legacy_dao_raises_application_error_and_rolls_back_missing_wallet(reward_client):
    _, engine = reward_client
    set_wallet(engine, 1000, None)
    before = financial_state(engine)
    with Session(engine) as db, pytest.raises(HTTPException) as error:
        user_dao.update_user_reward_points_and_balance(db, 1, 500, Decimal("55.00"))
    assert error.value.status_code == 404
    assert error.value.detail == "User balance not found"
    assert financial_state(engine) == before


def test_deleted_user_cannot_preview_or_redeem(reward_client):
    client, engine = reward_client
    with Session(engine) as db:
        db.get(User, 1).status = "deleted"
        db.commit()
    before = financial_state(engine)
    assert client.post(PREVIEW, json={"amount": 500}, headers=headers()).status_code == 401
    response = redeem(client, 500, headers())
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert financial_state(engine) == before
