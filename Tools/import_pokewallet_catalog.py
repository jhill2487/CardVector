#!/usr/bin/env python3
"""Incrementally import authorized PokéWallet set cards without touching live search.

Uses documented /sets and /sets/:set_id?page=N&limit=200 endpoints.
A checkpoint is written after each successful page; rerun to resume.
The API key is read only from the POKEWALLET_API_KEY environment variable.
"""
import argparse
import json
import os
import re
import time
from datetime import datetime
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://api.pokewallet.io"
PAGE_SIZE = 200
CODE_CARD_NAME = re.compile(r"^\s*(?:(?:online|digital)\s+)?code[\s-]*card(?:[\s\W]|$)", re.I)


def is_code_card_name(name):
    return bool(CODE_CARD_NAME.match(str(name or "")))


def is_code_card_row(row):
    info = row.get("card_info") if isinstance(row, dict) else None
    return isinstance(info,dict) and any(is_code_card_name(info.get(k)) for k in ("clean_name","name"))

def save_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)

def request_json(path, secret, timeout=25):
    request = urllib.request.Request(BASE + path, headers={
        "X-API-Key": secret, "Accept": "application/json",
        "User-Agent": "CardVector-Admin-Catalog-Reconciliation/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as res:
            payload = json.load(res)
    except urllib.error.HTTPError as error:
        if error.code == 429:
            raise RuntimeError("PokéWallet rate limit reached. Resume after quota resets.") from None
        raise RuntimeError("PokéWallet HTTP " + str(error.code) + "; checkpoint preserved.") from None
    if not isinstance(payload, dict) or payload.get("success") is False:
        raise RuntimeError("Unexpected PokéWallet API response; checkpoint preserved.")
    return payload

def initial_state():
    return {"version": 1, "sets": [], "next_set": 0, "next_page": 1, "cards": [],
            "request_count_total": 0, "finished": False}

def order_sets_newest_first(sets):
    """Prefer supplied ISO release dates, then dated set names, then provider order.

    Unknown-date sets are not assigned speculative release dates. Preserve the
    provider directory's ordering among these sets. This runs only when the
    initial directory is loaded; resuming a checkpoint never reshuffles it.
    """
    def release_key(item):
        date = str(item.get("release_date") or "")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            return (2, date, -item["source_position"])
        try:
            cleaned=re.sub(r"(?<=\d)(?:st|nd|rd|th)\b","",date)
            parsed=datetime.strptime(cleaned,"%d %B, %Y")
            return (2,parsed.strftime("%Y-%m-%d"),-item["source_position"])
        except ValueError:
            pass
        year = re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", item["name"])
        if year:
            return (1, year.group(0), -item["source_position"])
        return (0, "", -item["source_position"])
    return sorted(sets, key=release_key, reverse=True)


def normalize_card(row, set_row):
    if not isinstance(row, dict):
        return None
    info = row.get("card_info") or {}
    if not isinstance(info, dict) or info.get("product_type") == "sealed":
        return None
    if is_code_card_row(row):
        return None
    name = info.get("clean_name") or info.get("name")
    identity = str(row.get("id") or "").strip()
    # Many legitimate historical printings are unnumbered. Store NULL instead
    # of inventing a number, while keeping the provider ID as the stable key.
    number = info.get("card_number")
    number = str(number).strip() if number is not None else None
    if not name or not identity:
        return None
    return {"id": identity, "card_info": {
        "name": str(name), "set_name": str(set_row["name"]),
        "set_id": str(set_row["set_id"]), "card_number": number or None,
        "variants": info.get("variants") if isinstance(info.get("variants"), list) else []
    }}

def run_batch(state, api, save, budget=50, interval=40, sleep=time.sleep):
    """Run at most budget API requests, including set discovery. Always checkpoint."""
    calls = 0
    last_call = None
    def get(path):
        nonlocal calls, last_call
        if last_call is not None:
            delay = interval - (time.monotonic() - last_call)
            if delay > 0:
                sleep(delay)
        response = api(path)
        last_call = time.monotonic()
        calls += 1
        state["request_count_total"] += 1
        return response

    if not state["sets"] and calls < budget:
        payload = get("/sets")
        sets = payload.get("data")
        if not isinstance(sets, list) or not sets:
            raise RuntimeError("PokéWallet set directory unavailable; checkpoint preserved.")
        state["sets"] = order_sets_newest_first([
            {"set_id": str(s["set_id"]), "name": str(s["name"]),
             "card_count": int(s.get("card_count") or 0), "sealed_count": int(s.get("sealed_count") or 0),
             "release_date": str(s.get("release_date") or s.get("releaseDate") or ""),
             "source_position": i}
            for i, s in enumerate(sets)
            if isinstance(s, dict) and s.get("set_id") is not None and s.get("name")
        ])
        save(state)
    while calls < budget and state["next_set"] < len(state["sets"]):
        current = state["sets"][state["next_set"]]
        page = state["next_page"]
        set_id = urllib.parse.quote(current["set_id"], safe="")
        payload = get("/sets/" + set_id + "?page=" + str(page) + "&limit=" + str(PAGE_SIZE))
        items = payload.get("cards")
        metadata = payload.get("set")
        if not isinstance(items, list) or not isinstance(metadata, dict):
            raise RuntimeError("Unexpected set page schema; checkpoint preserved.")
        if str(metadata.get("set_id")) != current["set_id"]:
            raise RuntimeError("Set ID mismatch; refusing cross-set card mapping.")
        total = int(metadata.get("total_cards") or 0)
        if total and (page-1)*PAGE_SIZE < total and not items:
            raise RuntimeError("Unexpected empty page within a nonempty set.")
        state["cards"].extend(card for item in items if (card := normalize_card(item, current)))
        more = page * PAGE_SIZE < total if total else len(items) == PAGE_SIZE
        if more:
            state["next_page"] = page + 1
        else:
            state["next_set"] += 1
            state["next_page"] = 1
        save(state)
    state["finished"] = bool(state["sets"] and state["next_set"] >= len(state["sets"]))
    save(state)
    return {"requests_this_run": calls, "sets_complete": state["next_set"],
            "sets_total": len(state["sets"]), "card_records": len(state["cards"]),
            "finished": state["finished"]}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--catalog-output", type=Path, required=True)
    parser.add_argument("--max-requests", type=int, default=50)
    parser.add_argument("--interval-seconds", type=float, default=40)
    args = parser.parse_args()
    if not 1 <= args.max_requests <= 80 or args.interval_seconds < 36:
        parser.error("Use 1–80 calls/run with at least 36 seconds between requests on the free tier.")
    secret = os.environ.get("POKEWALLET_API_KEY", "").strip()
    if not secret:
        parser.error("POKEWALLET_API_KEY must be configured as a secret environment variable.")
    state = json.loads(args.state.read_text(encoding="utf-8")) if args.state.exists() else initial_state()
    try:
        summary = run_batch(state, lambda p: request_json(p, secret),
                            lambda s: save_atomic(args.state, s),
                            budget=args.max_requests, interval=args.interval_seconds)
    finally:
        save_atomic(args.state, state)
        # Export only minimal identification metadata, never price history or API secrets.
        save_atomic(args.catalog_output, {"cards": state["cards"]})
    # Publish only aggregate checkpoints; credentials remain in the trusted
    # importer environment. The local checkpoint is always saved first.
    if os.environ.get("SUPABASE_SERVICE_ROLE_KEY"):
        from publish_import_progress import make_record, publish
        publish(make_record(state))
    print(json.dumps(summary))

if __name__ == "__main__":
    main()
