#!/usr/bin/env python3
"""Conservative reusable PokéWallet image import into R2 review candidates.

Never approves artwork or replaces administrator-approved matches.
Prior reviewed R2 images remain valid and are excluded from future downloads.
"""
import argparse
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from import_pokewallet_catalog import is_code_card_name

SET_ID="24461"
SET_SLUG="mega-evolution-energies"
DB="https://iqdpfgpkagjxzedfxrvn.supabase.co/rest/v1/"
PW="https://api.pokewallet.io/images/"
VALID_ID=re.compile(r"^pk_[a-f0-9]{40,128}$",re.I)
SAFE_NUMBER=re.compile(r"^[A-Z0-9]+(?:[ /-][A-Z0-9]+)*$",re.I)

def image_type(data):
    if len(data)<256 or len(data)>1_000_000:
        raise ValueError("Image length out of range")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        if len(data)<24:
            raise ValueError("Incomplete PNG")
        width=int.from_bytes(data[16:20],"big")
        height=int.from_bytes(data[20:24],"big")
        if not 100<=width<=2000 or not 100<=height<=3000:
            raise ValueError("PNG dimensions out of range")
        return "png","image/png"
    if data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        return "jpg","image/jpeg"
    if data.startswith(b"RIFF") and data[8:12]==b"WEBP":
        return "webp","image/webp"
    raise ValueError("Unexpected image signature")

def request(url, headers, *, method="GET", payload=None):
    body=json.dumps(payload).encode() if payload is not None else None
    req=urllib.request.Request(url,headers=headers,method=method,data=body)
    with urllib.request.urlopen(req,timeout=35) as res:
        return res.read()

def db_headers():
    key=os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    return {"apikey":key,"Authorization":"Bearer "+key,
            "Content-Type":"application/json","User-Agent":"CardVector-Set-Images/1.0"}

def rows(headers):
    query=urllib.parse.urlencode({"set_id":"eq."+SET_ID,
        "select":"provider_id,card_name,card_number,image_status,image_path",
        "order":"card_number.asc","limit":"1000"})
    cards=json.loads(request(DB+"cv_admin_pokewallet_catalog?"+query,headers))
    # The API orders text numbers lexically (1, 10, 100, ... 2).
    # Sort in Python so small numbered cards and their special printings
    # are imported together, while preserving card identities.
    def key(card):
        label=str(card.get("card_number") or "").strip()
        match=re.fullmatch(r"([A-Za-z]*)([0-9]+)(.*)",label)
        if match:
            return (match.group(1).lower(),int(match.group(2)),match.group(3),
                    str(card.get("card_name") or "").lower(),str(card.get("provider_id") or ""))
        return (label.lower(),float("inf"),"","","")
    return sorted(cards,key=key)

def existing_reviews(headers,cards):
    # Review table holds many sets; the first 500 rows do not represent Delta Reign.
    # Query exactly this set's provider IDs in URL-safe chunks.
    reviews={}
    ids=[card["provider_id"] for card in cards]
    for i in range(0,len(ids),30):
        chunk=ids[i:i+30]
        query=urllib.parse.urlencode({"select":"provider_id,review_status,candidate_path,notes",
            "provider_id":"in.("+",".join(chunk)+")","limit":"100"})
        data=json.loads(request(DB+"cv_admin_image_reviews?"+query,headers))
        for row in data:
            if row.get("provider_id") in chunk:
                reviews[row["provider_id"]]=row
    return reviews

def rejected_legacy_stamp(card,review):
    """A prior archive image was explicitly rejected for a stamped printing.
    Preserve rejection evidence in notes; only an exact PokéWallet upload may
    enter pending review. Never replace an approved or matched record.
    """
    name=str(card.get("card_name") or "").lower()
    path=str((review or {}).get("candidate_path") or "")
    return (bool(re.search(r"(staff|pokemon center exclusive|pokémon center exclusive|stamped)$",name))
            and (review or {}).get("review_status")=="rejected"
            and path.startswith("Pokemon TCG/"))

