"""Cross-workflow PokéWallet API request ledger (server-side, UTC day).

Reservations are atomic in Supabase and are made BEFORE every provider request.
Provider rate-limit headers remain the ultimate authority. An unsuccessful
provider call still consumes a reservation because it may count against quota.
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
