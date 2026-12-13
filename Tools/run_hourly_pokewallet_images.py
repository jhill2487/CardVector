#!/usr/bin/env python3
"""Hourly, quota-aware PokéWallet image ingestion across all complete English catalogs.

Only images consume the precious image-request budget: metadata stays in batched
catalog imports. Approved artwork is never downloaded again. Finish one set before
proceeding to the next, retry incomplete sets on later hours, and automatically
approve fully verified sets without a human reviewer impersonation.
"""
import collections
from datetime import datetime, timedelta, timezone
import json
import os
import re
import urllib.parse

import import_pokewallet_set_images as importer
import autoapprove_pokewallet_set as approval
import pokewallet_api_budget as quota
from audit_r2_catalog_matches import (artwork_keys, folder_and_filename, parse_standard_filename,
    canon_number, set_slugs, slug, KNOWN_FOLDERS, SPECIAL, PRINT_ID)

# A runtime bound, not a quota. Every request is still reserved atomically
# against both limits. Uncharged responses can make attempts exceed 100.
MAX_ATTEMPTS_PER_RUN = 120
MISS_TABLE = "cv_admin_pokewallet_image_misses"
MISS_COOLDOWN = timedelta(days=7)


def record_image_miss(headers, provider_id, status):
    # Store only a confirmed endpoint miss, never a 429, network or decode failure.
    if status not in (404,410) or not importer.VALID_ID.fullmatch(provider_id):
        raise ValueError("Invalid PokéWallet image miss")
    retry_at=(datetime.now(timezone.utc)+MISS_COOLDOWN).isoformat()
    importer.request(importer.DB+MISS_TABLE+"?on_conflict=provider_id",
                     {**headers,"Prefer":"resolution=merge-duplicates,return=minimal"},
                     method="POST",payload={"provider_id":provider_id,
                                            "http_status":status,"retry_at":retry_at})
# Major expansions first. Keep these eligible when the main queue is clear.
LOWEST_PRIORITY_SET_IDS = frozenset({"2282", "22880"})  # World Championship Decks, Prize Pack Series
BASE_SET_ARCHIVE_FOLDERS = {
    "22873": ("scarlet-violet", "sv1"),
    "2585": ("sword-shield", "swsh1"),
}
# Here the words describe the printed card title, not a finish or stamp.
BASE_SET_LITERAL_NAMES = {
    ("22873", "185/198", "poke-ball"),
    ("2585", "176/202", "pokemon-center-lady"),
}

# Exact set-ID/folder/code pairs checked against the R2 inventory. These
# entries also require an embedded card name; they do not grant number-only
# matching, and never authorize cross-set or special-print approval.
NAMED_ARCHIVE_FOLDERS = {
    "2545": ("sword-shield-promos", "promo_swsh"),
    "1861": ("sun-moon-promos", "promo_sm"),
    "1451": ("xy-promos", "promo_xy"),
    "1397": ("aquapolis", "aq"),
    "1372": ("skyridge", "sk"),
    "1375": ("expedition", "ex"),
    "1440": ("gym-challenge", "folder-title"),
    "1384": ("supreme-victors", "sv"),
    "1417": ("legends-awakened", "la"),
    "1406": ("platinum", "pl"),
    "1380": ("secret-wonders", "sw"),
    "1441": ("gym-heroes", "heroes"),
    "1430": ("diamond-pearl", "dp"),
    "605": ("base-set-2", "b2"),
    "1368": ("mysterious-treasures", "mt"),
    "1701": ("breakpoint", "xy9"),
    "1400": ("black-white", "bw1"),
    "1429": ("delta-species", "ds"),
    "1444": ("neo-destiny", "folder-title"),
    "1379": ("holon-phantoms", "hp"),
    "1396": ("neo-genesis", "folder-title"),
    "1391": ("arceus", "ar"),
    "1428": ("team-rocket-returns", "rr"),
    "1374": ("legendary-collection", "lc"),
    "1393": ("ruby-sapphire", "rs"),
    "1383": ("power-keepers", "pk"),
    "1410": ("emerald", "em"),
    "1369": ("stormfront", "sf"),
    "1405": ("great-encounters", "ge"),
    "1404": ("deoxys", "dx"),
    "1395": ("crystal-guardians", "cg"),
    "1411": ("dragon-frontiers", "df"),
    "1392": ("sandstorm", "ss"),
    "1390": ("majestic-dawn", "md"),
    "1378": ("legend-maker", "lm"),
    "3064": ("pokemon-go", "pgo"),
    "1416": ("hidden-legends", "hl"),
    "1373": ("team-rocket", "tr"),
    "2685": ("champions-path", "cp"),
    "2054": ("shining-legends", "sl"),
    "1434": ("neo-discovery", "folder-title"),
    "1389": ("neo-revelation", "folder-title"),
    "635": ("jungle", "ju"),
    "630": ("fossil", "fo"),
    "1407": ("black-white-promos", "promo_bw"),
    "1863": ("sun-moon", "sm1"),
    "1387": ("xy", "xy1"),
    "2209": ("forbidden-light", "sm6"),
    "1398": ("unseen-forces", "uf"),
}

