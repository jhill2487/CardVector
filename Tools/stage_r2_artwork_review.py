#!/usr/bin/env python3
"""Safely stage existing R2 artwork for manual CardVector Image Review.

Uses only listed, existing R2 objects and catalog data. Never approves
artwork, changes cards, imports images, or consumes PokéWallet API quota.
Runs one conservative English pilot set by default.
"""
import argparse
import collections
import json
import os
import urllib.parse

from run_daily_pokewallet_import import Store, api_json, SUPABASE_URL
from audit_r2_catalog_matches import (
    catalog, set_languages, artwork_keys, classify, parse_standard_filename,
    folder_and_filename, canon_number,
)

PILOT_SET = "23120"  # SV02 Paldea Evolved
PILOT_FOLDER = "paldea-evolved"
PILOT_CODE = "sv2"

def existing_reviews(store):
    out = {}
    offset = 0
    while True:
        q=urllib.parse.urlencode({
            "select":"provider_id,review_status,candidate_path",
            "order":"provider_id.asc","limit":"1000","offset":str(offset)})
        page=api_json(SUPABASE_URL+"cv_admin_image_reviews?"+q,headers=store.headers)
        for row in page:
            out[row["provider_id"]]=row
        if len(page)<1000:
            return out
        offset+=len(page)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--set-id",default=PILOT_SET)
    args=parser.parse_args()
    if args.set_id!=PILOT_SET:
        raise SystemExit("Only the verified Paldea Evolved pilot is enabled")
    for key in ("SUPABASE_SERVICE_ROLE_KEY","R2_ACCOUNT_ID",
                "R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET"):
        if not os.environ.get(key):
            raise SystemExit("Missing credential: "+key)
    store=Store(os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    cards=catalog(store)
    langs=set_languages(store)
    keys=artwork_keys()
    paths=set(keys)
    proposals=classify(cards,keys,langs)
    previous=existing_reviews(store)
    approved_paths={r["candidate_path"] for r in previous.values()
                    if r["review_status"]=="approved" and r.get("candidate_path")}
    pilot=[c for c in cards if c["set_id"]==PILOT_SET]
    if len(pilot)!=279 or langs.get(PILOT_SET)!="eng":
        raise RuntimeError("Pilot count/language changed, refused staging")
    pilot_proposals=[p for p in proposals if p[1]==PILOT_SET]
    if len(pilot_proposals)!=279:
        raise RuntimeError("Pilot mapping incomplete or ambiguous: "+str(len(pilot_proposals)))
    # Reruns must be idempotent: an existing pending candidate is okay only
    # when its identity/path exactly matches the freshly audited R2 object.
    if any(c.get("image_path") or c.get("image_status")=="matched" for c in pilot):
        raise RuntimeError("Pilot already has approved artwork")
    candidates=[]
    path_claims=collections.Counter(p[4] for p in pilot_proposals)
    for pid,set_id,name,number,rel_path,kind,method in pilot_proposals:
        full_key="archive/"+rel_path
        if full_key not in paths:
            raise RuntimeError("Missing R2 object for candidate")
        parsed=folder_and_filename(full_key)
        if not parsed or parsed[1]!=PILOT_FOLDER:
            raise RuntimeError("Unexpected R2 folder")
        file_parts=parse_standard_filename(parsed[2])
        if not file_parts or file_parts[0]!=PILOT_CODE:
            raise RuntimeError("Unexpected image set code")
        if file_parts[1]!=canon_number(number):
            raise RuntimeError("Collector number mismatch")
        if path_claims[rel_path]!=1 or rel_path in approved_paths:
            raise RuntimeError("Candidate image already claimed or reused")
        old=previous.get(pid)
        if old and (old["review_status"]!="pending_review" or old.get("candidate_path")!=rel_path):
            raise RuntimeError("Existing review decision differs, refused overwrite")
        if kind!="high-confidence-base-art" or method!="unique-set-folder":
            raise RuntimeError("Unexpected confidence class")
        candidates.append({
            "provider_id":pid,
            "review_status":"pending_review",
            "candidate_path":rel_path,
            "approval_method":"manual",
            "notes":"R2 English pilot; set+collector number verified, artwork/finish awaits visual approval; no API image call.",
        })
    if len(candidates)!=279 or len({c["provider_id"] for c in candidates})!=279:
        raise RuntimeError("Incomplete or duplicate staging candidates")
    new=[c for c in candidates if c["provider_id"] not in previous]
    for offset in range(0,len(new),75):
        group=new[offset:offset+75]
        headers={**store.headers,"Prefer":"resolution=ignore-duplicates,return=minimal"}
        api_json(SUPABASE_URL+"cv_admin_image_reviews?on_conflict=provider_id",
                 method="POST",body=group,headers=headers)
    # Verify through paginated reads; a 279-ID URI exceeds provider query limits.
    refreshed=existing_reviews(store)
    expected={c["provider_id"]:c["candidate_path"] for c in candidates}
    verified=[refreshed[pid] for pid in expected if pid in refreshed]
    if len(verified)!=279 or any(
            c["review_status"]!="pending_review" or
            expected.get(c["provider_id"])!=c["candidate_path"] for c in verified):
        raise RuntimeError("Persisted pilot differs from staged candidates")
    print(json.dumps({
        "status":"pilot_staged_and_verified",
        "set_id":PILOT_SET,
        "set_name":"SV02: Paldea Evolved",
        "review_queue_total":len(verified),
        "review_queue_new":len(new),
        "existing_approvals_modified":0,
        "catalog_records_modified":0,
        "pokewallet_requests":0,
        "image_downloads":0
    },sort_keys=True),flush=True)

if __name__=="__main__":
    main()
