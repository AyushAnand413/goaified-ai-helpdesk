from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from app.quota import Ledger, QuotaError
from app.settings import Settings

NOW = datetime(2026, 12, 21, 7, 59, tzinfo=timezone.utc)


def budget(tmp_path, **kw):
    return Ledger(
        Settings(gemini_verified_date="2026-12-20", gemini_external_used="0", **kw),
        tmp_path / "ledger",
    )


def test_concurrent_rotation_and_window(tmp_path):
    def take(i):
        try:
            budget(tmp_path, gemini_api_key=str(i)).reserve_request(
                "development", NOW - timedelta(seconds=60)
            )
            return 1
        except QuotaError:
            return 0

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(take, range(10))) == 5
    with pytest.raises(QuotaError):
        budget(tmp_path).reserve_request("development", NOW - timedelta(seconds=1))
    budget(tmp_path).reserve_request("development", NOW)


def test_day_and_reserve(tmp_path):
    ledger = budget(tmp_path, gemini_rpd=5)
    ledger.reserve_request("development", NOW)
    with pytest.raises(QuotaError):
        ledger.reserve_request("development", NOW)
    for _ in range(4):
        ledger.reserve_request("demo", NOW)
    midnight = NOW + timedelta(seconds=60)
    with pytest.raises(QuotaError):
        ledger.reserve_request("demo", midnight)
    ledger.settings.gemini_verified_date = "2026-12-21"
    ledger.reserve_request("development", midnight)


def test_unknown_external_and_429(tmp_path):
    ledger = budget(tmp_path)
    for used in ("", "16"):
        ledger.settings.gemini_external_used = used
        with pytest.raises(QuotaError):
            ledger.reserve_request("development", NOW)
    ledger.block(NOW)
    with pytest.raises(QuotaError):
        budget(tmp_path).reserve_request("development", NOW)
