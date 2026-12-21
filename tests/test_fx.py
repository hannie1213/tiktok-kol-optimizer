"""No external requests: the real shared database and deterministic public feed fixtures."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend import fx, repo

NOW = datetime(2026, 5, 15, 11, tzinfo=timezone.utc)
ECB = b"""<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
                 xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
<Cube><Cube time="2026-05-15">
  <Cube currency="MYR" rate="4.8000"/>
  <Cube currency="CNY" rate="7.8400"/>
</Cube></Cube></gesmes:Envelope>"""
BACKUP = b'{"base":"MYR","amount":1.0,"date":"2026-05-15","rates":{"CNY":1.633333335}}'
QUOTE = {"date": "2026-05-15", "rate": "1.63333333", "source": "ECB", "stale": False}


@pytest.fixture
def feeds(monkeypatch):
    calls = []
    data = {fx._ECB: ECB, fx._FRANKFURTER: BACKUP}

    def get(url, **kwargs):
        calls.append(url)
        if url not in data:
            raise httpx.ReadTimeout("Offline")
        return httpx.Response(200, content=data[url], request=httpx.Request("GET", url))

    monkeypatch.setattr(fx.httpx, "get", get)
    monkeypatch.setattr(fx, "_now", lambda: NOW)
    for key in [fx._CACHE, fx._RETRY]:
        repo.system_set(key, None)
    yield data, calls
    for key in [fx._CACHE, fx._RETRY]:
        repo.system_set(key, None)


def test_ecb_cross_rate_and_hourly_cache(feeds, monkeypatch):
    _, calls = feeds
    assert fx.current_rate() == QUOTE
    assert repo.system_get(fx._CACHE)["fetched_at"] == NOW.isoformat()
    monkeypatch.setattr(fx, "_now", lambda: NOW + timedelta(minutes=59))
    assert fx.current_rate() == QUOTE
    assert calls == [fx._ECB]
    monkeypatch.setattr(fx, "_now", lambda: NOW + timedelta(hours=1))
    assert fx.current_rate() == QUOTE
    assert calls == [fx._ECB, fx._ECB]


@pytest.mark.parametrize("invalid", [
    b"unavailable", ECB.replace(b"4.8000", b"0"), ECB.replace(b"7.8400", b"-1"),
    ECB.replace(b"MYR", b"USD"), ECB.replace(b"7.8400", b"NaN"),
    ECB.replace(b"7.8400", b"10000"), ECB.replace(b"2026-05-15", b"2026-05-16"),
    ECB.replace(b"2026-05-15", b"2026-05-08"),
])
def test_invalid_ecb_uses_checked_fallback(feeds, invalid):
    data, calls = feeds
    data[fx._ECB] = invalid
    assert fx.current_rate() == dict(QUOTE, source="Frankfurter", rate="1.63333334")
    assert calls == [fx._ECB, fx._FRANKFURTER]


@pytest.mark.parametrize("invalid", [
    BACKUP.replace(b"MYR", b"USD"), BACKUP.replace(b"1.0,", b"2,"),
    BACKUP.replace(b"1.633333335", b"false"), BACKUP.replace(b"1.633333335", b"0.05"),
    BACKUP.replace(b"2026-05-15", b"2026-05-01"),
])
def test_invalid_fallback_disables_quotes_without_overwriting_cache(feeds, invalid):
    data, _ = feeds
    del data[fx._ECB]
    data[fx._FRANKFURTER] = invalid
    assert fx.current_rate() is None
    assert repo.system_get(fx._CACHE) is None


def test_offline_retries_and_reference_date_expiry(feeds, monkeypatch):
    data, calls = feeds
    data.clear()
    assert fx.current_rate() is None
    assert fx.current_rate() is None
    assert len(calls) == 2
    data[fx._ECB] = ECB
    monkeypatch.setattr(fx, "_now", lambda: NOW + timedelta(minutes=5))
    assert fx.current_rate() == QUOTE
    data.clear()
    monkeypatch.setattr(fx, "_now", lambda: NOW + timedelta(days=6))
    assert fx.current_rate() == dict(QUOTE, stale=True)
    assert fx.current_rate() == dict(QUOTE, stale=True)
    assert len(calls) == 5
    monkeypatch.setattr(fx, "_now", lambda: NOW + timedelta(days=7))
    assert fx.current_rate() is None


def test_lagging_feeds_do_not_replace_newer_fixing(feeds, monkeypatch):
    data, _ = feeds
    assert fx.current_rate() == QUOTE
    monkeypatch.setattr(fx, "_now", lambda: NOW + timedelta(hours=2))
    for key in data:
        data[key] = data[key].replace(b'2026-05-15', b'2026-05-14')
    assert fx.current_rate() == dict(QUOTE, stale=True)
    assert repo.system_get(fx._CACHE)["date"] == QUOTE["date"]
