#!/usr/bin/env python3
"""Conservative, read-only R2 -> PokéWallet raw-card artwork match estimator.

Never changes catalog/reviews or fetches PokéWallet images. Metadata is read
from Supabase; object *keys* are listed from R2. Existing approvals protected.
"""
import collections
import json
import os
import re
import unicodedata
import urllib.parse

from import_pokewallet_set_images import r2_client
from run_daily_pokewallet_import import Store, api_json, SUPABASE_URL

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
KNOWN_FOLDERS = {
    "23537": ("stellar-crown", "sv7"),
    "24073": ("journey-together", "sv9"),
    "23821": ("prismatic-evolutions", "sv8-5"),
    "23353": ("paldean-fates", "sv4-5"),
    "24541": ("ascended-heroes", "me2-5"),
    "24326": ("white-flare", "rsv10-5"),
    "24325": ("black-bolt", "zsv10-5"),
    "24380": ("mega-evolution", "me1"),
    "24587": ("perfect-order", "me3"),
}
# A modern base image cannot establish a distinct special printing.
SPECIAL = re.compile(
    r"\b(staff|prerelease|pre release|pokemon center|pok[eé]mon center|"
    r"reverse holo|master ball|pok[eé] ball|1st edition|first edition|"
    r"shadowless|cosmos holo|cosmo holo|stamped|stamp|"
    r"gold bordered|general mills|build a bear|toys r us|"
    r"non holo|nonholo|holo variant|galaxy holo)\b", re.I)
# R2 mixes modern filenames, legacy pkmncards-style files, and promo keys.
IMAGE_SUFFIX = re.compile(r"\.(?:jpg|jpeg|png|webp)$", re.I)
PRINT_ID = re.compile(r"_([0-9a-f]{16})\.(?:jpg|jpeg|png|webp)$", re.I)

def parse_standard_filename(filename):
    """Return (provider_set_code, collector_number, card_name_if_embedded)."""
    stem=IMAGE_SUFFIX.sub("",filename)
    m=re.fullmatch(r"([a-z0-9-]+)_en_([a-z0-9-]+)(?:_std)?",stem,re.I)
    if m:
        return m.group(1).lower(),canon_number(m.group(2)),None
    m=re.fullmatch(r"en_US-([a-z0-9_]+)-([a-z0-9]+)-(.+)",stem,re.I)
    if m:
        return m.group(1).lower(),canon_number(m.group(2)),slug(m.group(3))
    m=re.fullmatch(r"(.+)-base-set-bs-(\d+)",stem,re.I)
    if m:
        return "bs",canon_number(m.group(2)),slug(m.group(1))
    # Additional historic two-to-six letter expansion codes, e.g. jungle-ju.
    m=re.fullmatch(r"(.+)-([a-z]{2,6})-(\d+)",stem,re.I)
    if m:
        return m.group(2).lower(),canon_number(m.group(3)),slug(m.group(1))
    return None

def slug(s):
    s=unicodedata.normalize("NFKD", str(s or ""))
    s="".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+","-",s.lower()).strip("-")

def set_slugs(name):
    name=str(name or "")
    # Strip series prefix but do not conflate similarly named releases.
    tail=name.split(":",1)[-1].strip() if ":" in name else name
    results={slug(tail),slug(name)}
    # PokéWallet prefixes many Sun & Moon entries with "SM - ".
    no_era=re.sub(r"^(?:SM|SWSH|SV|XY)\s*-\s*","",name,flags=re.I)
    results.add(slug(no_era))
    return results

def canon_number(s):
    s=str(s or "").split("/")[0].strip().lower()
    if not s:return ""
    m=re.fullmatch(r"([a-z]*)(0*)(\d+)",s)
    return (m.group(1)+str(int(m.group(3)))) if m else re.sub(r"\s+","",s)

def catalog(store):
    rows=[]
    offset=0
    while True:
        q=urllib.parse.urlencode({
            "select":"provider_id,set_id,set_name,card_name,card_number,image_status,image_path",
            "order":"provider_id.asc","limit":"1000","offset":str(offset)})
        page=api_json(SUPABASE_URL+"cv_admin_pokewallet_catalog?"+q,
                      headers=store.headers)
        rows.extend(page)
        if len(page)<1000:break
        offset+=len(page)
    return rows

def set_languages(store):
    q=urllib.parse.urlencode({"select":"set_id,language","limit":"1000"})
    rows=api_json(SUPABASE_URL+"cv_admin_set_languages?"+q,headers=store.headers)
    return {row["set_id"]:row["language"] for row in rows}

def artwork_keys():
    client=r2_client()
    bucket=os.environ["R2_BUCKET"]
    image=[]
    for page in client.get_paginator("list_objects_v2").paginate(
            Bucket=bucket,PaginationConfig={"PageSize":1000}):
        for item in page.get("Contents",[]):
            key=item["Key"]
            if key.lower().endswith(IMAGE_EXT):
                image.append(key)
    return image

def folder_and_filename(key):
    rel=key[8:] if key.startswith("archive/") else key
    parts=rel.split("/")
    if len(parts)<2:return None
    if parts[:2]==["Pokemon TCG","Pokemon TCG"] and len(parts)>=4:
        return "english",parts[2],parts[-1],rel
    if parts[0]=="pokewallet" and len(parts)>=3:
        return "pokewallet",parts[1],parts[-1],rel
    if len(parts)>=3 and parts[0]==parts[1]:
        return "set-archive",parts[0],parts[-1],rel
    return None

