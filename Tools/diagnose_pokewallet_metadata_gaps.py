#!/usr/bin/env python3
"""Diagnostic-only probe for known PokéWallet metadata gaps.

Runs only in GitHub Actions with existing server-side secrets. Never writes card
records or raw API responses. Reserves all requests in the shared quota ledger.
"""
import json
import os
import sys
from collections import Counter

from pokewallet_api_budget import reserve, metadata_allowance, hourly_remaining
from run_daily_pokewallet_import import api_json, PW_URL, PAGE_SIZE
from import_pokewallet_catalog import normalize_card

# Mix zero-coverage English/Japanese sets with a partly covered set.
PROBES = (
    ("23721", "Expansion Pack", "jap", 102),
    ("23973", "DP1: Space-Time Creation", "jap", 121),
    ("23330", "My First Battle", "eng", 40),
    ("23729", "Darkness, and to Light...", "jap", 113),
    ("1863", "SM Base Set", "eng", 172),
)


def classify(items, set_info):
    """Report counts, not private raw provider payloads."""
    results = Counter()
    seen = set()
    for card in items:
        results["raw"] += 1
        if not isinstance(card, dict):
            results["not_object"] += 1
            continue
        info = card.get("card_info")
        if not isinstance(info, dict):
            results["no_card_info"] += 1
            continue
        if info.get("product_type") == "sealed":
            results["sealed"] += 1
            continue
        if not (info.get("clean_name") or info.get("name")):
            results["missing_name"] += 1
            continue
        if not info.get("card_number"):
            results["missing_number"] += 1
            continue
        if not card.get("id"):
            results["missing_id"] += 1
            continue
        normalized = normalize_card(card, set_info)
        if normalized is None:
            results["normalization_other"] += 1
            continue
        identifier = str(normalized["id"])
        if identifier in seen:
            results["duplicate_id_in_page"] += 1
        else:
            seen.add(identifier)
            results["valid_unique_on_page"] += 1
    return {key: results[key] for key in (
        "raw", "valid_unique_on_page", "missing_name", "missing_number",
        "missing_id", "no_card_info", "sealed", "not_object",
        "normalization_other", "duplicate_id_in_page",
    )}


def main():
    key = os.environ.get("POKEWALLET_API_KEY")
    secret = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not key or not secret:
        raise SystemExit("Required server-side diagnostic secrets unavailable")
    headers = {"apikey": secret, "Authorization": "Bearer " + secret,
               "Content-Type": "application/json"}
    available = min(metadata_allowance(headers, metadata_only=True),
                    hourly_remaining(headers))
    if available < len(PROBES):
        print(json.dumps({"status": "skipped", "reason": "insufficient_shared_hourly_quota",
                          "requests_needed": len(PROBES), "requests_available": available}))
        return
    for set_id, name, language, expected in PROBES:
        allowed = reserve(headers, "metadata")
        if not allowed["allowed"]:
            print(json.dumps({"status": "stopped", "reason": "shared_quota_exhausted"}))
            break
        set_info = {"set_id": set_id, "name": name, "language": language}
        try:
            data = api_json(
                PW_URL + "/sets/" + set_id + "?page=1&limit=" + str(PAGE_SIZE),
                headers={"X-API-Key": key, "User-Agent": "CardVector-Metadata-Gap-Probe/1.0"}
            )
            raw = data.get("cards")
            metadata = data.get("set") or {}
            if not isinstance(raw, list):
                print(json.dumps({"set_id": set_id, "language": language,
                                  "expected": expected, "error": "cards_not_list"}))
                continue
            result = classify(raw, set_info)
            print(json.dumps({"set_id": set_id, "language": language,
                              "expected": expected,
                              "provider_total_cards": metadata.get("total_cards"),
                              "provider_card_count": metadata.get("card_count"),
                              "provider_page_language": metadata.get("language"),
                              "page_size": len(raw), "classification": result},
                             sort_keys=True))
        except Exception as exc:
            print(json.dumps({"set_id": set_id, "error_type": type(exc).__name__,
                              "error": str(exc)[:120]}))
    print(json.dumps({"status": "diagnostic_completed", "cards_written": 0}))


if __name__ == "__main__":
    main()
