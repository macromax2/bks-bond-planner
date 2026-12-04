from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from sqlalchemy import Date, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CouponSchedule(Base):
    __tablename__ = "coupon_schedule"
    __table_args__ = (UniqueConstraint("isin", "coupon_date", "record_date", name="uq_coupon_isin_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    isin: Mapped[str] = mapped_column(String(32), ForeignKey("bonds_meta.isin", ondelete="CASCADE"), index=True, nullable=False)
    coupon_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    record_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    start_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    valueprc: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    value_rub: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    faceunit: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)

    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