def classify(rows,keys,languages):
    english=collections.defaultdict(list)
    direct=collections.defaultdict(list)
    evidence=collections.Counter()
    for key in keys:
        parsed=folder_and_filename(key)
        if not parsed:continue
        source,folder,filename,rel=parsed
        if source=="pokewallet":
            m=PRINT_ID.search(filename)
            if m:direct[m.group(1).lower()].append((folder,rel))
        parsed_filename=parse_standard_filename(filename)
        if parsed_filename and source in ("english","set-archive"):
            code,number,embedded_name=parsed_filename
            english[slug(folder)].append((code,number,embedded_name,rel))
        evidence[source]+=1
    by_set=collections.defaultdict(list)
    for card in rows:by_set[card["set_id"]].append(card)
    slug_sets=collections.defaultdict(set)
    for setid,cards in by_set.items():
        for name in set_slugs(cards[0]["set_name"]):
            if name:slug_sets[name].add(setid)
    status=collections.Counter()
    examples=collections.defaultdict(list)
    per_set=collections.defaultdict(collections.Counter)
    proposals=[]
    for setid,cards in by_set.items():
        name=cards[0]["set_name"]
        # Proven registry folder is allowed; otherwise exact unique normalized
        # folder-to-English-set name match only. Never match by Pokémon name.
        verified=KNOWN_FOLDERS.get(setid)
        if verified:
            folder,required_code=verified
            folder=slug(folder)
            method="verified-registry"
        else:
            hits=[x for x in set_slugs(name) if languages.get(setid)=="eng"
                  and x in english and len(slug_sets[x])==1]
            folder=hits[0] if len(set(hits))==1 and hits else None
            required_code=None
            method="unique-set-folder"
        folder_keys=english.get(folder,[]) if folder else []
        number_index=collections.defaultdict(list)
        for code,number,embedded_name,path in folder_keys:
            if not required_code or code==required_code:
                number_index[number].append((path,embedded_name))
        number_count=collections.Counter(canon_number(c["card_number"])
                                         for c in cards if c.get("card_number"))
        for card in cards:
            pid=card["provider_id"]
            if card.get("image_status")=="matched" or card.get("image_path"):
                kind="already-approved"
            else:
                # Exact provider ID fingerprint archived by PokéWallet is the
                # strongest signal, but still requires unambiguous identity.
                fingerprint=pid[3:19].lower() if pid.startswith("pk_") else ""
                # The first 16 hex characters are from the exact provider ID;
                # the R2 directory name is not needed to establish identity.
                exact=list(direct.get(fingerprint,[]))
                if len(exact)==1:
                    kind="provider-id-image"
                    path=exact[0][1]
                elif len(exact)>1:
                    kind="ambiguous-provider-id"
                elif not folder:
                    kind="no-verified-set-folder"
                elif not card.get("card_number"):
                    kind="unnumbered-needs-review"
                elif SPECIAL.search(card.get("card_name") or ""):
                    kind="special-printing-needs-review"
                else:
                    number=canon_number(card["card_number"])
                    raw_candidates=number_index.get(number,[])
                    candidates={path for path,embedded_name in raw_candidates
                        if not embedded_name or embedded_name==slug(card["card_name"])}
                    if len(candidates)==1 and number_count[number]==1:
                        kind="high-confidence-base-art"
                        path=next(iter(candidates))
                    elif len(candidates)>1 or number_count[number]>1:
                        kind="ambiguous-number-or-printing"
                    else:
                        kind="no-standard-art-in-folder"
                if kind in ("provider-id-image","high-confidence-base-art"):
                    proposals.append((pid,setid,card["card_name"],
                                      card["card_number"],path,kind,method))
            status[kind]+=1
            per_set[setid][kind]+=1
            if len(examples[kind])<4:
                examples[kind].append((name,card["card_name"],card["card_number"]))
    print(json.dumps({"status":"complete","total_catalog":len(rows),
        "r2_image_files":len(keys),"r2_sources":dict(evidence),
        "proposed_matches":len(proposals),"by_category":dict(status),
        "set_folders_with_std_files":len(english)},sort_keys=True),flush=True)
    for kind,items in sorted(examples.items()):
        print(json.dumps({"category":kind,"samples":items}),flush=True)
    ranked=sorted(by_set.items(),key=lambda it:-per_set[it[0]]["high-confidence-base-art"])
    for setid,counts in ranked[:20]:
        print(json.dumps({"set_id":setid,"set_name":by_set[setid][0]["set_name"],
                          "counts":dict(per_set[setid])}),flush=True)
    for folder in ("fusion-strike","base-set","evolving-skies","paldea-evolved","paradox-rift","sword-shield-promos","perfect-order","ascended-heroes"):
        samples=[k for k in keys if ("/"+folder+"/") in k][:5]
        print(json.dumps({"sample_folder":folder,"sample_paths":samples}),flush=True)
    print(json.dumps({"writes":0,"pokewallet_api_requests":0,
                      "image_downloads":0,"approved_matches_modified":0}),flush=True)
    return proposals

def main():
    for key in ("SUPABASE_SERVICE_ROLE_KEY","R2_ACCOUNT_ID",
                "R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET"):
        if not os.environ.get(key):
            raise SystemExit("Missing required audit credential: "+key)
    store=Store(os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    classify(catalog(store),artwork_keys(),set_languages(store))

if __name__=="__main__":main()
