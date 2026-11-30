"""Verify payment funding and reward history with real SQLAlchemy queries."""

from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.config.database import Base, get_db
from app.main import app
from app.models.hotel import Hotel
from app.models.payment import Payment
from app.models.redeem_history import RedeemHistory
from app.models.reservation import Reservation
from app.models.room_type import RoomType
from app.models.user import User
from app.models.user_balance import UserBalance
from app.models.wallet_redemption_request import WalletRedemptionRequest
from app.schemas.user_schema import RewardHistoryResponse
from app.utilities import auth

HISTORY = "/users/rewards/history"
LEGACY = "/users/get-reward-points-history"
RECORDED_AT = datetime(2026, 1, 1, 12)


@pytest.fixture
def reward_client(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'reward-history.sqlite'}")
    Base.metadata.create_all(engine)
    seed_accounts(engine)

    def test_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, test_db)
    monkeypatch.setattr(auth, "JWT_SECRET_KEY", "reward-history-fixture-signing-key")
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, engine
    engine.dispose()


def seed_accounts(engine):
    with Session(engine) as db:
        db.add_all([
            User(user_id=1, email="owner@example.com", password_hash="fixture",
                 reward_points=30_000),
            User(user_id=2, email="other@example.com", password_hash="fixture",
                 reward_points=500, session_version=1),
            Hotel(hotel_id=1, name="Fixture Hotel", hotel_token="reward-history-fixture"),
        ])
        db.flush()
        db.add_all([
            RoomType(room_type_id=1, hotel_id=1, type_name="Queen", price_per_night=100),
            UserBalance(user_id=1, balance=25),
        ])
        db.commit()


def headers(user_id=1, version=0):
    token = auth.create_access_token(user_id, session_version=version, subject_type="user")
    return {"Authorization": f"Bearer {token}"}


def add_payment(db, payment_id, amount, *, owner=1, status="paid", kind="booking",
                reservation_id=None):
    if reservation_id is None:
        reservation_id = payment_id
        db.add(Reservation(
            reservation_id=reservation_id, user_id=owner, room_type_id=1,
            check_in_date=date(2027, 6, 1), check_out_date=date(2027, 6, 2),
            total_price=amount, status="cancelled" if kind == "cancellation" else "confirmed",
        ))
        db.flush()
    db.add(Payment(
        payment_id=payment_id, reservation_id=reservation_id, amount=amount,
        payment_type=kind, payment_status=status,
        created_at=RECORDED_AT + timedelta(minutes=payment_id),
    ))
    db.flush()


def add_redemption(db, redeem_id, amount, *, owner=1, kind="free_stay",
                   payment_id=None, reservation_id=None):
    db.add(RedeemHistory(
        redeem_id=redeem_id, user_id=owner, reward_points_redeemed=amount,
        redemption_type=kind, payment_id=payment_id, reservation_id=reservation_id,
        created_at=RECORDED_AT + timedelta(minutes=redeem_id),
    ))


def financial_state(engine):
    with Session(engine) as db:
        return {
            model.__tablename__: [tuple(row) for row in db.execute(
                select(model.__table__).order_by(*model.__table__.primary_key)
            )]
            for model in (User, UserBalance, Payment, Reservation, RedeemHistory, WalletRedemptionRequest)
        }


def test_paid_with_points_keeps_only_the_redemption_and_real_booking_earnings(reward_client):
    client, engine = reward_client
    with Session(engine) as db:
        # The starting 30,000 points are fixture data with no synthetic earning entries.
        add_payment(db, 1, 300, status="pending")
        add_payment(db, 2, 294, status="pending")
        db.commit()

    assert client.post("/bookings/pay/1", headers=headers()).status_code == 200
    paid = client.get("/bookings/pay-with-reward-points/2", headers=headers())
    assert paid.status_code == 200, paid.text
    assert paid.json()["payment_status"] == "paid"

    with Session(engine) as db:
        redemption = db.scalars(select(RedeemHistory)).one()
        assert (redemption.user_id, redemption.payment_id, redemption.reservation_id,
                redemption.redemption_type, redemption.reward_points_redeemed) == (
            1, 2, 2, "free_stay", 29_400,
        )
        redemption_id = redemption.redeem_id

    stored = financial_state(engine)
    response = client.get(HISTORY, headers=headers())
    assert response.status_code == 200
    payload = response.json()
    history = RewardHistoryResponse.model_validate(payload)
    assert history.reward_points == 900
    assert [(entry.transaction_id, entry.transaction_type, entry.points_change)
            for entry in history.history] == [
        (-redemption_id, "redeemed", -29_400),
        (1, "earned", 300),
    ]
    assert client.get(HISTORY, headers=headers()).json() == payload
    assert financial_state(engine) == stored


