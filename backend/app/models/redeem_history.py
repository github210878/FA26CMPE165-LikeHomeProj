from datetime import datetime

from sqlalchemy import Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.config.database import Base


class RedeemHistory(Base):
    __tablename__ = "redeem_histories"
    __table_args__ = (UniqueConstraint("user_id", "redeem_id", name="uq_redeem_history_owner"),)

    redeem_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True
    )

    user_id: Mapped[int] = mapped_column(Integer, nullable=False)

    reward_points_redeemed: Mapped[int] = mapped_column(Integer, nullable=False)

    redemption_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="wallet"
    )

    payment_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    reservation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[str] = mapped_column(
        String(100), nullable=False, default=lambda: datetime.now().isoformat()
    )