def is_multi_card_listing(card):
    """A V-UNION set-of-four listing is not one physical card image."""
    return bool(re.search(r"\bV[ -]+UNION\b.*\bSet of 4\s*$",
                          str(card.get("card_name") or ""), re.I))


def is_non_image_listing(card):
    return is_multi_card_listing(card) or is_code_card_name(card.get("card_name"))


def unprocessed_cards(cards,reviews):
    remaining=[]
    for card in cards:
        if is_non_image_listing(card):
            continue
        review=reviews.get(card["provider_id"])
        # Respect all administrator-approved matches regardless of image source.
        if card["image_status"]=="matched" or card.get("image_path") or (review and review.get("review_status")=="approved"):
            continue
        if not review or (review.get("review_status")=="pending_review" and not review.get("candidate_path")) or rejected_legacy_stamp(card,review):
            remaining.append(card)
    return remaining

def path_for(card,ext):
    pid=card["provider_id"]
    number=card["card_number"]
    if not isinstance(pid,str) or not VALID_ID.fullmatch(pid) or not isinstance(number,str):
        raise ValueError("Unexpected card identity")
    # These are printed collector numbers, not filename punctuation. Accept
    # only the two known Unseen Forces Unown forms and keep their keys distinct.
    unown_tokens={"!/28":"exclamation-28","?/28":"question-28"}
    if (SET_ID=="1398" and number in unown_tokens
            and str(card.get("card_name","")).strip().casefold() in {"unown","unown holo rare"}):
        safe_number=unown_tokens[number]
    elif 1<=len(number)<=40 and SAFE_NUMBER.fullmatch(number):
        safe_number=re.sub(r"[ /-]+","-",number).lower()
    else:
        raise ValueError("Unexpected card identity")
    # Pokémon promo numbers may be 'SVP 175', 'SVP193', or 'TG01/TG30'.
    # Preserve the original number in the catalog; normalize only the R2 key.
    return "pokewallet/"+SET_SLUG+"/"+safe_number+"_"+pid[3:19]+"."+ext

def r2_client():
    import boto3
    from botocore.config import Config
    account=os.environ["R2_ACCOUNT_ID"]
    return boto3.client("s3",endpoint_url="https://"+account+".r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",config=Config(signature_version="s3v4",retries={"max_attempts":3}))

