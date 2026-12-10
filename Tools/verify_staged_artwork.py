#!/usr/bin/env python3
"""Compare staged CardVector photos with exact printing references; never writes approvals."""
import argparse
import collections
from concurrent.futures import ThreadPoolExecutor
import io
import json
import re
import subprocess
from urllib.parse import quote, urlparse

import numpy as np
from PIL import Image, ImageOps

TCG_SET = {"2754":"swsh45", "1728":"g1", "3040":"swsh10", "2409":"det1", "1426":"dv1", "3068":"swsh10tg",
           "3020":"swsh9tg", "3172":"swsh11tg", "1525":"dc1", "1919":"sm2"}
SPECIAL = re.compile(r"\b(?:staff|stamped?|pre[- ]?release|first edition|1st edition|shadowless|pokemon center|pokémon center|cosmos holo|master ball|pok[eé] ball)\b", re.I)
PICTURE = re.compile(r"\.(?:jpg|jpeg|png|webp)$", re.I)
PRINT_ID = re.compile(r"pk_([a-f0-9]{40,128})$", re.I)
PRODUCT = re.compile(r"/product/(\d+)(?:/.*)?$")

def fetch(url):
    for _ in range(2):
        f=subprocess.run(["curl","-fsS","--max-time","13","--max-filesize","2500000",url],
                         capture_output=True)
        if f.returncode or len(f.stdout)<3000:
            continue
        try:
            card=ImageOps.exif_transpose(Image.open(io.BytesIO(f.stdout)))
            if card.width>=140 and card.height>=190 and .65<=card.width/card.height<=.77:
                return card.convert("RGB")
        except (OSError,Image.DecompressionBombError):
            continue
    return None

def indexed_number(raw):
    m=re.fullmatch(r"([A-Za-z]*)\s*(\d+)",raw)
    return m[1].upper()+str(int(m[2])) if m else None

def path_is_safe(path,row):
    if not isinstance(path,str) or not PICTURE.search(path) or "\\" in path:
        return False
    if any(not p or p in (".","..") for p in path.split("/")):
        return False
    if any(ord(c)<32 for c in path):
        return False
    relative=path.removeprefix("archive/")
    f=relative.split("/")[-1]
    if relative.startswith("pokewallet/"):
        m=PRINT_ID.fullmatch(row["provider_id"])
        n=re.sub(r"[^A-Za-z0-9]+","-",row["card_number"]).strip("-").lower()
        return bool(m and PICTURE.sub("",f).lower()==n+"_"+m[1][:16].lower())
    m=re.fullmatch(r"en_US-[a-z0-9_]+-([a-z0-9]+)-.+",PICTURE.sub("",f),re.I)
    if m:
        n=indexed_number(row["card_number"].split("/")[0])
        return n is not None and indexed_number(m[1])==n
    # Other R2 naming schemes have no uniform collector-number field. Require
    # the exact pixel reference, a unique catalog print and an unclaimed path.
    return True

def metrics(a,b):
    def scale(im,cut):
        dx,dy=int(im.width*cut),int(im.height*cut)
        return np.asarray(im.crop((dx,dy,im.width-dx,im.height-dy))
                          .resize((120,168),Image.Resampling.LANCZOS)).astype(float)
    best=None
    for x,y in [(0,0),(.012,0),(0,.012),(.025,0),(0,.025),(.015,.015),(.025,.025)]:
        d=np.abs(scale(a,x)-scale(b,y))[6:162,6:114]
        tiles=d.reshape(6,26,6,18,3).mean(axis=(1,3,4))
        v=[float(d.mean()),float(np.quantile(tiles,.9)),float(tiles.max())]
        v=[v[0]+.3*v[1]+.14*v[2]]+v
        if best is None or v[0]<best[0]:
            best=v
    return [round(k,3) for k in best]

def good(v):
    return bool(v and v[1]<=7 and v[2]<=12 and v[3]<=19)

def check(row,products,paths):
    parsed=urlparse(row.get("tcgplayer_url") or "")
    product=PRODUCT.fullmatch(parsed.path) if parsed.scheme=="https" and parsed.netloc in ("www.tcgplayer.com","tcgplayer.com") else None
    path=row.get("candidate_path")
    if (row.get("number_count")!=1 or (SPECIAL.search(row["card_name"]) and row["card_name"] not in ("Poke Ball","Poké Ball","Pokemon Center Lady","Pokémon Center Lady"))
        or not path_is_safe(path,row) or paths[path.removeprefix("archive/")]!=1):
        return dict(row,verdict="ambiguous or special printing")
    if not product or products[row["set_id"],product[1]]!=1:
        return dict(row,verdict="no unique exact product reference")
    a=fetch("https://images.cardvector.app/archive/"+quote(path.removeprefix("archive/"),safe="/"))
    if a is None:
        return dict(row,verdict="R2 image did not load")
    tcg=fetch(f"https://tcgplayer-cdn.tcgplayer.com/product/{product[1]}_200w.jpg")
    m=metrics(a,tcg) if tcg else None
    if good(m):
        return dict(row,verdict="verified",reference="TCGplayer",score=m)
    ident=TCG_SET.get(row["set_id"])
    n=row["card_number"].split("/")[0]
    if ident and re.fullmatch(r"[A-Za-z]*\d{1,3}",n):
        n=str(int(n)) if n.isdigit() else n.upper()
        fallback=fetch(f"https://images.pokemontcg.io/{ident}/{n}.png")
        alt=metrics(a,fallback) if fallback else None
        if good(alt):
            return dict(row,verdict="verified",reference="Pokemon TCG API exact set and collector number",score=alt)
    return dict(row,verdict="artwork not independently verified",score=m)

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input",help="JSON with current pending candidates and exact product IDs")
    cli.add_argument("output")
    cli.add_argument("--workers",type=int,default=16,choices=range(1,25))
    args=cli.parse_args()
    with open(args.input,encoding="utf8") as f:
        rows=json.load(f)
    if len(rows)>200:
        raise SystemExit("Limit comparisons to 200 per batch")
    products=collections.Counter()
    paths=collections.Counter()
    for r in rows:
        url=urlparse(r.get("tcgplayer_url") or "")
        m=PRODUCT.fullmatch(url.path)
        if m:
            products[r["set_id"],m[1]]+=1
        if r.get("candidate_path"):
            paths[r["candidate_path"].removeprefix("archive/")]+=1
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        result=list(pool.map(lambda r:check(r,products,paths),rows))
    with open(args.output,"w",encoding="utf8") as f:
        json.dump(result,f)
    print(json.dumps(dict(collections.Counter(r["verdict"] for r in result)),sort_keys=True))

if __name__=="__main__":
    main()