LEGACY_NAMED_FOLDER_CODES = dict(NAMED_ARCHIVE_FOLDERS.values())


def parse_indexed_archive_filename(folder, filename):
    parsed = parse_standard_filename(filename)
    legacy_code = LEGACY_NAMED_FOLDER_CODES.get(folder)
    if not legacy_code:
        return parsed
    # Vintage exports embed the full folder name, usually followed by a
    # short legacy code. Require the exact expected folder and code text.
    suffix = folder if legacy_code == "folder-title" else folder + "-" + legacy_code
    stem = re.fullmatch(
        r"(.+)-" + re.escape(suffix) + r"-([a-z]*\d+)\.(?:jpg|jpeg|png|webp)",
        filename, re.I,
    )
    if stem:
        return legacy_code, canon_number(stem.group(2)), slug(stem.group(1))
    return parsed

REST_PAGE = 1000
# These describe artwork rarity in the catalog, not a separate same-number finish.
# Never strip a stamp, edition, or foil designation.
ARTWORK_LABEL = re.compile(
    r"-(?:alternate-full-art|alternate-art-secret|alternate-art|alt-art|full-art|secret)$"
)


def records(table, fields, headers, *, order="set_id"):
    output = []
    for offset in range(0, 100000, REST_PAGE):
        query = urllib.parse.urlencode({
            "select": fields, "order": order + ".asc",
            "limit": str(REST_PAGE), "offset": str(offset),
        })
        chunk = json.loads(importer.request(importer.DB + table + "?" + query, headers))
        if not isinstance(chunk, list):
            raise RuntimeError("Unexpected catalog response for " + table)
        output.extend(chunk)
        if len(chunk) < REST_PAGE:
            return output
    raise RuntimeError("Catalog pagination exceeded 100,000 records; aborting to avoid partial import selection")


def slug_for(name):
    """Convert a provider set name to an R2 folder without set-specific mappings."""
    normalized = re.sub(r"^[A-Za-z]{1,6}[0-9]{0,3}:\s*", "", str(name))
    slug = re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        raise ValueError("Unsafe or empty set folder name")
    return slug


def archive_name_variants(card):
    identity=slug(card["card_name"])
    number,_,denominator=str(card.get("card_number") or "").partition("/")
    digits=canon_number(number)
    # Some metadata repeats the exact collector number inside the display name.
    # Remove a trailing number only when it matches this card, plus its own
    # denominator if present. A stamp or foil label is still prohibited.
    if re.fullmatch(r"[a-z]*\d+",digits):
        token=re.sub(r"([a-z]*)(\d+)",r"\g<1>0*\2",digits)
        suffix=r"-"+token
        if denominator.isdecimal():
            suffix+=r"(?:-0*"+str(int(denominator))+r")?"
        numeric_label=re.compile(suffix+r"$")
        names={identity,numeric_label.sub("",identity)}
        names.update(ARTWORK_LABEL.sub("",name) for name in tuple(names))
        names.update(numeric_label.sub("",name) for name in tuple(names))
    else:
        names={identity,ARTWORK_LABEL.sub("",identity)}
    return {name.replace("-","") for name in names if name}


