#!/usr/bin/env python3
"""Stage audited R2 card artwork suggestions for manual review only.

All candidate R2 objects already exist. No image downloads, PokéWallet
provider calls, changes to approved decisions, or catalog image updates.
Run after the single-set Paldea Evolved staging pilot succeeds.
"""
import collections
import json
import os

from run_daily_pokewallet_import import Store, api_json, SUPABASE_URL
from audit_r2_catalog_matches import (
    catalog, set_languages, artwork_keys, classify,
    folder_and_filename, parse_standard_filename, canon_number, slug,
)
from stage_r2_artwork_review import existing_reviews

def main():
    for key in ("SUPABASE_SERVICE_ROLE_KEY","R2_ACCOUNT_ID",
                "R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET"):
        if not os.environ.get(key):
            raise SystemExit("Missing credential: "+key)
    store=Store(os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    cards=catalog(store)
    by_id={c["provider_id"]:c for c in cards}
    languages=set_languages(store)
    r2=artwork_keys()
    available=set(r2)
    proposals=classify(cards,r2,languages)
    reviews=existing_reviews(store)
    initial_approved={pid:(v.get("candidate_path"),v.get("review_status")) for pid,v in reviews.items()
                      if v["review_status"]=="approved"}
    existing_paths=collections.defaultdict(set)
    for pid,row in reviews.items():
        if row.get("candidate_path"):
            existing_paths[row["candidate_path"]].add(pid)
    proposed_paths=collections.defaultdict(set)
    for pid,*rest in proposals:
        proposed_paths[rest[3]].add(pid)
    skip=collections.Counter()
    to_stage=[]
    for pid,set_id,name,number,path,kind,method in proposals:
        card=by_id.get(pid)
        if not card or card["set_id"]!=set_id or card["card_number"]!=number:
            skip["catalog_mismatch"]+=1
            continue
        if card.get("image_status")=="matched" or card.get("image_path"):
            skip["already_matched"]+=1
            continue
        if pid in reviews:
            skip["existing_review"]+=1
            continue
        if "archive/"+path not in available:
            skip["missing_r2_object"]+=1
            continue
        if len(proposed_paths[path])!=1 or any(owner!=pid for owner in existing_paths[path]):
            skip["path_shared_or_claimed"]+=1
            continue
        parsed=folder_and_filename("archive/"+path)
        if not parsed or parsed[3]!=path:
            skip["bad_r2_path"]+=1
            continue
        source,folder,filename,_=parsed
        if kind=="high-confidence-base-art":
            if languages.get(set_id)!="eng":
                skip["non_english_base_art"]+=1
                continue
            info=parse_standard_filename(filename)
            if not info or canon_number(number)!=info[1]:
                skip["number_mismatch"]+=1
                continue
            if info[2] and info[2]!=slug(name):
                skip["name_mismatch"]+=1
                continue
            if source not in ("english","set-archive"):
                skip["unexpected_archive_source"]+=1
                continue
        elif kind=="provider-id-image":
            if source!="pokewallet" or pid[3:19].lower() not in filename.lower():
                skip["provider_id_mismatch"]+=1
                continue
        else:
            skip["noneligible_confidence_class"]+=1
            continue
        to_stage.append({
            "provider_id":pid,
            "candidate_path":path,
            "review_status":"pending_review",
            "approval_method":"manual",
            "notes":"Existing R2 image; "+kind+"; visual card identity and finish review required. No automatic approval."
        })
    if len(proposals)<6000 or not to_stage:
        raise RuntimeError("Suspiciously small candidate set; refused bulk staging")
    print(json.dumps({"status":"preflight_pass","audited_proposals":len(proposals),
                      "already_reviewed":skip["existing_review"],
                      "eligible_to_stage":len(to_stage),"skipped":dict(skip)},sort_keys=True),flush=True)
    # Recheck existing reviews just before insertion; no decision may be overwritten.
    latest=existing_reviews(store)
    to_stage=[c for c in to_stage if c["provider_id"] not in latest]
    headers={**store.headers,"Prefer":"resolution=ignore-duplicates,return=minimal"}
    for start in range(0,len(to_stage),75):
        group=to_stage[start:start+75]
        api_json(SUPABASE_URL+"cv_admin_image_reviews?on_conflict=provider_id",
                 method="POST",body=group,headers=headers)
        if (start//75)%15==0:
            print(json.dumps({"status":"staging","processed":min(start+75,len(to_stage)),
                              "total":len(to_stage)}),flush=True)
    final=existing_reviews(store)
    if any(final.get(pid,{}).get("review_status")!="approved" or
           final.get(pid,{}).get("candidate_path")!=v[0]
           for pid,v in initial_approved.items()):
        raise RuntimeError("Existing image approvals changed unexpectedly")
    if len([pid for pid,v in final.items() if v["review_status"]=="approved"])!=len(initial_approved):
        raise RuntimeError("Approved count changed")
    verified=sum(1 for c in to_stage if
                 final.get(c["provider_id"],{}).get("review_status")=="pending_review"
                 and final.get(c["provider_id"],{}).get("candidate_path")==c["candidate_path"])
    if verified!=len(to_stage):
        raise RuntimeError("Some newly staged image candidates failed verification")
    print(json.dumps({"status":"staged_and_verified","new_review_candidates":verified,
        "total_pending_review":sum(v["review_status"]=="pending_review" for v in final.values()),
        "approved_preserved":len(initial_approved),
        "catalog_cards_modified":0,"provider_api_requests":0,
        "r2_images_downloaded":0},sort_keys=True),flush=True)

if __name__=="__main__":
    main()