def run(limit=1,delay=5.0,provider_id=None,before_request=None,*,require_staff=True,skip_provider_ids=(),
        after_request=None,defer_provider_ids=(),retry_provider_ids=(),on_unavailable=None):
    from pokewallet_api_budget import provider_remaining,provider_retry_time
    if not 1<=limit<=250: raise ValueError("Limit must be between 1 and 250")
    if not 0<=delay<=120: raise ValueError("Invalid delay")
    for key in ("SUPABASE_SERVICE_ROLE_KEY","POKEWALLET_API_KEY",
                "R2_ACCOUNT_ID","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET"):
        if not os.getenv(key):
            raise RuntimeError("Missing required secret: "+key)
    headers=db_headers()
    cards=rows(headers)
    if not cards or len(cards)>1000 or any(c["image_status"] not in
        ("pending","missing","needs_review","matched") for c in cards):
        raise RuntimeError("Set catalog missing or unexpectedly changed; no imports made")
    cards=[c for c in cards if not is_non_image_listing(c)]
    reviews=existing_reviews(headers,cards)
    skip_ids=set(skip_provider_ids)
    remaining=[c for c in unprocessed_cards(cards,reviews) if c["provider_id"] not in skip_ids]
    complete_queue=remaining
    deferred_ids=set(defer_provider_ids)
    retry_ids=set(retry_provider_ids)
    remaining=sorted((c for c in remaining if c["provider_id"] not in deferred_ids),
                     key=lambda c: c["provider_id"] in retry_ids)
    if provider_id:
        selected=[c for c in cards if c["provider_id"]==provider_id]
        if len(selected)!=1 or (require_staff and "staff" not in selected[0]["card_name"].lower()):
            raise RuntimeError("Selected provider ID does not identify an eligible card in this set")
        if selected[0] not in remaining:
            raise RuntimeError("Selected card already has an image, review decision, or active cooldown")
        remaining=selected
    cooldown_count=sum(c["provider_id"] in deferred_ids for c in complete_queue)
    print("Set "+SET_ID+" image staging: "+str(len(cards)-len(complete_queue))+
          " existing reviews/matches, "+str(len(complete_queue))+" unstaged, "+
          str(cooldown_count)+" on cooldown")
    if not remaining:
        summary={"set_id":SET_ID,"attempted":0,"remaining_unstaged":len(complete_queue),
                 "quota_remaining_day":None,"quota_remaining_hour":None,
                 "counts":{"uploaded":0},"status":"cooldown" if cooldown_count else "already-staged"}
        print(json.dumps(summary,sort_keys=True))
        return summary
    # Validate the bucket/endpoint before any extra PokéWallet image requests.
    # Report only status codes; never print credential values or bucket names.
    bucket=os.environ["R2_BUCKET"]
    if bucket!=bucket.strip() or "/" in bucket or "://" in bucket or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]",bucket):
        raise RuntimeError("R2_BUCKET must be the exact R2 bucket name (no URL, path or whitespace)")
    account=os.environ["R2_ACCOUNT_ID"]
    if account!=account.strip() or not re.fullmatch(r"[a-f0-9]{32}",account,re.I):
        raise RuntimeError("R2_ACCOUNT_ID must be the 32-character Cloudflare account ID")
    client=r2_client()
    try:
        # Object-scoped tokens may lack bucket metadata permissions; test object-list access instead.
        client.list_objects_v2(Bucket=bucket,Prefix="archive/pokewallet/"+SET_SLUG+"/",MaxKeys=1)
        print("R2 object-list preflight succeeded")
    except Exception as exc:
        from botocore.exceptions import ClientError
        if isinstance(exc,ClientError):
            status=exc.response.get("ResponseMetadata",{}).get("HTTPStatusCode","unknown")
            code=exc.response.get("Error",{}).get("Code","unknown")
            raise RuntimeError("R2 object-list preflight failed: HTTP "+str(status)+", code "+str(code)+
                ". Verify exact R2_BUCKET name, R2_ACCOUNT_ID, and R2 S3 API token scope.") from None
        # Expose TLS failure category without logging the endpoint/account or credentials.
        from botocore.exceptions import SSLError, EndpointConnectionError, ConnectTimeoutError
        if isinstance(exc,SSLError):
            detail=str(exc).lower()
            if "certificate_verify_failed" in detail or "certificate verify failed" in detail:
                reason="certificate verification failed"
            elif "hostname" in detail or "certificate" in detail:
                reason="TLS hostname or certificate mismatch"
            elif "eof" in detail or "handshake" in detail:
                reason="TLS handshake terminated"
            elif "wrong version number" in detail:
                reason="invalid TLS protocol response"
            else:
                reason="TLS connection failure"
            raise RuntimeError("R2 object-list preflight SSL failure: "+reason+
                ". Verify the R2_ACCOUNT_ID is the account owning the bucket and the S3 endpoint is correct.") from None
        if isinstance(exc,(EndpointConnectionError,ConnectTimeoutError)):
            raise RuntimeError("R2 object-list preflight failed to connect to the S3 endpoint") from None
        raise RuntimeError("R2 object-list preflight encountered "+type(exc).__name__) from None
    counts={"available":0,"unavailable":0,"rate_limited":0,
            "skipped":0,"uploaded":0,"errors":0,"identity_skipped":0}
    attempts=0
    budget_exhausted=False
    quota_remaining=None
    quota_hourly=None
    quota_guard=0  # No artificial reserve; respect provider's actual hourly/daily limits.
    hourly_waits=0
    probe_after_wait=False
    for card in remaining:
        if attempts>=limit: break
        if attempts>0:
            if quota_remaining is None or quota_hourly is None or quota_remaining<=quota_guard:
                print("Stopping before next request: daily quota exhausted or unverifiable",flush=True)
                break
            if quota_hourly<=quota_guard and not probe_after_wait:
                if os.getenv("CARDVECTOR_WAIT_HOURLY_RESET")=="1" and hourly_waits<2:
                    hourly_waits+=1
                    print("Hourly quota exhausted; waiting for reset before one quota-checked probe",flush=True)
                    time.sleep(3700)
                    probe_after_wait=True
                else:
                    print("Stopping before next request: hourly quota exhausted",flush=True)
                    break
        probe_after_wait=False
        pid=card["provider_id"]
        try:
            # Use the same validation as uploads and auto-approval, before
            # reserving quota or fetching anything. Only the extension comes later.
            checked_path=path_for(card,"jpg")
        except ValueError:
            counts["identity_skipped"]+=1
            print("Card image left unstaged for identity review: "+json.dumps({
                "set_id":SET_ID,"card_name":str(card.get("card_name",""))[:120],
                "card_number":str(card.get("card_number",""))[:80],
            }),flush=True)
            continue
        # Atomically reserve one of today's shared API requests first.
        # If denied, no external PokéWallet request is made.
        if attempts and delay: time.sleep(delay)
        if before_request is not None and not before_request():
            budget_exhausted=True
            print("Daily image request allocation exhausted",flush=True)
            break
        attempts+=1
        # Clear the last response before every attempt; never credit an
        # unknown network failure using the previous card's provider headers.
        quota_remaining=quota_hourly=None
        req=urllib.request.Request(PW+urllib.parse.quote(pid,safe="")+"?size=low",
            headers={"X-API-Key":os.environ["POKEWALLET_API_KEY"],
                     "User-Agent":"CardVector-Set-Images/1.0"})
        try:
            with urllib.request.urlopen(req,timeout=25) as response:
                # These headers track all API calls, unlike the catalog's daily card count.
                quota_remaining,quota_hourly=provider_remaining(response.headers)
                data=response.read(1_000_001)
            if after_request and (quota_remaining is None or not after_request(quota_remaining,quota_hourly)):
                quota_remaining=quota_hourly=None
            ext,mime=image_type(data)
            counts["available"]+=1
        except urllib.error.HTTPError as exc:
            quota_remaining,quota_hourly=provider_remaining(exc.headers)
            if exc.code==429:
                counts["rate_limited"]+=1
                if after_request:
                    after_request(quota_remaining,quota_hourly,provider_retry_time(exc.headers,quota_remaining))
                break
            if exc.code in (404,410):
                counts["unavailable"]+=1
                if after_request and (quota_remaining is None or not after_request(quota_remaining,quota_hourly)):
                    quota_remaining=quota_hourly=None
                print(json.dumps({"image_unavailable":True,"set_id":SET_ID,
                                  "provider_id":pid,"card_number":card["card_number"],
                                  "http_status":exc.code,"image_size":"low"}),flush=True)
                if on_unavailable:
                    on_unavailable(pid,exc.code)
                continue
            counts["errors"]+=1
            print("Image HTTP error for card "+card["card_number"]+": "+str(exc.code))
            quota_remaining=quota_hourly=None
            break
        except (urllib.error.URLError,TimeoutError,ValueError) as exc:
            counts["errors"]+=1
            print("Image invalid/unavailable for card "+card["card_number"]+": "+str(type(exc).__name__))
            quota_remaining=quota_hourly=None
            break
        path=checked_path.rsplit(".",1)[0]+"."+ext
        object_key="archive/"+path
        # Do not overwrite anything already in R2, including other source images.
        try:
            client.head_object(Bucket=os.environ["R2_BUCKET"],Key=object_key)
        except Exception as exc:
            from botocore.exceptions import ClientError
            if not isinstance(exc,ClientError) or exc.response.get("ResponseMetadata",{}).get("HTTPStatusCode")!=404:
                raise
            client.put_object(Bucket=os.environ["R2_BUCKET"],Key=object_key,
                Body=data,ContentType=mime,CacheControl="public, max-age=86400",
                Metadata={"source":"pokewallet","set-id":SET_ID})
        # Preserve administrator approvals; only replace an explicitly rejected legacy candidate.
        review={"provider_id":pid,"candidate_path":path,
            "review_status":"pending_review",
            "notes":"PokéWallet exact-printing image candidate. Inspect stamp and card identity before approval."}
        try:
            old_review=reviews.get(pid)
            if old_review:
                legacy=rejected_legacy_stamp(card,old_review)
                if not legacy and (old_review.get("review_status")!="pending_review" or old_review.get("candidate_path")):
                    raise RuntimeError("Review changed since preflight; refusing overwrite")
                original=old_review.get("candidate_path")
                query=urllib.parse.urlencode({"provider_id":"eq."+pid,
                    "review_status":"eq.rejected" if legacy else "eq.pending_review",
                    "candidate_path":"eq."+original if legacy else "is.null",
                    "select":"provider_id,candidate_path,review_status"})
                update={"candidate_path":path}
                if legacy:
                    note=(str(old_review.get("notes") or "")+" | Previous rejected R2 image: "+str(original)+"; exact PokéWallet replacement awaiting approval.")[:2000]
                    update.update({"review_status":"pending_review","notes":note})
                updated=json.loads(request(DB+"cv_admin_image_reviews?"+query,
                    {**headers,"Prefer":"return=representation"},
                    method="PATCH",payload=update))
                if len(updated)!=1 or updated[0].get("candidate_path")!=path:
                    raise RuntimeError("Pending image review changed concurrently; no overwrite")
            else:
                query=urllib.parse.urlencode({"on_conflict":"provider_id",
                    "select":"provider_id,candidate_path"})
                inserted=json.loads(request(DB+"cv_admin_image_reviews?"+query,
                    {**headers,"Prefer":"resolution=ignore-duplicates,return=representation"},
                    method="POST",payload=[review]))
                if len(inserted)!=1 or inserted[0].get("candidate_path")!=path:
                    raise RuntimeError("Image review created concurrently; no overwrite")
        except urllib.error.HTTPError as exc:
            counts["errors"]+=1
            print("R2 uploaded, candidate review insert failed for card "+card["card_number"]+
                  " (HTTP "+str(exc.code)+")")
            continue
        counts["uploaded"]+=1
        reviews[pid]=review
        print("Candidate ready for review: "+card["card_name"]+" "+card["card_number"])
        if quota_remaining is None or quota_hourly is None:
            print("Stopping: PokéWallet did not provide both quota headers; cannot verify safe headroom")
            break
        print("PokéWallet quota remaining: day="+str(quota_remaining)+", hour="+str(quota_hourly))
        if quota_remaining<=0:
            print("Stopping: PokéWallet daily quota exhausted")
            break
    still_unstaged=[c for c in unprocessed_cards(cards,reviews) if c['provider_id'] not in skip_ids]
    summary={"set_id":SET_ID,"attempted":attempts,
        "remaining_unstaged":len(still_unstaged),
        "next_card_number":still_unstaged[0]["card_number"] if still_unstaged else None,
        "quota_remaining_day":quota_remaining,
        "quota_remaining_hour":quota_hourly,
        "budget_exhausted":budget_exhausted,
        "counts":counts,"writes":"R2 candidate images and pending reviews; no approvals"}
    print(json.dumps(summary,sort_keys=True))
    if counts["rate_limited"]:
        print("Stopped because PokéWallet returned HTTP 429")
    if counts["errors"]:
        raise RuntimeError("One or more image imports failed; see prior safe error summaries")
    return summary

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--set-id",required=True,help="Verified PokéWallet catalog set ID")
    parser.add_argument("--slug",required=True,help="Canonical short R2 folder slug")
    parser.add_argument("--limit",type=int,default=1)
    parser.add_argument("--delay",type=float,default=5.0)
    parser.add_argument("--provider-id",default=None,help="Optional exact Staff promo ID for a single-image pilot")
    args=parser.parse_args()
    if not re.fullmatch(r"[0-9]{2,8}",args.set_id) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*",args.slug):
        parser.error("Set ID and slug must be safe, explicit values")
    SET_ID=args.set_id
    SET_SLUG=args.slug
    if args.provider_id and not VALID_ID.fullmatch(args.provider_id):
        parser.error("Invalid provider ID")
    run(args.limit,args.delay,args.provider_id)