def archive_matches(cards, keys, languages):
    """Find unambiguous existing artwork paths; never approve a review."""
    direct=collections.defaultdict(list)
    indexed=collections.defaultdict(list)
    for key in set(keys):
        item=folder_and_filename(key)
        if not item or not key.startswith("archive/"):
            continue
        source,folder,filename,path=item
        if source=="pokewallet":
            m=PRINT_ID.search(filename)
            if m:
                direct[m.group(1).lower()].append(path)
        elif source in ("english","set-archive"):
            # In this verified SV1 folder, the legacy export adds "-1" to
            # some standard filenames. Do not strip suffixes across sets.
            legacy_sv1 = re.fullmatch(r"sv1_en_(\d{3})-1\.jpg", filename, re.I)
            if source == "english" and slug(folder) == "scarlet-violet" and legacy_sv1:
                parsed = ("sv1", canon_number(legacy_sv1.group(1)), None)
            else:
                if source == "english" and slug(folder) == "sword-shield":
                    # These three indexed SWSH1 keys have a legacy "-1".
                    legacy_swsh1 = re.fullmatch(
                        r"(en_US-SWSH1-(?:022-vulpix|202-team_yell_grunt|211-zacian_v))-1(\.jpg)",
                        filename, re.I,
                    )
                    if legacy_swsh1:
                        filename = "".join(legacy_swsh1.groups())
                parsed = parse_indexed_archive_filename(slug(folder), filename)
            if parsed:
                code,number,name=parsed
                indexed[slug(folder),number].append((canonical_code(code),name,path))
    groups=collections.defaultdict(list)
    folds=collections.defaultdict(set)
    owners=collections.Counter()
    for card in cards:
        groups[str(card["set_id"])].append(card)
        pid=card["provider_id"]
        if importer.VALID_ID.fullmatch(pid):
            owners[pid[3:19].lower()]+=1
    for sid, group in groups.items():
        for folder in set_slugs(group[0]["set_name"]):
            folds[folder].add(sid)
    named_groups=collections.defaultdict(set)
    for sid,group in groups.items():
        named_groups[slug(group[0]["set_name"])].add(sid)
    covered={}
    for sid,group in groups.items():
        if (languages.get(sid) or {}).get("language")!="eng":
            continue
        set_name=group[0]["set_name"]
        named_only = NAMED_ARCHIVE_FOLDERS.get(sid)
        known=BASE_SET_ARCHIVE_FOLDERS.get(sid) or KNOWN_FOLDERS.get(sid) or named_only
        folders={slug(known[0])} if known else {f for f in set_slugs(set_name) if folds[f]=={sid}}
        explicit=re.match(r"^([A-Z]{1,6}\d{1,3}(?:-[0-9]+)?):",set_name,re.I)
        codes={canonical_code(known[1])} if known else ({canonical_code(explicit.group(1))} if explicit else set())
        if not codes:
            # A previously approved card may establish the set-code/folder pair.
            for card in group:
                path=card.get("image_path") or ""
                item=folder_and_filename(path)
                if not item or item[0] not in ("english","set-archive") or slug(item[1]) not in folders:
                    continue
                parsed=parse_standard_filename(item[2])
                if (parsed and parsed[1]==canon_number(card["card_number"])
                    and (not parsed[2] or parsed[2]==slug(card["card_name"]))):
                    codes.add(canonical_code(parsed[0]))
        # Trainer Gallery is cataloged as a separate set but can live in
        # the exact parent expansion's R2 folder. Only TG-prefixed numbers
        # with an embedded card name can match through that folder.
        parent_folders=set()
        gallery=re.fullmatch(r"(.+) Trainer Gallery",set_name,re.I)
        if gallery and explicit:
            parents=named_groups[slug(gallery.group(1))]
            if len(parents)==1:
                parent_id=next(iter(parents))
                if (languages.get(parent_id) or {}).get("language")=="eng":
                    parent_folders={f for f in set_slugs(groups[parent_id][0]["set_name"])
                                    if folds[f]=={parent_id}}
        # A Shiny Vault catalog is also a separate printing series. Reuse
        # its exact parent folder only when approved parent cards establish a
        # single set code in that folder. A named SV-prefixed file is required;
        # numeric base cards and identically named cards in other sets cannot
        # establish a match.
        vault_scopes=set()
        vault=re.fullmatch(r"(.+): Shiny Vault",set_name,re.I)
        if vault:
            parents=named_groups[slug(vault.group(1))]
            if len(parents)==1:
                parent_id=next(iter(parents))
                if (languages.get(parent_id) or {}).get("language")=="eng":
                    parent=groups[parent_id]
                    allowed={f for f in set_slugs(parent[0]["set_name"]) if folds[f]=={parent_id}}
                    anchors=set()
                    for anchor in parent:
                        path=(anchor.get("image_path") or "").removeprefix("archive/")
                        number=canon_number(anchor.get("card_number"))
                        item=folder_and_filename(path)
                        if (anchor.get("image_status")!="matched" or not item
                            or item[0] not in ("english","set-archive")
                            or not re.fullmatch(r"\d+",number)):
                            continue
                        folder=slug(item[1])
                        if folder not in allowed:
                            continue
                        anchors.update((folder,code) for code,name,indexed_path
                                       in indexed.get((folder,number),[])
                                       if indexed_path==path and name
                                       and name.replace("-","") in archive_name_variants(anchor))
                    if len(anchors)==1:
                        vault_scopes=anchors
        number_counts=collections.Counter(canon_number(c.get("card_number")) for c in group
                                          if not importer.is_non_image_listing(c))
        for card in group:
            if importer.is_non_image_listing(card):
                continue
            pid=card["provider_id"]
            fp=pid[3:19].lower()
            if owners[fp]==1 and len(direct[fp])==1:
                covered[pid]=direct[fp][0]
                continue
            number=canon_number(card.get("card_number"))
            name = card.get("card_name") or ""
            literal_name = (sid, card.get("card_number"), slug(name)) in BASE_SET_LITERAL_NAMES
            if not number or number_counts[number] != 1 or (SPECIAL.search(name) and not literal_name):
                continue
            scan_folders=folders | (parent_folders if re.fullmatch(r"tg\d+",number) else set())
            scopes={(folder,next(iter(codes))) for folder in scan_folders} if len(codes)==1 else set()
            vault_scopes_for_card=vault_scopes if re.fullmatch(r"sv\d+",number) else set()
            matches={(name,path,folder) for folder,required_code in scopes | vault_scopes_for_card
                     for code,name,path in indexed.get((folder,number),[])
                     if code==required_code}
            if len(matches)==1:
                name,path,folder=next(iter(matches))
                if ((not named_only and not name and folder in folders)
                        or (name and name.replace("-","") in archive_name_variants(card))):
                    covered[pid]=path
    return covered


