from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKeyConstraint, Integer, Numeric, String, UniqueConstraint, func
from sqlalchemy.dialects.mysql import CHAR, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column

from app.config.database import Base


class WalletRedemptionRequest(Base):
    """Immutable successful wallet conversion linked to its owning history row."""

    __tablename__ = "wallet_redemption_requests"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "redemption_id"], ["redeem_histories.user_id", "redeem_histories.redeem_id"],
            name="fk_wallet_request_history_owner", ondelete="CASCADE", onupdate="CASCADE",
        ),
        UniqueConstraint("redemption_id", name="uq_wallet_request_redemption"),
        CheckConstraint("amount > 0", name="chk_wallet_request_amount"),
    )

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(
        String(36).with_variant(CHAR(36, charset="ascii", collation="ascii_bin"), "mysql"),
        primary_key=True,
    )
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    redemption_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    result_reward_points: Mapped[int] = mapped_column(Integer, nullable=False)
    result_wallet_balance: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime().with_variant(TIMESTAMP(fsp=6), "mysql"),
        nullable=False,
        server_default=func.current_timestamp(),
    )
