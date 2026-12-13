"""Build a durable, quota-conscious reconciliation queue from the actual catalog.

Only PostgREST reads are used for discovery; they do not spend PokéWallet quota.
A set without new unique records is backed off for 3 days after a full retry.
"""
from datetime import date, timedelta
import urllib.parse

PAGE_LIMIT = 1000
RETRY_COOLDOWN_DAYS = 3


def catalog_counts(fetch_page):
    """Walk the full catalog, not PostgREST's default first 1,000 results."""
    counts = {}
    offset = 0
    while True:
        rows = fetch_page(offset, PAGE_LIMIT)
        if not isinstance(rows, list) or len(rows) > PAGE_LIMIT:
            raise RuntimeError("Unexpected catalog page during reconciliation")
        for row in rows:
            key = str(row.get("set_id") or "")
            if key:
                counts[key] = counts.get(key, 0) + 1
        if len(rows) < PAGE_LIMIT:
            return counts
        offset += len(rows)


def physical_card_count(item, excluded):
    count=item.get("card_count")
    if not isinstance(count,int):
        return None
    return max(0,count-int(excluded.get(str(item.get("set_id")),0)))


def build_queue(state, counts, day, reset_retries=False):
    """Reconcile provider printing counts against unique catalog rows.

    Preserve retry state/cursors across scans. Do not queue zero-count sets,
    unknown languages, energy sets, or separately deferred 404 endpoints.
    """
    previous = {} if reset_retries else (state.get("repair_sets") or {})
    deferred = state.get("deferred_sets") or {}
    pending = {}
    gaps = 0
    for index, item in enumerate(state.get("sets") or []):
        key = str(item.get("set_id") or "")
        language = item.get("language")
        expected = physical_card_count(item,state.get("code_card_counts") or {})
        if (language not in ("eng", "jap") or
                "energies" in str(item.get("name") or "").lower() or
                key in deferred or not isinstance(expected, int) or expected <= 0):
            continue
        stored = counts.get(key, 0)
        if stored >= expected:
            continue
        gaps += expected - stored
        old = previous.get(key) or {}
        cursor = dict(old)
        cursor["set_index"] = index
        cursor["stored_at_scan"] = stored
        cursor["expected_at_scan"] = expected
        cursor.setdefault("next_page", 1)
        cursor.setdefault("next_offset", 0)
        # After an unproductive completed retry, only reattempt every few days.
        if old.get("last_attempt_day") and old.get("last_attempt_count") == stored:
            last = date.fromisoformat(old["last_attempt_day"])
            if date.fromisoformat(day) - last < timedelta(days=RETRY_COOLDOWN_DAYS):
                cursor["next_attempt_day"] = (last + timedelta(days=RETRY_COOLDOWN_DAYS)).isoformat()
            else:
                cursor["next_attempt_day"] = day
        else:
            cursor["next_attempt_day"] = day
        pending[key] = cursor
    state["repair_sets"] = pending
    state["reconcile_scan_day"] = day
    state["reconcile_missing_records"] = gaps
    state["finished"] = False if pending or deferred else bool(state.get("sets")) and state.get("next_set", 0) >= len(state["sets"])
    return {"sets_incomplete": len(pending), "missing_printings": gaps}

# Confirmed in a live provider sample: these set pages include unnumbered
# card records that the previous normalization skipped.
CONFIRMED_UNNUMBERED_SET_IDS = frozenset(("23721", "23973", "23729", "23330"))


def prioritized_repair_key(repairs, day):
    """Return one eligible set ID, preferring proven unnumbered-card gaps.

    A retry only starts when its checkpoint/cooldown permits it; the function
    does not move or reset any in-progress cursor.
    """
    eligible = [(key, row) for key, row in repairs.items()
                if row.get("last_attempt_day") != day
                and row.get("next_attempt_day", day) <= day]
    if not eligible:
        return None
    def rank(entry):
        key, row = entry
        stored = int(row.get("stored_at_scan") or 0)
        expected = int(row.get("expected_at_scan") or 0)
        return (0 if key in CONFIRMED_UNNUMBERED_SET_IDS else 1,
                0 if stored == 0 else 1,
                -(expected - stored), key)
    return min(eligible, key=rank)[0]