def archive_coverage(cards, keys, languages):
    """Keep proven existing R2 identities out of the download queue."""
    return set(archive_matches(cards, keys, languages))


def stage_archive_reviews(headers,cards,reviews,matches):
    """Insert pending reviews for unclaimed R2 keys; never change a review."""
    def normalized(path):
        return (path or "").removeprefix("archive/")
    claims=collections.defaultdict(set)
    for pid, review in reviews.items():
        if review.get("candidate_path"):
            claims[normalized(review["candidate_path"])].add(pid)
    for card in cards:
        if card.get("image_path"):
            claims[normalized(card["image_path"])].add(card["provider_id"])
    for pid,path in matches.items():
        claims[normalized(path)].add(pid)
    by_id={c["provider_id"]:c for c in cards}
    proposed=[]
    for pid,path in sorted(matches.items()):
        card=by_id[pid]
        if (pid in reviews or card.get("image_path")
            or card["image_status"] not in ("pending","missing","needs_review")
            or claims[normalized(path)]!={pid}):
            continue
        proposed.append({"provider_id":pid,"candidate_path":path,
            "review_status":"pending_review","reviewed_by":None,
            "notes":"Existing R2 archive; exact set and collector identity or unique provider image ID. Visual review required. No automatic approval."})
    staged_by_set=collections.Counter()
    write_headers={**headers,"Prefer":"resolution=ignore-duplicates,return=representation"}
    query=urllib.parse.urlencode({"on_conflict":"provider_id",
        "select":"provider_id,review_status,candidate_path"})
    for start in range(0,len(proposed),75):
        chunk=proposed[start:start+75]
        expected={row["provider_id"]:row["candidate_path"] for row in chunk}
        result=json.loads(importer.request(importer.DB+"cv_admin_image_reviews?"+query,
                                          write_headers,method="POST",payload=chunk))
        for row in result:
            pid=row["provider_id"]
            if row.get("review_status")!="pending_review" or row.get("candidate_path")!=expected.get(pid):
                raise RuntimeError("Unexpected archive staging response")
            reviews[pid]=row
            staged_by_set[str(by_id[pid]["set_id"])]+=1
    print(json.dumps({"archive_staged":sum(staged_by_set.values()),
                      "archive_staged_by_set":dict(staged_by_set)},sort_keys=True),flush=True)
    return staged_by_set


def canonical_code(code):
    return re.sub(r"^([a-z]+)0+(\d)",r"\1\2",code.lower())


