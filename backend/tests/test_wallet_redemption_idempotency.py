"""Exercise the public G5 wallet contract against real SQLAlchemy state."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.user import User
from app.models.user_balance import UserBalance
from test_reward_history_funding import financial_state, headers, reward_client as reward_client
from test_wallet_redemption_integrity import PREVIEW, REDEEM, redeem, set_wallet

REQUEST_ID = "550e8400-e29b-41d4-a716-446655440000"
REQUESTS = "wallet_redemption_requests"


def assert_reply(response, code):
    assert response.headers["Cache-Control"] == "no-store"
    assert response.status_code == code, response.text
    return response.json()


def test_success_replay_conflict_and_historical_snapshot(reward_client):
    client, engine = reward_client
    set_wallet(engine, 1000, 50)
    first = assert_reply(redeem(client, 500, headers(), REQUEST_ID.upper()), 200)
    assert first == {
        "status": True, "message": "Successfully redeemed 500 reward points",
        "new_reward_points": 500, "new_balance": 55.0, "request_id": REQUEST_ID,
        "redemption_id": first["redemption_id"],
    }
    assert type(first["new_balance"]) is float
    after_first = financial_state(engine)
    assert len(after_first["redeem_histories"]) == len(after_first[REQUESTS]) == 1
    assert after_first[REQUESTS][0][:6] == (1, REQUEST_ID, 500, first["redemption_id"], 500, Decimal("55.00"))
    assert assert_reply(redeem(client, 500, headers(), REQUEST_ID), 200) == first
    assert assert_reply(redeem(client, 200, headers(), REQUEST_ID), 409) == {
        "detail": {
            "code": "idempotency_conflict",
            "message": "This request_id has already been used with a different redemption amount.",
        }
    }
    assert financial_state(engine) == after_first

    next_result = assert_reply(redeem(client, 500, headers()), 200)
    assert next_result["new_reward_points"] == 0 and next_result["new_balance"] == 60.0
    after_second = financial_state(engine)
    assert len(after_second["redeem_histories"]) == len(after_second[REQUESTS]) == 2
    assert assert_reply(redeem(client, 500, headers(), REQUEST_ID), 200) == first
    assert financial_state(engine) == after_second

    # A historical replay succeeds even without a current wallet to lock.
    set_wallet(engine, 0, None)
    without_wallet = financial_state(engine)
    assert assert_reply(redeem(client, 500, headers(), REQUEST_ID), 200) == first
    assert financial_state(engine) == without_wallet


def test_same_identity_is_scoped_to_authenticated_user(reward_client):
    client, engine = reward_client
    set_wallet(engine, 1000, 50)
    with Session(engine) as db:
        db.add(UserBalance(user_id=2, balance=12.34))
        db.commit()
    left = assert_reply(redeem(client, 123, headers(), REQUEST_ID), 200)
    right = assert_reply(redeem(client, 123, headers(2, version=1), REQUEST_ID), 200)
    assert (left["new_reward_points"], left["new_balance"]) == (877, 51.23)
    assert (right["new_reward_points"], right["new_balance"]) == (377, 13.57)
    assert left["redemption_id"] != right["redemption_id"]
    assert assert_reply(redeem(client, 123, headers(), REQUEST_ID), 200) == left
    assert assert_reply(redeem(client, 123, headers(2, version=1), REQUEST_ID), 200) == right
    assert len(financial_state(engine)[REQUESTS]) == 2


def test_rejection_does_not_consume_identity_and_preview_does_not_reserve(reward_client):
    client, engine = reward_client
    set_wallet(engine, 100, 50)
    before = financial_state(engine)
    assert client.post(PREVIEW, json={"amount": 50}, headers=headers()).status_code == 200
    assert_reply(redeem(client, 500, headers(), REQUEST_ID), 400)
    assert financial_state(engine) == before
    set_wallet(engine, 1000, 50)
    accepted = assert_reply(redeem(client, 400, headers(), REQUEST_ID), 200)
    assert accepted["new_reward_points"] == 600 and accepted["new_balance"] == 54.0
    assert len(financial_state(engine)[REQUESTS]) == 1


@pytest.mark.parametrize("body", [
    {"amount": 1},
    {"amount": 1, "request_id": "garbage"},
    {"amount": 1, "request_id": "550e8400-e29b-11d4-a716-446655440000"},
    {"request_id": REQUEST_ID},
    {"amount": 0, "request_id": REQUEST_ID},
    {"amount": -1, "request_id": REQUEST_ID},
    {"amount": 1.5, "request_id": REQUEST_ID},
    {"amount": 1.0, "request_id": REQUEST_ID},
    {"amount": True, "request_id": REQUEST_ID},
    {"amount": "1", "request_id": REQUEST_ID},
    {"amount": 2_147_483_648, "request_id": REQUEST_ID},
    {"amount": 1, "request_id": REQUEST_ID, "user_id": 2},
])
def test_validation_is_strict_and_errors_are_no_store(reward_client, body):
    client, engine = reward_client
    before = financial_state(engine)
    assert_reply(client.post(REDEEM, json=body, headers=headers()), 422)
    assert financial_state(engine) == before


def test_retired_get_preserves_authentication_and_has_no_side_effects(reward_client):
    client, engine = reward_client
    before = financial_state(engine)
    assert_reply(client.get(REDEEM + "/500"), 401)
    assert_reply(client.get(REDEEM + "/500", headers=headers(2)), 401)
    response = client.get(REDEEM + "/500", headers=headers())
    assert assert_reply(response, 410) == {
        "detail": {
            "code": "legacy_redemption_endpoint_retired",
            "message": "Use POST /users/redeem-reward-points with a request_id.",
        }
    }
    assert financial_state(engine) == before


def test_request_insert_failure_rolls_back_and_can_retry(reward_client):
    client, engine = reward_client
    set_wallet(engine, 1000, 50)
    before = financial_state(engine)
    failures = []

    def fail_insert(_connection, _cursor, statement, *_):
        if statement.upper().startswith("INSERT INTO WALLET_REDEMPTION_REQUESTS"):
            failures.append(statement)
            raise RuntimeError("Synthetic identity insert fault")

    event.listen(engine, "before_cursor_execute", fail_insert)
    try:
        assert assert_reply(redeem(client, 500, headers(), REQUEST_ID), 500) == {
            "detail": "Failed to update user account",
        }
    finally:
        event.remove(engine, "before_cursor_execute", fail_insert)
    assert len(failures) == 1
    assert financial_state(engine) == before
    assert_reply(redeem(client, 500, headers(), REQUEST_ID), 200)
    assert len(financial_state(engine)[REQUESTS]) == 1


def test_successful_commit_with_lost_response_replays_without_writes(reward_client):
    client, engine = reward_client
    set_wallet(engine, 1000, 50)

    def lose_response(_session):
        raise RuntimeError("Synthetic loss after commit")

    event.listen(Session, "after_commit", lose_response)
    try:
        assert_reply(redeem(client, 500, headers(), REQUEST_ID), 500)
    finally:
        event.remove(Session, "after_commit", lose_response)
    after = financial_state(engine)
    replay = assert_reply(redeem(client, 500, headers(), REQUEST_ID), 200)
    assert len(after[REQUESTS]) == len(after["redeem_histories"]) == 1
    assert (replay["new_reward_points"], replay["new_balance"], replay["redemption_id"]) == (
        500, 55.0, after["redeem_histories"][0][0],
    )
    assert financial_state(engine) == after


@pytest.mark.parametrize("amount_json", ["NaN", "Infinity", "-Infinity"])
def test_nonfinite_json_amount_returns_safe_validation_error(reward_client, amount_json):
    client, engine = reward_client
    before = financial_state(engine)
    response = client.post(
        REDEEM, content=f'{{"amount":{amount_json},"request_id":"{REQUEST_ID}"}}',
        headers={**headers(), "Content-Type": "application/json"},
    )
    assert_reply(response, 422)
    assert financial_state(engine) == before


def test_replay_rejects_a_non_wallet_history_association(reward_client):
    from app.models.redeem_history import RedeemHistory

    client, engine = reward_client
    set_wallet(engine, 1000, 50)
    first = assert_reply(redeem(client, 500, headers(), REQUEST_ID), 200)
    with Session(engine) as db:
        db.get(RedeemHistory, first["redemption_id"]).redemption_type = "free_stay"
        db.commit()
    before = financial_state(engine)
    assert assert_reply(redeem(client, 500, headers(), REQUEST_ID), 500) == {
        "detail": "Failed to update user account",
    }
    assert financial_state(engine) == before
