#!/usr/bin/env python3
"""Read-only targeted audit: one short Prize Pack printing and three zero-count sets.

No card writes, no image calls. Every PokéWallet page reserves shared quota.
"""
import json
import os
import urllib.parse
from collections import Counter

from run_daily_pokewallet_import import Store, api_json, PW_URL, PAGE_SIZE
from import_pokewallet_catalog import normalize_card
from pokewallet_api_budget import reserve, hourly_remaining, metadata_allowance

TARGETS = [
    ("22880", "Prize Pack Series Cards", "eng"),
    ("24425", "Special Box Collections", "jap"),
    ("24468", "Triple Starter Deck Set VMAX", "jap"),
    ("24489", "Limited Collection Master Battle Set", "jap"),
]

def stored_ids(store, set_id):
    ids=set()
    offset=0
    while True:
        query=urllib.parse.urlencode({"select":"provider_id","set_id":"eq."+set_id,
                                     "order":"provider_id.asc","limit":str(1000),
                                     "offset":str(offset)})
        rows=api_json("https://iqdpfgpkagjxzedfxrvn.supabase.co/rest/v1/cv_admin_pokewallet_catalog?"+query,
                      headers=store.headers)
        ids.update(x["provider_id"] for x in rows)
        if len(rows)<1000:
            return ids
        offset+=len(rows)

def inspect(store,key,secret,set_id,name,language):
    existing=stored_ids(store,set_id)
    fetched={}
    reasons=Counter()
    total=None
    page=1
    while page<=10:
        if not reserve(store.headers,"metadata")["allowed"]:
            print(json.dumps({"set_id":set_id,"status":"quota_exhausted","pages_read":page-1}))
            return
        url=PW_URL+"/sets/"+set_id+"?page="+str(page)+"&limit="+str(PAGE_SIZE)
        try:
            payload=api_json(url,headers={"X-API-Key":key,
                                       "User-Agent":"CardVector-Catalog-Audit/1.0"})
        except Exception as exc:
            print(json.dumps({"set_id":set_id,"status":"provider_error",
                              "error_type":type(exc).__name__,
                              "error":str(exc)[:100]}))
            return
        meta=payload.get("set") or {}
        items=payload.get("cards") or []
        total=int(meta.get("total_cards") or len(items))
        for item in items:
            reasons["raw"]+=1
            info=item.get("card_info") or {}
            if info.get("product_type")=="sealed":
                reasons["sealed"]+=1
                continue
            if not (info.get("name") or info.get("clean_name")):
                reasons["missing_name"]+=1
                continue
            if not item.get("id"):
                reasons["missing_provider_id"]+=1
                continue
            result=normalize_card(item,{"name":name,"set_id":set_id,"language":language})
            if not result:
                reasons["other_rejected"]+=1
                continue
            fetched[result["id"]]=result["card_info"]
        if page*PAGE_SIZE>=total or not items:
            break
        page+=1
    missing=set(fetched)-existing
    extra=existing-set(fetched)
    print(json.dumps({"set_id":set_id,"set_name":name,"language":language,
        "provider_total":total,"pages_read":page,"stored_count":len(existing),
        "eligible_from_provider":len(fetched),"not_stored_count":len(missing),
        "stored_not_in_current_provider":len(extra),
        "reject_reasons":dict(reasons),
        "missing_sample":[{"card_name":fetched[i]["name"],
                           "card_number":fetched[i]["card_number"]}
                          for i in sorted(missing)[:8]]},sort_keys=True))

def main():
    key=os.environ["POKEWALLET_API_KEY"]
    secret=os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    store=Store(secret)
    available=min(hourly_remaining(store.headers),
                  metadata_allowance(store.headers,metadata_only=True))
    if available<12:
        print(json.dumps({"status":"skipped","hourly_or_daily_remaining":available,
                          "minimum_required":12}))
        return
    for set_id,name,language in TARGETS:
        inspect(store,key,secret,set_id,name,language)
    print(json.dumps({"status":"audit_complete","card_writes":0,"image_requests":0}))

if __name__=="__main__":
    main()