def eligible_sets(headers, r2_keys=(), *, stage_archive=False, use_cooldown=False):
    miss_rows=records(MISS_TABLE,"provider_id,retry_at",headers,
                      order="provider_id") if use_cooldown else []
    now=datetime.now(timezone.utc)
    retry_at={row["provider_id"]:datetime.fromisoformat(row["retry_at"].replace("Z","+00:00"))
              for row in miss_rows}
    languages = {str(x["set_id"]): x for x in
                 records("cv_admin_set_languages",
                         "set_id,language,expected_card_count", headers)}
    cards = records("cv_admin_pokewallet_catalog",
                    "set_id,set_name,provider_id,card_name,card_number,image_status,image_path",
                    headers, order="provider_id")
    reviews = {r["provider_id"]: r for r in
               records("cv_admin_image_reviews",
                       "provider_id,review_status,candidate_path", headers,
                       order="provider_id")}
    if stage_archive:
        matches=archive_matches(cards,r2_keys,languages)
        stage_archive_reviews(headers,cards,reviews,matches)
        covered=set(matches)
    else:
        covered=archive_coverage(cards,r2_keys,languages) if r2_keys else set()
    grouped = {}
    for c in cards:
        grouped.setdefault(str(c["set_id"]), []).append(c)

    result = []
    for set_id, group in grouped.items():
        info = languages.get(set_id) or {}
        if info.get("language") != "eng":
            continue
        expected = info.get("expected_card_count")
        # Never claim a set complete while its card identities may be missing.
        if expected is None or int(expected) != len(group):
            continue
        # Keep the full catalog count check above, but exclude positively
        # identified multi-card listings from single-card image work.
        group=[c for c in group if not importer.is_non_image_listing(c)]
        if not group or not all(c.get("card_name") and c.get("card_number") for c in group):
            continue
        unstaged = importer.unprocessed_cards(group, reviews)
        covered_ids=[c['provider_id'] for c in unstaged if c['provider_id'] in covered]
        missing=[c for c in unstaged if c['provider_id'] not in covered]
        if not missing:
            continue
        cooling=[c["provider_id"] for c in missing
                 if c["provider_id"] in retry_at and retry_at[c["provider_id"]]>now]
        cooling_set=set(cooling)
        eligible=[c for c in missing if c["provider_id"] not in cooling_set]
        retry_ids=[c["provider_id"] for c in eligible if c["provider_id"] in retry_at]
        if not eligible:
            print(json.dumps({"set_id":set_id,"cooldown_deferred":len(cooling),
                              "retry_at":min(retry_at[pid] for pid in cooling).isoformat()}),flush=True)
            continue
        if any(not importer.VALID_ID.fullmatch(c["provider_id"]) for c in missing):
            print("Skipping invalid provider identity in set " + set_id, flush=True)
            continue
        partially_staged = sum(1 for c in group
            if (reviews.get(c["provider_id"]) or {}).get("review_status") == "pending_review"
            and str((reviews.get(c["provider_id"]) or {}).get("candidate_path") or "").startswith("pokewallet/"))
        ready_for_review = sum(
            bool(
                (c["image_status"] == "matched" and c.get("image_path"))
                or ((reviews.get(c["provider_id"]) or {}).get("review_status") == "pending_review"
                    and (reviews.get(c["provider_id"]) or {}).get("candidate_path"))
            )
            for c in group
        )
        # An archive object with no linked review and a rejected image are
        # not ready. Prioritize only sets this run can fully stage.
        quick_finish = (
            ready_for_review > 0
            and not cooling and 1 <= len(missing) <= 2
            and len(group) - ready_for_review == len(missing)
        )
        result.append({
            "ready_or_matched": ready_for_review, "quick_finish": quick_finish,
            "set_id": set_id, "slug": slug_for(group[0]["set_name"]),
            "count": len(group), "missing": len(eligible),
            "cooldown_ids": cooling, "retry_ids": retry_ids,
            "retry_only": len(eligible)==len(retry_ids),
            "partially_staged": partially_staged,
            "covered_ids": covered_ids,
        })
    # First close one- and two-image gaps in sets that are otherwise ready,
    # then resume partial imports and use the rest of the quota as before.
    # Explicit administrative priority applies within each tier.
    preferred = os.environ.get("CARDVECTOR_IMAGE_PRIORITY_SET", "")
    priority_ids={str(x["set_id"]) for x in
                  records("cv_admin_image_import_priority","set_id",headers)}
    result.sort(key=lambda s:(
        s["set_id"] in LOWEST_PRIORITY_SET_IDS,
        s["retry_only"],
        0 if s["set_id"] in priority_ids or (preferred and s["set_id"] == preferred) else 1,
        0 if s["quick_finish"] else 1,
        s["missing"] if s["quick_finish"] else 0,
        0 if s["partially_staged"] else 1,
        s["missing"], -s["count"], int(s["set_id"])))
    return result


