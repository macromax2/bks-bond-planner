from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class BondMeta(Base):
    __tablename__ = "bonds_meta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    isin: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    secid: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    shortname: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    emitent_title: Mapped[Optional[str]] = mapped_column(String(255), index=True, nullable=True)
    emitent_inn: Mapped[Optional[str]] = mapped_column(String(32), index=True, nullable=True)

    nominal: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    faceunit: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    market_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # LAST
    aci: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # НКД
    coupon_percent: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    coupon_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    coupon_period: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    next_coupon_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    maturity_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    offer_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    coupon_type: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)  # fixed/floater/variable
    ytm: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    duration: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    list_level: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    trades_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # число сделок (ликвидность, MOEX)
    traded_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # оборот в ₽ (MOEX)
    is_ofz: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    rating: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    raw_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
