from __future__ import annotations

from datetime import date

from app.services.advisor_service import liquidity, settlement_deadline
from app.services.moex_service import (
    MoexService,
    _first,
    _per100_to_rub,
    _to_date,
    short_issuer,
)


class _Bond:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def test_to_date_parsing():
    assert _to_date("2027-06-02") == date(2027, 6, 2)
    assert _to_date("0000-00-00") is None
    assert _to_date(None) is None
    assert _to_date("") is None
    assert _to_date("15.05.2041") == date(2041, 5, 15)


def test_price_normalization():
    # котировка MOEX — % от номинала
    assert _per100_to_rub(50.286, 1000) == 502.86
    assert _per100_to_rub(None, 1000) is None
    assert _per100_to_rub(100.9, 1000) == 1009.0


def test_short_issuer():
    assert short_issuer('Общество с ограниченной ответственностью "Газпром капитал"') == "Газпром капитал"
    assert short_issuer('Публичное акционерное общество "Сбербанк России"') == "Сбербанк России"
    assert short_issuer("Министерство финансов Российской Федерации") == "Минфин России"
    assert short_issuer("ЛУКОЙЛ") == "ЛУКОЙЛ"
    assert short_issuer(None) is None


def test_first_prefers_non_empty():
    assert _first({"A": None, "B": ""}, "A", "B") is None
    assert _first({"A": None, "B": 5}, "A", "B") == 5
    assert _first({"a": 7}, "A") == 7  # case-insensitive


def test_parse_coupons_ignores_insane_value_rub():
    rows = [
        {
            "COUPONDATE": "2027-05-06",
            "RECORDDATE": "2027-05-04",
            "STARTDATE": "2026-11-06",
            "VALUE": 19.38,          # ₽ за штуку — ок
            "VALUEPRC": 3.875,
            "VALUE_RUB": 1203.41,    # мусор MOEX (> номинала) — должен быть отброшен
        },
        {"COUPONDATE": "2027-08-06", "VALUE": 9999.0, "VALUEPRC": 3.875},
    ]
    parsed = MoexService._parse_coupons(rows, 1000.0)
    assert len(parsed) == 2
    assert parsed[0]["rub"] == 19.38
    assert parsed[0]["record"] == date(2027, 5, 4)
    # VALUE аномален -> fallback на процент номинала
    assert parsed[1]["rub"] == 38.75


def test_liquidity_scoring():
    ofz = _Bond(is_ofz=True, list_level=1, trades_count=28000)
    assert liquidity(ofz)["score"] == 3
    assert liquidity(ofz)["liquid"] is True

    liquid_corp = _Bond(is_ofz=False, list_level=1, trades_count=500)
    assert liquidity(liquid_corp)["liquid"] is True

    illiquid = _Bond(is_ofz=False, list_level=3, trades_count=1)
    assert liquidity(illiquid)["liquid"] is False

    unknown = _Bond(is_ofz=False, list_level=None, trades_count=None)
    assert liquidity(unknown)["label"] == "нет данных"

    assert liquidity(None)["liquid"] is False


def test_settlement_deadline_is_t_plus_one_guard():
    # дата фиксации минус 2 дня: успеть купить с расчётами Т+1
    assert settlement_deadline(date(2027, 6, 1)) == date(2027, 5, 30)
