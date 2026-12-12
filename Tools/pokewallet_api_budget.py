"""Cross-workflow PokéWallet API request ledger (server-side, UTC day).

Reservations are atomic in Supabase and are made BEFORE every provider request.
Provider headers can reconcile the latest reservation when both balances are
verified. Failed or unverified requests keep their reservation.
"""
import json
import urllib.parse
from datetime import datetime, timezone, timedelta

DB = "https://iqdpfgpkagjxzedfxrvn.supabase.co/rest/v1/"


def utc_day():
    return datetime.now(timezone.utc).date().isoformat()


def current(headers, day=None):
    from import_pokewallet_set_images import request
    day = day or utc_day()
    url = DB + "cv_admin_pokewallet_api_budget?" + urllib.parse.urlencode({
        "usage_day": "eq." + day,
        "select": "usage_day,image_requests,metadata_requests,image_cap",
    })
    entries = json.loads(request(url, headers))
    return entries[0] if entries else None


def choose_image_cap(headers, image_ready):
    """After a 900-image day, use 1,000 for images if the queue is stocked.

    Switch back to 900+metadata when fewer than 1,000 import-ready card
    images remain; this replenishes the queue for future 1,000-image days.
    """
    today = utc_day()
    previous = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    last = current(headers, previous)
    today_row = current(headers, today)
    if today_row:
        return int(today_row["image_cap"])
    if image_ready >= 1000 and last and (
        int(last.get("image_requests") or 0) >= 900
        or int(last.get("metadata_requests") or 0) > 0
    ):
        return 1000
    return 900


def reserve(headers, kind, image_cap=900, day=None):
    from import_pokewallet_set_images import request
    day = day or utc_day()
    body = {"p_kind": kind, "p_day": day, "p_image_cap": image_cap}
    result = json.loads(request(
        DB + "rpc/cv_reserve_pokewallet_api_request",
        {**headers, "Prefer": "return=representation"},
        method="POST", payload=body
    ))
    if not isinstance(result, dict) or "allowed" not in result:
        raise RuntimeError("Invalid API budget reservation response")
    return result


def metadata_allowance(headers, metadata_only=False):
    row = current(headers)
    if not row:
        # The quota reservation RPC creates today's ledger on the first call.
        # Allow a first metadata request even if no image job ran today.
        return 100 if metadata_only else 0
    if not metadata_only and int(row["image_requests"]) < int(row["image_cap"]):
        return 0
    return min(100, max(0,1000-int(row["image_requests"])-int(row["metadata_requests"])))


def hourly_remaining(headers):
    """Read this UTC hour's reserved requests before starting a batch.

    The reservation RPC remains the authoritative atomic limit; this read
    prevents redundant scheduled attempts from failing after the cap is used.
    """
    from import_pokewallet_set_images import request
    hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    url = DB + "cv_admin_pokewallet_hour_budget?" + urllib.parse.urlencode({
        "usage_hour": "eq." + hour.isoformat(),
        "select": "total_requests",
    })
    rows = json.loads(request(url, headers))
    used = int(rows[0]["total_requests"]) if rows else 0
    return max(0, 100 - used)


def provider_remaining(headers):
    """Only accept both reported balances for the configured free-tier limits."""
    if not headers:
        return None, None
    values = []
    for unit, cap in (("Day", 1000), ("Hour", 100)):
        raw = headers.get("X-RateLimit-Remaining-" + unit)
        limit = headers.get("X-RateLimit-Limit-" + unit)
        if limit is not None and limit != str(cap):
            return None, None
        if not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal() or len(raw) > 4:
            return None, None
        balance = int(raw)
        if not 0 <= balance <= cap:
            return None, None
        values.append(balance)
    day, hour = values
    if 1000-day < 100-hour:
        return None, None
    return day, hour


def provider_retry_time(headers, day, now=None):
    """Prefer Retry-After; otherwise wait at least for the next local bucket."""
    from email.utils import parsedate_to_datetime
    now = now or datetime.now(timezone.utc)
    raw = headers.get("Retry-After") if headers else None
    if raw:
        try:
            when = now + timedelta(seconds=int(raw)) if raw.isascii() and raw.isdecimal() else parsedate_to_datetime(raw)
            if when.tzinfo and when > now:
                return max(when, now + timedelta(seconds=5))
        except (TypeError, ValueError, OverflowError):
            pass
    if day == 0:
        return now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)


def report_provider(headers, reservation, day, hour, retry_at=None):
    """Use the preceding reservation receipt; the database rejects stale reports."""
    from import_pokewallet_set_images import request
    if retry_at is None:
        if day is None or hour is None or not reservation or not reservation.get("reserved_at"):
            return False
        if day == reservation.get("remaining") and hour == reservation.get("hour_remaining"):
            return True
    body = {"p_reserved_at": (reservation or {}).get("reserved_at"),
            "p_day_remaining": day, "p_hour_remaining": hour,
            "p_retry_at": retry_at.isoformat() if retry_at else None}
    result = json.loads(request(
        DB + "rpc/cv_report_pokewallet_quota",
        {**headers, "Prefer": "return=representation"}, method="POST", payload=body,
    ))
    if result.get("applied") is not True:
        return False
    if retry_at:
        print(json.dumps({"provider_retry_at":retry_at.isoformat()}),flush=True)
    else:
        print(json.dumps({"provider_quota_reconciled":True,"remaining_day":day,"remaining_hour":hour,
                          "local_reserved_day":reservation.get("remaining"),
                          "local_reserved_hour":reservation.get("hour_remaining")}),flush=True)
    return True
