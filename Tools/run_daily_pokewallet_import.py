#!/usr/bin/env python3
"""Quota-efficient daily PokéWallet metadata import (750 cards; ~4 page requests).

Images always have import priority. Replayed metadata pages never overwrite
existing catalog artwork or manual/automated approvals.

GitHub Actions supplies POKEWALLET_API_KEY and SUPABASE_SERVICE_ROLE_KEY.
Private catalog and progress live in Supabase, not in GitHub artifacts.
All writes are idempotent and the cursor is saved after each successful page.
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from import_pokewallet_catalog import order_sets_newest_first, normalize_card, is_code_card_row
from pokewallet_set_language import set_language
import pokewallet_api_budget as quota
from pokewallet_market_metadata import market_rows
from pokewallet_metadata_reconciliation import catalog_counts, build_queue, prioritized_repair_key, physical_card_count

SUPABASE_URL="https://iqdpfgpkagjxzedfxrvn.supabase.co/rest/v1/"
PW_URL="https://api.pokewallet.io"
JOB="pokewallet-kaggle"
DAILY_CAP=750
MANUAL_TOPUP_CAP=250
MANUAL_DAILY_CEILING=1000
PAGE_SIZE=200
REQUEST_CAP=40
INTERVAL_SECONDS=12

class ApiHTTPError(RuntimeError):
    def __init__(self,status):
        self.status=status
        super().__init__("API request failed: HTTP "+str(status))

def api_json(url, method="GET", body=None, headers=None):
    data=json.dumps(body).encode("utf-8") if body is not None else None
    request=urllib.request.Request(url,data=data,method=method,headers=headers or {})
    try:
        with urllib.request.urlopen(request,timeout=35) as response:
            body=response.read()
            return json.loads(body) if body else None
    except urllib.error.HTTPError as error:
        # Never emit request headers or API keys.
        raise ApiHTTPError(error.code) from None

class Store:
    def __init__(self,key):
        if not key: raise ValueError("Missing Supabase server credential")
        self.headers={"apikey":key,"Authorization":"Bearer "+key,
                      "Content-Type":"application/json"}
    def get(self):
        data=api_json(SUPABASE_URL+"cv_admin_pokewallet_import_state?job_key=eq."+JOB+"&select=state",
                      headers=self.headers)
        return data[0]["state"] if data else None
    def upsert(self,table,rows):
        if not rows:return
        headers={**self.headers,"Prefer":"resolution=merge-duplicates,return=minimal"}
        api_json(SUPABASE_URL+table,method="POST",body=rows,headers=headers)
    def insert_new_cards(self,rows):
        """Never overwrite reviewed images when the metadata cursor retries a page."""
        if not rows:return
        headers={**self.headers,"Prefer":"resolution=ignore-duplicates,return=minimal"}
        api_json(SUPABASE_URL+"cv_admin_pokewallet_catalog?on_conflict=provider_id",
                 method="POST",body=rows,headers=headers)
    def upsert_market(self,rows):
        if rows:
            checked_at=datetime.now(timezone.utc).isoformat()
            self.upsert("cv_admin_pokewallet_market",[
                {**r,"fetched_at":checked_at} for r in rows
            ])
    def save(self,state):
        self.upsert("cv_admin_pokewallet_import_state",[{"job_key":JOB,"state":state,
                                        "updated_at":datetime.now(timezone.utc).isoformat()}])
    def catalog_counts(self):
        def page(offset,limit):
            query=urllib.parse.urlencode({"select":"set_id","order":"provider_id.asc",
                                          "limit":str(limit),"offset":str(offset)})
            return api_json(SUPABASE_URL+"cv_admin_pokewallet_catalog?"+query,
                            headers=self.headers)
        return catalog_counts(page)
    def excluded_code_counts(self):
        query="cv_admin_set_languages?select=set_id,ignored_code_card_count&ignored_code_card_count=gt.0&limit=1000"
        rows=api_json(SUPABASE_URL+query,headers=self.headers)
        if not isinstance(rows,list) or len(rows)>=1000:
            raise RuntimeError("Could not read the complete set of excluded code-card counts")
        return {str(row["set_id"]):int(row["ignored_code_card_count"]) for row in rows}

    def publish(self,state):
        row={"job_key":JOB,
             "status":"import_complete" if state.get("finished") else "importing",
             "sets_total":len(state.get("sets") or []),
             "sets_complete":int(state.get("next_set",0))-len(state.get("deferred_sets",{}))-len(state.get("repair_sets",{})),
             "cards_imported":int(state.get("cards_imported",0)),
             "updated_at":datetime.now(timezone.utc).isoformat()}
        self.upsert("cv_admin_job_progress",[row])

def make_state():
    return {"version":2,"sets":[],"next_set":0,"next_page":1,"next_offset":0,
            "page_size":PAGE_SIZE,
            "cards_imported":0,"daily_date":"","daily_imported":0,"image_counts":{"matched":0,"needs_review":0,"missing":0},
            "finished":False}

def migrate_page_size(state):
    """Preserve the exact card offset when increasing metadata cards/page.

    Historical checkpoints use 100-card pages. Convert the absolute position
    within the current set before issuing another request; never replay a
    different card page using the old page number.
    """
    old=int(state.get("page_size") or 100)
    if old not in (100,PAGE_SIZE):
        raise RuntimeError("Unsupported historical metadata page size")
    if old==PAGE_SIZE:
        return False
    absolute=(int(state.get("next_page",1))-1)*old+int(state.get("next_offset",0))
    state["next_page"]=absolute//PAGE_SIZE+1
    state["next_offset"]=absolute%PAGE_SIZE
    state["page_size"]=PAGE_SIZE
    return True

def provider_count(value):
    """Unknown counts remain null rather than becoming false zero coverage."""
    try:
        number=int(value)
        return number if number>=0 else None
    except (TypeError,ValueError):
        return None

def provider_language(row):
    """Use the set directory language when supplied; fall back conservatively."""
    raw=str(row.get("language") or "").lower().strip()
    if raw:
        return {"jpn":"jap","ja":"jap","en":"eng"}.get(raw,raw)
    return set_language(row)

def enrich_checkpoint_sets(state,data):
    """Refresh set metadata without changing the durable set/page/offset cursor.

    Do not reorder, add, or remove sets already present in the checkpoint.
    This is a one-time metadata refresh for legacy checkpoints missing provider fields.
    """
    incoming={row["set_id"]:row for row in normalize_sets(data)}
    if not state["sets"]:
        state["sets"]=list(incoming.values())
    else:
        for old in state["sets"]:
            fresh=incoming.get(old["set_id"])
            if fresh:
                old.update({key:fresh[key] for key in
                    ("language","card_count","sealed_count","number_count")})
    state["directory_enriched"]=True

def normalize_sets(data):
    sets=data.get("data")
    if not isinstance(sets,list) or not sets:
        raise RuntimeError("Unexpected PokéWallet set directory")
    entries=[]
    for i,row in enumerate(sets):
        if not isinstance(row,dict) or not re.fullmatch(r"\d+",str(row.get("set_id",""))):
            continue
        if not row.get("name"):continue
        entries.append({"set_id":str(row["set_id"]),"name":str(row["name"]),
                        "release_date":str(row.get("release_date") or ""),
                        "source_position":i,
                        "language":provider_language(row),
                        "card_count":provider_count(row.get("card_count")),
                        "number_count":provider_count(row.get("number_count")),
                        "sealed_count":provider_count(row.get("sealed_count"))})
    if not entries:raise RuntimeError("No valid set identifiers")
    return order_sets_newest_first(entries)

def step(state,fetch,write,cap=DAILY_CAP,max_requests=REQUEST_CAP,day=None,daily_ceiling=DAILY_CAP,save_market=None):
    """Import at most cap physical card records, preserving a mid-page cursor.

    fetch(path)->decoded PokéWallet JSON; write(state, cards)->transaction-like
    durable commit: upsert records before checkpoint. Replayed pages are safe
    because each provider ID is a primary key in Supabase.
    """
    if state.get("finished"):return {"today":0,"requests":0,"finished":True}
    if migrate_page_size(state):
        # Checkpoint the migration before any requests or subsequent writes.
        write(state,[])
    day=day or datetime.now(ZoneInfo('America/New_York')).date().isoformat()
    if state.get("daily_date")!=day:
        state["daily_date"]=day
        state["daily_imported"]=0
    allowance=max(0,min(cap,daily_ceiling-int(state.get("daily_imported",0))))
    if not allowance:
        return {"today":0,"requests":0,"daily_limit_reached":True,"finished":False}
    requests=0
    today=0
    if not state["sets"] or not state.get("directory_enriched"):
        if requests>=max_requests:return {"today":today,"requests":requests,"finished":False}
        enrich_checkpoint_sets(state,fetch("/sets"))
        requests+=1
        write(state,[])
    deferred=state.setdefault("deferred_sets",{})
    while today<allowance and requests<max_requests:
        retry=state["next_set"]>=len(state["sets"])
        repair=False
        if retry:
            key=next((key for key,item in deferred.items() if item["last_404_day"]!=day),None)
            if key is not None:
                cursor=deferred[key]
            else:
                repairs=state.get("repair_sets") or {}
                key=prioritized_repair_key(repairs,day)
                if key is None:
                    break
                cursor=repairs[key]
                repair=True
            index=cursor["set_index"]
        else:
            cursor=state
            index=state["next_set"]
        current=state["sets"][index]
        key=current["set_id"]

        def advance_set():
            if repair:
                cursor["last_attempt_day"]=day
                cursor["last_attempt_count"]=cursor.get("stored_at_scan",0)
                cursor["next_page"]=1
                cursor["next_offset"]=0
            elif retry:
                del deferred[key]
            else:
                state["next_set"]+=1
                state["next_page"]=1
                state["next_offset"]=0

        if provider_language(current) not in ("eng","jap") or "energies" in current["name"].lower():
            advance_set()
            write(state,[])
            continue
        path="/sets/"+urllib.parse.quote(key,safe="")+"?page="+str(cursor["next_page"])+"&limit="+str(PAGE_SIZE)
        requests+=1
        try:
            payload=fetch(path)
        except ApiHTTPError as error:
            if error.status!=404:
                raise
            page=cursor["next_page"]
            offset=cursor["next_offset"]
            if repair:
                cursor["last_attempt_day"]=day
                cursor["last_attempt_count"]=cursor.get("stored_at_scan",0)
                cursor["next_page"]=1
                cursor["next_offset"]=0
                cursor["next_attempt_day"]=day
            else:
                if not retry:
                    advance_set()
                deferred[key]={"set_index":index,"next_page":page,"next_offset":offset,
                               "last_404_day":day}
                if (cursor.get("code_scan") or {}).get("set_id")==key:
                    deferred[key]["code_scan"]=cursor["code_scan"]
            print(json.dumps({"status":"set_deferred","set_id":key,
                              "page":page,"offset":offset,"http_status":404}))
            write(state,[])
            continue
        items=payload.get("cards")
        metadata=payload.get("set")
        if not isinstance(items,list) or not isinstance(metadata,dict):
            raise RuntimeError("Unexpected PokéWallet card page")
        if str(metadata.get("set_id"))!=current["set_id"]:
            raise RuntimeError("PokéWallet set identity changed")
        # When the set page identifies its language, do not import records
        # from a conflicting source classification.
        page_language=str(metadata.get("language") or "").strip().lower()
        if page_language and provider_language({"language":page_language})!=provider_language(current):
            raise RuntimeError("PokéWallet set language mismatch; checkpoint preserved")
        total=int(metadata.get("total_cards") or 0)
        if not items and (cursor["next_page"]-1)*PAGE_SIZE<total:
            raise RuntimeError("Unexpected empty PokéWallet page")
        offset=int(cursor.get("next_offset",0))
        if offset>len(items):raise RuntimeError("Resume offset exceeds page length")
        if cursor["next_page"]==1 and offset==0:
            cursor["code_scan"]={"set_id":key,"count":0}
        code_scan=cursor.get("code_scan") or {}
        if code_scan.get("set_id")!=key:
            code_scan=None  # Older mid-set checkpoints are not a whole-set count.
        rows=[]
        while offset<len(items) and today<allowance:
            item=items[offset]
            offset+=1
            if code_scan is not None and is_code_card_row(item):
                code_scan["count"]+=1
            card=normalize_card(item,current)
            if card and card["id"]:
                rows.append(card)
                today+=1
        if offset<len(items):
            cursor["next_offset"]=offset
        elif cursor["next_page"]*PAGE_SIZE<total or len(items)==PAGE_SIZE and not total:
            cursor["next_page"]+=1
            cursor["next_offset"]=0
        else:
            if code_scan is not None:
                state.setdefault("code_card_counts",{})[key]=code_scan["count"]
                cursor.pop("code_scan",None)
            advance_set()
        catalog_rows=[]
        for card in rows:
            info=card["card_info"]
            catalog_rows.append({
                "provider_id":card["id"],"set_id":info["set_id"],
                "set_name":info["set_name"],"card_name":info["name"],
                "card_number":info["card_number"],"variants":info["variants"],
                "image_status":"pending","image_path":None})
        # Preserve exact-printing price evidence from the same already-funded
        # set-page request. Never use market data to overwrite image approvals.
        if save_market is not None:
            save_market(market_rows(items,rows))
        state["cards_imported"]+=len(rows)
        state["daily_imported"]+=len(rows)
        write(state,catalog_rows)
    state["finished"]=state["next_set"]>=len(state["sets"]) and bool(state["sets"]) and not deferred and not state.get("repair_sets")
    write(state,[])
    return {"today":today,"requests":requests,"sets_complete":state["next_set"]-len(deferred)-len(state.get("repair_sets",{})),"sets_deferred":len(deferred),
            "sets_needing_reconciliation":len(state.get("repair_sets",{})),
            "sets_total":len(state["sets"]),"cards_imported":state["cards_imported"],"daily_imported":state["daily_imported"],
            "finished":state["finished"]}

def main():
    pw_key=os.environ.get("POKEWALLET_API_KEY","")
    db_key=os.environ.get("SUPABASE_SERVICE_ROLE_KEY","")
    if not pw_key or not db_key:
        raise SystemExit("Required GitHub Actions secrets are not configured")
    store=Store(db_key)
    allowance=min(quota.metadata_allowance(store.headers,metadata_only=True),
                  quota.hourly_remaining(store.headers))
    if allowance==0:
        print(json.dumps({"status":"quota_exhausted","metadata_requests":0,
                          "reason":"PokéWallet hourly or daily API request limit reached"}))
        return
    state=store.get() or make_state()
    if state.get("version")!=2:
        raise SystemExit("Unsupported importer checkpoint version")
    # Revisit the set directory when expanding a legacy English-only checkpoint.
    # Existing provider IDs are insert-on-conflict-ignore, preserving reviewed artwork.
    if state.get("language_scope")!="eng+jap":
        state["next_set"]=0
        state["next_page"]=1
        state["next_offset"]=0
        state["finished"]=False
        state.pop("deferred_sets",None)
        state["language_scope"]="eng+jap"
        store.save(state)
    # Scan the actual database once per UTC day after the initial set traversal.
    # This detects zero-record and partly imported sets without re-fetching all API pages.
    # Retry scheduling must use the same New York calendar day as step().
    # UTC midnight otherwise creates tomorrow's repair queue during US evening.
    scan_day=datetime.now(ZoneInfo('America/New_York')).date().isoformat()
    state["code_card_counts"]={**store.excluded_code_counts(),**state.get("code_card_counts",{})}
    repair_rules_changed=state.get("reconcile_rule_version")!=3
    if (state.get("next_set",0)>=len(state.get("sets") or []) and state.get("sets")
            and (state.get("reconcile_scan_day")!=scan_day or repair_rules_changed)):
        result=build_queue(state,store.catalog_counts(),scan_day,
                           reset_retries=repair_rules_changed)
        state["reconcile_rule_version"]=3
        store.save(state)
        store.publish(state)
        print(json.dumps({"status":"metadata_reconciliation","result":result}))
    last=[0.]
    count=[0]
    def fetch(path):
        if count[0]>0:
            remaining=INTERVAL_SECONDS-(time.monotonic()-last[0])
            if remaining>0:time.sleep(remaining)
        reservation=quota.reserve(store.headers,"metadata")
        if not reservation["allowed"]:
            raise RuntimeError("Shared PokéWallet daily quota exhausted before metadata request")
        try:
            return api_json(PW_URL+path,headers={"X-API-Key":pw_key,
                            "User-Agent":"CardVector-Daily-Importer/1.0"})
        finally:
            last[0]=time.monotonic()
            count[0]+=1
    def write(checkpoint,rows):
        store.insert_new_cards(rows)
        store.save(checkpoint)
        store.publish(checkpoint)
    # The directory refresh occurs within step(), preserving the exact
    # existing set/page/offset checkpoint. Publish provider-supplied language
    # and expected printing counts for read-only coverage comparisons.
    mode=os.environ.get('CARDVECTOR_IMPORT_MODE','scheduled')
    if mode not in ('scheduled','manual_topup'):raise SystemExit('Unsupported import mode')
    # 200 card records per provider request. Spend every remaining allocated
    # request, not an arbitrary 750-card count, while retaining the cursor.
    # Metadata expansion owns the entire available API budget. Price metadata
    # included in the set pages is stored without additional API requests.
    summary=step(state,fetch,write,cap=allowance*PAGE_SIZE,
                 daily_ceiling=100000,max_requests=allowance,
                 save_market=store.upsert_market)
    summary['mode']=mode
    summary['metadata_request_allocation']=allowance
    store.upsert("cv_admin_set_languages",[
        {"set_id":row["set_id"],"set_name":row["name"],
         "language":provider_language(row),
         "expected_card_count":physical_card_count(row,state.get("code_card_counts",{})),
         "ignored_code_card_count":state.get("code_card_counts",{}).get(row["set_id"],0)}
        for row in state.get("sets",[])
    ])
    summary["language_scope"]="English and Japanese sets; unknown languages deferred; energy-only sets excluded"
    print(json.dumps(summary,sort_keys=True))
if __name__=="__main__":
    main()