def run():
    for key in ("SUPABASE_SERVICE_ROLE_KEY","POKEWALLET_API_KEY",
                "R2_ACCOUNT_ID","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET"):
        if not os.getenv(key):
            raise RuntimeError("Missing required image importer secret: " + key)
    headers = importer.db_headers()
    today=quota.current(headers) or {}
    daily_cap=1000
    remaining_daily=max(0,daily_cap-int(today.get("image_requests") or 0)-int(today.get("metadata_requests") or 0))
    budget=min(remaining_daily,quota.hourly_remaining(headers))
    print(json.dumps({"daily_room":remaining_daily,"hourly_budget":budget}),flush=True)
    # Existing archive files cost zero PokéWallet calls and should still
    # enter the review queue when an hourly or daily provider limit is reached.
    keys=artwork_keys()  # fail closed if R2 cannot be checked
    candidates=eligible_sets(headers,keys,stage_archive=True,use_cooldown=True) if budget else eligible_sets(headers,keys,stage_archive=True)
    if not budget:
        return
    print(json.dumps({"eligible_sets":len(candidates),"r2_objects_checked":len(keys),
                      "image_ready":sum(c["missing"] for c in candidates),
                      "r2_existing_excluded":sum(len(c.get("covered_ids",[])) for c in candidates)}),flush=True)
    attempted_total=0
    runs=[]
    denial=None
    receipt=None
    def reserve_image():
        nonlocal denial,receipt
        receipt=quota.reserve(headers,"image_only",daily_cap)
        if not receipt["allowed"]:
            denial=receipt.get("reason") or "shared_budget_denied"
        return receipt["allowed"]

    def observe_provider(day,hour,retry_at=None):
        return quota.report_provider(headers,receipt,day,hour,retry_at)

    r2=importer.r2_client()
    for candidate in candidates:
        tries_left=MAX_ATTEMPTS_PER_RUN-attempted_total
        if tries_left<=0:
            break
        importer.SET_ID=candidate["set_id"]
        importer.SET_SLUG=candidate["slug"]
        covered_ids=candidate.get("covered_ids",[])
        batch=importer.run(limit=min(tries_left,candidate["missing"]),delay=5.0,
                           before_request=reserve_image,after_request=observe_provider,
                           skip_provider_ids=covered_ids,
                           defer_provider_ids=candidate.get("cooldown_ids",[]),
                           retry_provider_ids=candidate.get("retry_ids",[]),
                           on_unavailable=lambda pid,status: record_image_miss(headers,pid,status))
        attempted=batch["attempted"]
        attempted_total+=attempted
        runs.append({"set_id":candidate["set_id"],"attempted":attempted,
                     "uploaded":batch["counts"]["uploaded"],
                     "remaining":batch["remaining_unstaged"]})
        if batch.get("budget_exhausted"):
            print(json.dumps({"stop_reason":denial or "shared_budget_denied"}),flush=True)
            break
        if batch["counts"].get("rate_limited"):
            print(json.dumps({"stop_reason":"provider_rate_limited"}),flush=True)
            break
        if attempted:
            day,hour=batch.get("quota_remaining_day"),batch.get("quota_remaining_hour")
            if day is None or hour is None:
                print(json.dumps({"stop_reason":"provider_headroom_unverified"}),flush=True)
                break
        if not batch["remaining_unstaged"] and not covered_ids and attempted:
            approved,status=approval.approve_set(candidate["set_id"],headers,r2,os.environ["R2_BUCKET"])
            print(json.dumps({"set_id":candidate["set_id"],"approved":approved,"status":status}),flush=True)
        if attempted and (not day or not hour):
            print(json.dumps({"stop_reason":"provider_quota_exhausted","remaining_day":day,
                              "remaining_hour":hour}),flush=True)
            break
    print(json.dumps({"runs":runs,"requests_attempted":attempted_total,
                      "uploaded":sum(r["uploaded"] for r in runs)}),flush=True)


if __name__ == "__main__":
    run()