def test_history_requires_matching_booking_payment_reservation_and_owner(reward_client):
    client, engine = reward_client
    with Session(engine) as db:
        add_payment(db, 1, 80.99)
        add_payment(db, 2, 35.50, reservation_id=1)
        add_payment(db, 3, 19.99)
        add_payment(db, 4, 98.10)
        add_payment(db, 5, 18, status="pending")
        add_payment(db, 6, 28, status="failed")
        add_payment(db, 7, 38, status="refunded")
        add_payment(db, 8, 48, kind="cancellation")
        add_payment(db, 9, 58, owner=2)
        add_payment(db, 10, 100)
        add_redemption(db, 11, 8_099, payment_id=1, reservation_id=1)
        # The schema allows two records pointing to the same booking payment.
        add_redemption(db, 12, 8_099, payment_id=1, reservation_id=1)
        add_redemption(db, 13, 1_999, payment_id=3, reservation_id=3)
        add_redemption(db, 14, 111, payment_id=4, reservation_id=3)
        add_redemption(db, 15, 222, payment_id=4)
        add_redemption(db, 16, 333, reservation_id=4)
        add_redemption(db, 17, 444, payment_id=4, reservation_id=4, owner=2)
        add_redemption(db, 18, 500, kind="wallet")
        add_redemption(db, 19, 600, kind="wallet", payment_id=10, reservation_id=10)
        db.commit()

    before = financial_state(engine)
    response = client.get(HISTORY, params={"user_id": 2}, headers=headers())
    assert response.status_code == 200
    data = response.json()
    assert data["reward_points"] == 30_000
    assert [(entry["transaction_id"], entry["points_change"])
            for entry in data["history"]] == [
        (-19, -600), (-18, -500), (-16, -333), (-15, -222), (-14, -111),
        (-13, -1_999), (-12, -8_099), (-11, -8_099), (10, 100), (4, 98), (2, 35),
    ]
    assert client.get(HISTORY, headers=headers()).json() == data
    other = client.get(HISTORY, headers=headers(2, version=1)).json()
    assert other["reward_points"] == 500
    assert [entry["transaction_id"] for entry in other["history"]] == [-17, 9]
    assert financial_state(engine) == before


@pytest.mark.parametrize("path", [HISTORY, LEGACY])
def test_history_keeps_bearer_and_session_validation(reward_client, path):
    client, _ = reward_client
    missing = client.get(path)
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"
    assert missing.json() == {"detail": "Bearer authentication is required"}
    stale = client.get(path, headers=headers(2))
    assert stale.status_code == 401
    assert stale.json() == {"detail": "Session is no longer valid"}


def test_wallet_adjusted_booking_earns_on_remaining_ordinary_payment(reward_client):
    client, engine = reward_client
    with Session(engine) as db:
        add_payment(db, 1, 40.99, status="pending")
        add_redemption(db, 11, 500, kind="wallet")
        db.commit()

    adjusted = client.post("/bookings/apply-balance/1/5", headers=headers())
    assert adjusted.status_code == 200, adjusted.text
    assert adjusted.json()["amount"] == 35.99
    assert client.post("/bookings/pay/1", headers=headers()).status_code == 200
    before = financial_state(engine)
    assert before["user_balances"] == [(1, 20)]
    data = client.get(HISTORY, headers=headers()).json()
    assert data["reward_points"] == 30_035
    assert [(item["transaction_id"], item["points_change"]) for item in data["history"]] == [
        (-11, -500), (1, 35),
    ]
    assert financial_state(engine) == before


def test_legacy_history_keeps_its_conversion_and_shape(reward_client):
    client, engine = reward_client
    empty = client.get(LEGACY, headers=headers())
    assert empty.status_code == 200, empty.text
    assert empty.json() == {
        "status": True, "reward_points_history": [],
    }
    with Session(engine) as db:
        add_payment(db, 1, 12.34)
        add_payment(db, 2, 20)
        add_payment(db, 3, 18.25, kind="cancellation")
        add_payment(db, 4, 99, status="pending")
        add_redemption(db, 11, 2_000, payment_id=2, reservation_id=2)
        add_redemption(db, 12, 100, kind="wallet", payment_id=1, reservation_id=1)
        db.commit()

    before = financial_state(engine)
    response = client.get(LEGACY, headers=headers())
    assert response.status_code == 200, response.text
    data = response.json()
    assert data.keys() == {"status", "reward_points_history"}
    assert data["status"] is True
    entries = data["reward_points_history"]
    assert all(entry.keys() == {"type", "reward_points_change", "created_at"} for entry in entries)
    assert [(item["type"], item["reward_points_change"]) for item in entries] == [
        ("redeemed", -100), ("redeemed", -2_000), ("earned", 1_825), ("earned", 1_234),
    ]
    assert client.get(LEGACY, headers=headers()).json() == data
    assert financial_state(engine) == before
