"""Public daily reference rates for Alipay. No merchant data leaves Lumio."""
import json
import logging
import threading
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

import httpx
from defusedxml import ElementTree

from backend import repo

log = logging.getLogger("kol.fx")
_ECB = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
_FRANKFURTER = "https://api.frankfurter.dev/v1/latest?base=MYR&symbols=CNY"
_CACHE = "fx.myr_cny"
_RETRY = _CACHE + ".retry"
_REFRESH = timedelta(hours=1)
_BACKOFF = timedelta(minutes=5)
_fetch_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc)


def _quote(day, rate, source, today):
    # Age is measured from publication, not our last successful download.
    published = date.fromisoformat(day)
    if published.isoformat() != day or not 0 <= (today - published).days < 7:
        raise ValueError("Outdated or future reference date")
    if source not in ("ECB", "Frankfurter") or not rate.is_finite() or not Decimal("0.5") <= rate <= 5:
        raise ValueError("Invalid MYR/CNY reference")
    return {"date": day, "rate": str(rate.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)),
            "source": source, "stale": False}


def _ecb(data, today):
    # Both legs must be relative to the same EUR on the same fixing day.
    root = ElementTree.fromstring(data, forbid_dtd=True)
    cube = root.find(".//{*}Cube[@time]")
    if cube is None:
        raise ValueError("Missing ECB reference date")
    rates = {}
    for leg in cube:
        currency = leg.get("currency")
        if currency in ("MYR", "CNY"):
            value = Decimal(leg.attrib["rate"])
            if currency in rates or not value.is_finite() or not 0 < value < 100:
                raise ValueError("Invalid ECB currency leg")
            rates[currency] = value
    return _quote(cube.attrib["time"], rates["CNY"] / rates["MYR"], "ECB", today)


def _frankfurter(data, today):
    result = json.loads(data, parse_float=Decimal)
    if result["base"] != "MYR" or type(result["amount"]) not in (int, Decimal) or result["amount"] != 1:
        raise ValueError("Unexpected Frankfurter base")
    return _quote(result["date"], Decimal(str(result["rates"]["CNY"])), "Frankfurter", today)


def _read_rate(today):
    doc = repo.system_get(_CACHE) or {}
    try:
        quote = _quote(doc["date"], Decimal(str(doc["rate"])), doc["source"], today)
        fetched = datetime.fromisoformat(doc["fetched_at"])
        if fetched.tzinfo is None:
            raise ValueError("Missing timestamp timezone")
        return quote, fetched
    except (ValueError, ArithmeticError, TypeError, KeyError, OverflowError):
        return None, None


def current_rate() -> dict | None:
    """Return CNY per MYR, falling back only to a recent, validated fixing."""
    now = _now()
    latest, fetched = _read_rate(now.date())
    if latest and timedelta(0) <= now - fetched < _REFRESH:
        return latest

    # Other checkouts can use the previous rate while one thread refreshes.
    if latest:
        latest["stale"] = True
    if not _fetch_lock.acquire(blocking=False):
        return latest
    try:
        retry = repo.system_get(_RETRY) or {}
        try:
            failed = datetime.fromisoformat(retry["failed_at"])
            if timedelta(0) <= now - failed < _BACKOFF:
                return latest
        except (TypeError, ValueError, KeyError):
            pass

        for url, parse in ((_ECB, _ecb), (_FRANKFURTER, _frankfurter)):
            try:
                response = httpx.get(url, timeout=1.5, follow_redirects=False)
                response.raise_for_status()
                quote = parse(response.content, now.date())
            except Exception as exc:
                # An upstream error or malformed feed must not break TNG checkout.
                log.warning("FX feed %s unavailable (%s)", parse.__name__, type(exc).__name__)
                continue

            if latest and latest["date"] > quote["date"]:
                continue
            # A concurrent worker may already have obtained a newer fixing.
            other, at = _read_rate(now.date())
            if other and (other["date"] > quote["date"] or
                          (other["date"] == quote["date"] and at >= now)):
                other["stale"] = not timedelta(0) <= now - at < _REFRESH
                return other
            stamp = now.isoformat()
            repo.system_set(_CACHE, {**quote, "fetched_at": stamp}, stamp)
            return quote

        # Keep failure metadata separate so a failed request never erases a rate.
        stamp = now.isoformat()
        repo.system_set(_RETRY, {"failed_at": stamp}, stamp)
        return latest
    finally:
        _fetch_lock.release()
