#!/usr/bin/env python3
"""Read-only inventory of existing CardVector R2 artwork.

No PokéWallet calls; no object downloads, writes, or image approvals.
Uses GitHub Actions R2 secrets and prints aggregate inventory only.
"""
import collections
import json
import os
from import_pokewallet_set_images import r2_client

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")

def classify_key(key):
    parts = key.strip("/").split("/")
    if parts[:3] == ["archive", "Pokemon TCG", "Pokemon TCG"]:
        return ("legacy-english", parts[3] if len(parts) > 3 else "(root)")
    if parts[:2] == ["Pokemon TCG", "Pokemon TCG"]:
        return ("legacy-english", parts[2] if len(parts) > 2 else "(root)")
    if parts[:1] == ["archive"] and len(parts)>2:
        return ("archive/" + parts[1], parts[2])
    if len(parts)>1:
        return ("other", parts[0])
    return ("other", "(root)")

def main():
    for name in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        if not os.environ.get(name):
            raise SystemExit("Missing R2 read credentials: " + name)
    client = r2_client()
    bucket = os.environ["R2_BUCKET"]
    total = 0
    images = 0
    groups = collections.Counter()
    examples = {}
    pages = 0
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, PaginationConfig={"PageSize": 1000}):
        pages += 1
        for obj in page.get("Contents", []):
            key = obj["Key"]
            total += 1
            if not key.lower().endswith(IMAGE_EXT):
                continue
            images += 1
            category, folder = classify_key(key)
            groups[(category,folder)] += 1
            examples.setdefault((category,folder),key)
    summary=collections.Counter()
    for (category, folder), count in groups.items():
        summary[category]+=count
    print(json.dumps({"status":"inventory_complete","r2_objects":total,
                      "image_objects":images,"pages":pages,
                      "image_groups":len(groups),
                      "images_by_source":dict(summary)},sort_keys=True),flush=True)
    for (category,folder),count in sorted(groups.items(),key=lambda x:(-x[1],x[0])):
        print(json.dumps({"source":category,"folder":folder,"image_objects":count},
                         sort_keys=True),flush=True)

if __name__=="__main__":
    main()
