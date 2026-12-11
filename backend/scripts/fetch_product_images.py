#!/usr/bin/env python3
"""Give every product in the catalogue a real product photograph.

The catalogue is NOT touched by this script except for one column.
----------------------------------------------------------------------------
Amazon Berkeley Objects is used here as an external photo library and nothing
else. No product is imported from it, no product is replaced by it, and no
field of yours is read from it. Your product IDs, names, descriptions,
categories, prices, currencies, stock, ratings, sellers, orders and every
other table stay exactly as they are. The only column this script can write is
products.image_url, and only when you pass --apply to the commit stage.

That claim is checked rather than asserted: `snapshot` writes every other
column of every product to a file, and `commit` writes a second snapshot and
diffs the two, printing the result column by column.

Why ABO
----------------------------------------------------------------------------
Pexels has paused new API keys; Openverse does not respond from this network;
Wikimedia returns encyclopedia photographs, not product shots. ABO is Amazon's
own published catalogue: 398,000 listings with the real studio photography,
on a public S3 bucket with no key, no account and no quota, under CC BY 4.0 —
commercial use and redistribution permitted, attribution required.

Attribution owed, once, on the data-sources page:
    Product photographs: Amazon Berkeley Objects (Amazon.com), CC BY 4.0,
    https://amazon-berkeley-objects.s3.amazonaws.com/index.html

Matching
----------------------------------------------------------------------------
Each of your products yields a query from the object word in its own name
("Red Daisy Paper Lampshade" -> "lamp shade"). That query is matched against
ABO item names, and the match is labelled so the distinction survives:

    exact          a distinctive object word from your product's own name
                   matched an ABO listing of the same object
    representative a general word from your name matched
    category       your name carried no usable object word, so the product's
                   category chose the query. All 709 Olist rows are these,
                   because that dataset publishes no product names at all.

Stages, each resumable, in order:

    report     what would be matched, with no network and no writes
    backup     copy the database aside, timestamped
    index      download ABO metadata once and build a local search index
    search     choose ABO photographs for each query
    download   fetch the chosen image files into the assets directory
    map        write data/image_mappings.json  (no database write)
    sheet      write the contact sheet for your approval
    snapshot   record every product column except image_url
    commit     --apply writes image_url, then proves nothing else moved
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "backend" / "ondc.db"
ASSETS = ROOT / "frontend" / "assets" / "products"
CACHE = ROOT / "data" / "image_cache"
BACKUPS = ROOT / "data" / "db_backups"
MAPPINGS = ROOT / "data" / "image_mappings.json"
SNAP_BEFORE = ROOT / "data" / "product_snapshot_before.json"
SNAP_AFTER = ROOT / "data" / "product_snapshot_after.json"
MANIFEST = ASSETS / "manifest.json"
SHEET = ROOT / "frontend" / "pages" / "_image-review.html"

ABO = "https://amazon-berkeley-objects.s3.amazonaws.com/"
ABO_CREDIT = "Amazon Berkeley Objects (Amazon.com), CC BY 4.0"
ABO_PAGE = "https://amazon-berkeley-objects.s3.amazonaws.com/index.html"
INDEX = CACHE / "abo_index.tsv"
CHOSEN = CACHE / "abo_chosen.json"
OV_CHOSEN = CACHE / "openverse_chosen.json"
UNMATCHED = ROOT / "data" / "unmatched_products.json"
OPENVERSE = "https://api.openverse.org/v1/images/"

VARIANTS = 6        # distinct photographs per query, so the 95 mug products
                    # do not all show the same mug
UA = {"User-Agent": "Vipani-coursework/1.0 (academic project)"}

# Columns that must never change. Everything except image_url.
PROTECTED = [
    "id", "seller_id", "name", "description", "category", "price", "currency",
    "stock", "rating", "rating_count", "is_active", "is_demo", "created_at",
    "source_type", "source_name", "source_id", "source_url", "source_license",
    "retrieved_at",
]


# --------------------------------------------------------------- taxonomy ---
# First match wins, so specific phrases precede the general words inside them.
# Plurals are explicit and every pattern is anchored on word boundaries: an
# earlier version of this project matched "art" inside "heart" and "pen"
# inside "pendant", and only anchoring catches that.
TYPES: list[tuple[str, str, str]] = [
    (r"\bcake\s*stands?\b",            "cake stand",              "exact"),
    (r"\bcake tins?\b|\bbaking tins?\b", "baking tin",            "exact"),
    (r"\begg\s*cups?\b|\begg warmer\b", "egg cup",                "exact"),
    (r"\bteapots?\b|\btea pots?\b",     "teapot",                 "exact"),
    (r"\bteacups?\b|\btea cups?\b",     "tea cup saucer",         "exact"),
    (r"\bcafetiere\b|\bcoffee pots?\b", "coffee pot",             "exact"),
    (r"\bmugs?\b",                      "coffee mug",             "exact"),
    (r"\bbread bins?\b",                "bread bin",              "exact"),
    (r"\bcutlery\b|\bspoons?\b|\bforks?\b|\bknives\b|\bknife\b", "cutlery set", "exact"),
    (r"\bchopping boards?\b|\bbread boards?\b|\bserving boards?\b", "cutting board", "exact"),
    (r"\bplate racks?\b",               "dish rack",              "exact"),
    (r"\bcoasters?\b",                  "coaster set",            "exact"),
    (r"\bplacemats?\b|\bplace mats?\b", "placemat",               "exact"),
    (r"\btea towels?\b",                "kitchen towel",          "exact"),
    (r"\baprons?\b",                    "apron",                  "exact"),
    (r"\boven gloves?\b|\bpot holders?\b", "oven mitt",           "exact"),
    (r"\bjugs?\b|\bpitchers?\b",        "pitcher",                "exact"),
    (r"\bbowls?\b",                     "serving bowl",           "exact"),
    (r"\bdishe?s?\b|\bbutter dish\b",   "serving dish",           "exact"),
    (r"\bplates?\b|\bdinner sets?\b",   "dinner plate",           "exact"),
    (r"\btrays?\b",                     "serving tray",           "exact"),
    (r"\bjars?\b",                      "storage jar",            "exact"),
    (r"\bbottles?\b|\bflasks?\b",       "water bottle",           "exact"),
    (r"\bglasse?s?\b|\btumblers?\b",    "drinking glass",         "exact"),
    (r"\bcanisters?\b|\bstorage tins?\b|\btins?\b", "storage canister", "exact"),
    (r"\bcookie cutters?\b|\bbiscuit cutters?\b", "cookie cutter", "exact"),
    (r"\borganiser\b|\borganizer\b",    "storage organizer",      "exact"),
    (r"\bcakes?\b|\bcupcakes?\b|\bmuffins?\b|\bbiscuits?\b", "baking sheet", "representative"),

    (r"\bt-?lights?\b|\btea lights?\b", "tealight candle",        "exact"),
    (r"\bcandle holders?\b|\bcandlesticks?\b|\bcandle sticks?\b", "candle holder", "exact"),
    (r"\blanterns?\b",                  "lantern",                "exact"),
    (r"\bfairy lights?\b|\bstring lights?\b|\blight chain\b|\bbitty light\b", "string lights", "exact"),
    (r"\blamp\s*shades?\b|\blampshades?\b", "lamp shade",         "exact"),
    (r"\bchandeliers?\b",               "chandelier",             "exact"),
    (r"\blamps?\b",                     "table lamp",             "exact"),
    (r"\bcandles?\b",                   "scented candle",         "exact"),
    (r"\bincense\b",                    "incense holder",         "exact"),
    (r"\blights?\b",                    "string lights",          "representative"),

    (r"\bcushions?\b|\bpillows?\b",     "throw pillow",           "exact"),
    (r"\bthrows?\b|\bblankets?\b|\bquilts?\b", "throw blanket",   "exact"),
    (r"\bcurtains?\b",                  "window curtain",         "exact"),
    (r"\brugs?\b|\bdoormats?\b|\bdoor mats?\b|\bkneeling mats?\b|\bmats?\b", "area rug", "exact"),
    (r"\bbunting\b|\bgarlands?\b",      "party garland",          "exact"),
    (r"\btowels?\b|\bflannels?\b",      "bath towel",             "exact"),
    (r"\bduvets?\b|\bbed linen\b|\bbedding\b|\bpillowcases?\b", "duvet cover", "exact"),
    (r"\bhammocks?\b",                  "hammock",                "exact"),
    (r"\bdoilie?s?\b|\bdoily\b",        "table doily",            "exact"),
    (r"\btissues?\b",                   "tissue box",             "exact"),

    (r"\bphoto frames?\b|\bpicture frames?\b|\bframes?\b", "picture frame", "exact"),
    (r"\bmirrors?\b",                   "wall mirror",            "exact"),
    (r"\bwall clocks?\b|\bclocks?\b",   "wall clock",             "exact"),
    (r"\bwall art\b|\bprints?\b|\bposters?\b", "wall art",        "exact"),
    (r"\bsigns?\b|\bplaques?\b|\bletters?\b", "wall plaque",      "exact"),
    (r"\bchalkboards?\b|\bblackboards?\b", "chalkboard",          "exact"),
    (r"\bhooks?\b|\bcoat hangers?\b|\bcoathangers?\b", "wall hook", "exact"),
    (r"\bknobs?\b|\bhandles?\b",        "cabinet knob",           "exact"),
    (r"\bdoorstops?\b|\bdoor stops?\b", "door stop",              "exact"),
    (r"\bvases?\b",                     "flower vase",            "exact"),
    (r"\bwreaths?\b",                   "wreath",                 "exact"),
    (r"\bchimes?\b",                    "wind chime",             "exact"),
    (r"\bbaubles?\b|\btree decorations?\b", "christmas ornament", "exact"),
    (r"\bchristmas trees?\b|\bxmas trees?\b|\bfeather tree\b", "christmas tree", "exact"),
    (r"\bnativity\b|\breindeer\b|\bsanta\b|\bsnowman\b", "christmas decoration", "exact"),
    (r"\bchristmas\b|\bxmas\b",         "christmas ornament set",  "exact"),
    (r"\beaster\b|\brabbits?\b|\bbunnies\b|\bbunny\b", "spring decoration", "exact"),
    (r"\bhalloween\b|\bghosts?\b|\bskulls?\b", "halloween decoration", "exact"),
    (r"\beggs?\b",                      "decorative egg",         "exact"),
    (r"\bstars?\b",                     "star decoration",        "exact"),
    (r"\bbutterfly\b|\bbutterflies\b",  "wall art",               "exact"),
    (r"\bbirds?\b|\bowls?\b|\bgoose\b|\bhens?\b", "decorative figurine", "exact"),
    (r"\bfigures?\b|\bfigurines?\b",    "figurine",               "exact"),
    (r"\bcrystal\b|\bjewel\b|\bgems?\b", "crystal decor",         "exact"),
    (r"\bdecorations?\b|\bornaments?\b", "home decor accent",     "representative"),

    (r"\bgreeting cards?\b|\bcards?\b(?!.*holder)", "greeting card", "exact"),
    (r"\bnotebooks?\b|\bjournals?\b|\bnotepads?\b", "notebook journal", "exact"),
    (r"\bpencils?\b|\bpens?\b(?!dant)|\bcrayons?\b", "ballpoint pen",   "exact"),
    (r"\bstickers?\b",                  "sticker set",            "exact"),
    (r"\btape\b",                       "decorative tape",        "exact"),
    (r"\bgift wrap\b|\bwrapping paper\b|\bwraps?\b", "wrapping paper", "exact"),
    (r"\bribbons?\b",                   "ribbon",                 "exact"),
    (r"\bgift bags?\b|\bgift boxe?s?\b", "gift box",              "exact"),
    (r"\bparty\b|\binvites?\b|\bnapkins?\b", "party decoration",  "representative"),
    (r"\benvelopes?\b",                 "envelope set",           "exact"),
    (r"\bballoons?\b",                  "balloon set",            "exact"),
    (r"\bkits?\b|\bcraft\b|\bknitting\b|\bsewing\b", "craft kit", "exact"),

    (r"\bnecklaces?\b|\bpendants?\b",   "pendant necklace",       "exact"),
    (r"\bbracelets?\b|\bbangles?\b",    "bracelet",               "exact"),
    (r"\bearrings?\b",                  "earrings",               "exact"),
    (r"\brings?\b(?!g)",                "ring band",              "exact"),
    (r"\bbrooche?s?\b|\bcharms?\b",     "charm jewelry",          "exact"),
    (r"\bhair\b|\bcomb\b|\bslide\b",    "hair accessory",         "exact"),
    (r"\bwatche?s?\b",                  "wrist watch",            "exact"),
    (r"\bsunglasse?s?\b",               "sunglasses",             "exact"),
    (r"\bscarve?s?\b|\bscarf\b",        "scarf",                  "exact"),
    (r"\bumbrellas?\b",                 "umbrella",               "exact"),
    (r"\bpurses?\b|\bwallets?\b",       "wallet",                 "exact"),
    (r"\bhandbags?\b",                  "handbag",                "exact"),
    (r"\bbackpacks?\b|\brucksacks?\b",  "backpack",               "exact"),
    (r"\blunch bags?\b",                "lunch bag",              "exact"),
    (r"\bshoppers?\b|\btotes?\b|\bbags?\b", "tote bag",           "exact"),
    (r"\bkey\s*rings?\b|\bkeyrings?\b|\bkeychains?\b", "keychain", "exact"),
    (r"\bslippers?\b|\bshoes?\b|\bboots?\b", "shoes",             "exact"),

    (r"\bsoaps?\b|\bbath bombs?\b",     "soap set",               "exact"),
    (r"\bperfumes?\b|\bfragrances?\b",  "perfume",                "exact"),
    (r"\bcosmetics?\b|\bmake ?up\b|\blipsticks?\b", "makeup set", "exact"),

    (r"\bwatering cans?\b",             "watering can",           "exact"),
    (r"\bplanters?\b|\bflower ?pots?\b|\bplant pots?\b", "planter pot", "exact"),
    (r"\bbird ?house\b|\bbird feeders?\b|\bbird ?bath\b", "bird feeder", "exact"),
    (r"\bdeck ?chairs?\b",              "folding chair",          "exact"),
    (r"\bgarden\b",                     "garden decor",           "representative"),

    (r"\bjigsaws?\b|\bpuzzles?\b",      "jigsaw puzzle",          "exact"),
    (r"\bsoft toys?\b|\bteddy\b|\bplush\b", "plush toy",          "exact"),
    (r"\bgames?\b|\bplaying cards?\b|\bdominoes\b", "board game", "exact"),
    (r"\bdolls?\b",                     "doll",                   "exact"),
    (r"\bhelicopters?\b|\bplanes?\b|\bcars?\b(?!d)", "toy car",   "exact"),
    (r"\btoys?\b|\bcreepy crawlies\b",  "kids toy",               "exact"),

    (r"\bheadphones?\b|\bearphones?\b|\bheadsets?\b", "headphones", "exact"),
    (r"\bspeakers?\b",                  "bluetooth speaker",      "exact"),
    (r"\blaptops?\b",                   "laptop sleeve",          "exact"),
    (r"\bkeyboards?\b",                 "keyboard",               "exact"),
    (r"\bmouse\b|\bmice\b",             "mouse pad",              "exact"),
    (r"\bmonitors?\b|\bscreens?\b",     "monitor stand",          "exact"),
    (r"\bphones?\b|\bsmartphones?\b|\bmobiles?\b", "phone case",  "exact"),
    (r"\bcameras?\b",                   "camera bag",             "exact"),
    (r"\bcables?\b|\bchargers?\b",      "charging cable",         "exact"),
    (r"\bbooks?\b",                     "book",                   "exact"),

    (r"\bbaskets?\b",                   "storage basket",         "exact"),
    (r"\bboxe?s?\b|\bcrates?\b|\bdrawers?\b", "storage bin",      "exact"),
    (r"\bstools?\b|\bchairs?\b",        "accent chair",           "exact"),
    (r"\bshelf\b|\bshelve?s?\b|\bcabinets?\b|\bracks?\b", "wall shelf", "exact"),
    (r"\btables?\b(?! ?cloth)",         "side table",             "exact"),
    (r"\bmoney boxe?s?\b|\bpiggy banks?\b", "piggy bank",         "exact"),
    (r"\bmagnets?\b",                   "refrigerator magnet",    "exact"),
    (r"\bbells?\b",                     "decorative bell",        "exact"),
    (r"\bhearts?\b",                    "heart ornament",         "representative"),
    (r"\bflowers?\b|\broses?\b|\blavender\b", "artificial flowers", "representative"),
    (r"\bmetal\b|\bzinc\b|\benamel\b|\bacrylic\b", "decorative accent", "representative"),
]

CATEGORY_QUERY: dict[str, str] = {
    "Gifts & Homeware":         "home decor accent",
    "Bed Bath Table":           "bed sheet set",
    "Watches Gifts":            "wrist watch",
    "Computers Accessories":    "laptop sleeve",
    "Sports Leisure":           "yoga mat",
    "Telephony":                "phone case",
    "Health Beauty":            "skin care set",
    "Furniture Decor":          "accent chair",
    "Auto":                     "car seat cover",
    "Electronics":              "bluetooth speaker",
    "Toys":                     "kids toy",
    "Baby":                     "baby blanket",
    "Cool Stuff":               "desk accessory",
    "Housewares":               "kitchen utensil set",
    "Stationery":               "notebook journal",
    "Home Appliances":          "kitchen appliance",
    "Office Furniture":         "office chair",
    "Consoles Games":           "game controller",
    "Garden Tools":             "garden tool set",
    "Luggage Accessories":      "luggage suitcase",
    "Perfumery":                "perfume",
    "Audio":                    "headphones",
    "Computers":                "laptop sleeve",
    "Fashion Bags Accessories": "handbag",
    "Uncategorised":            "home decor accent",
}
DEFAULT_QUERY = "home decor accent"

CATEGORY_POOL: dict[str, list[str]] = {
    "Gifts & Homeware": [
        "flower vase", "picture frame", "scented candle", "storage basket",
        "throw pillow", "wall clock", "serving bowl", "serving tray",
        "candle holder", "wall mirror", "storage jar", "wall art",
    ],
    "Bed Bath Table":   ["bed sheet set", "duvet cover", "bath towel", "throw pillow"],
    "Housewares":       ["kitchen utensil set", "serving bowl", "dinner plate", "storage canister"],
    "Furniture Decor":  ["accent chair", "side table", "wall shelf", "area rug"],
    "Health Beauty":    ["skin care set", "makeup set", "perfume"],
    "Stationery":       ["notebook journal", "pen set", "desk accessory"],
    "Sports Leisure":   ["yoga mat", "water bottle", "backpack"],
    "Toys":             ["plush toy", "jigsaw puzzle", "kids toy"],
    "Electronics":      ["bluetooth speaker", "headphones", "charging cable"],
    "Computers Accessories": ["laptop sleeve", "keyboard", "mouse pad"],
}


def pooled(category: str, pid: int) -> str | None:
    """Spread a category's unnamed products over several real product types."""
    pool = CATEGORY_POOL.get(category)
    if not pool:
        return None
    return pool[int(hashlib.sha256(f"{category}:{pid}".encode()).hexdigest(), 16) % len(pool)]


OLIST_NAME = re.compile(r"^[a-z &/'-]+ item [0-9a-f]{6,}$")


def classify(name: str, category: str, pid: int = 0) -> tuple[str, str]:
    low = name.lower().strip()
    if not OLIST_NAME.match(low):
        for pattern, query, kind in TYPES:
            if re.search(pattern, low):
                return query, kind
    return (pooled(category, pid) or CATEGORY_QUERY.get(category, DEFAULT_QUERY),
            "category")


# ------------------------------------------------------------------- plumbing
def fetch(url: str, timeout: int = 180) -> bytes:
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as exc:                      # noqa: BLE001
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{url}: {last}")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def rows() -> list[sqlite3.Row]:
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    out = db.execute("select id, name, category from products order by id").fetchall()
    db.close()
    return out


def english(values) -> str:
    for v in values or []:
        if str(v.get("language_tag", "")).startswith("en"):
            return v.get("value", "")
    return ""


# ---------------------------------------------------------------- the stages
def stage_report() -> None:
    all_rows = rows()
    kinds: dict[str, int] = {}
    queries: dict[str, int] = {}
    for r in all_rows:
        q, k = classify(r["name"], r["category"], r["id"])
        kinds[k] = kinds.get(k, 0) + 1
        queries[q] = queries.get(q, 0) + 1
    print(f"{len(all_rows)} products, {len(queries)} distinct queries")
    for k, v in sorted(kinds.items(), key=lambda kv: -kv[1]):
        print(f"  {v:6}  {v*100/len(all_rows):5.1f}%  {k}")
    print("\nbusiest queries:")
    for q, n in sorted(queries.items(), key=lambda kv: -kv[1])[:15]:
        print(f"  {n:6}  {q}")


def stage_backup() -> Path:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = BACKUPS / f"ondc.{stamp}.db"
    # sqlite's own backup API gives a consistent copy even while the API is
    # running, but it needs to create its journal on the destination volume
    # and that fails on a synced folder. Fall back to a plain copy, which is
    # safe here: the backend only reads this file during a demo.
    try:
        src = sqlite3.connect(DB)
        dst = sqlite3.connect(dest)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        how = "sqlite backup API"
    except sqlite3.Error:
        for junk in (dest, Path(str(dest) + "-journal"), Path(str(dest) + "-wal")):
            try:
                junk.unlink()
            except OSError:
                pass        # a half-written journal beside the copy is harmless
        shutil.copy2(DB, dest)
        how = "file copy"
    print(f"database backed up ({how}): {dest}  ({dest.stat().st_size/1048576:.1f} MB)")
    print(f"  restore with:  copy \"{dest}\" \"{DB}\"")
    return dest


def stage_index() -> None:
    """Download ABO metadata once and write a compact local search index."""
    CACHE.mkdir(parents=True, exist_ok=True)
    paths_file = CACHE / "abo_image_paths.json"

    if paths_file.exists():
        paths = json.loads(paths_file.read_text())
        print(f"image paths: {len(paths)} (cached)")
    else:
        print("downloading images.csv.gz (6 MB)...")
        raw = gzip.decompress(fetch(ABO + "images/metadata/images.csv.gz"))
        paths = {}
        for row in csv.DictReader(io.StringIO(raw.decode("utf-8"))):
            paths[row["image_id"]] = row["path"]
        paths_file.write_text(json.dumps(paths))
        print(f"image paths: {len(paths)}")

    if INDEX.exists():
        print(f"index already built: {INDEX} ({INDEX.stat().st_size/1048576:.1f} MB)")
        return

    kept = seen = 0
    with INDEX.open("w", encoding="utf-8", newline="") as out:
        w = csv.writer(out, delimiter="\t")
        w.writerow(["name", "product_type", "brand", "path"])
        for shard in "0123456789abcdef":
            name = f"listings/metadata/listings_{shard}.json.gz"
            print(f"  {name} ...", end="", flush=True)
            data = gzip.decompress(fetch(ABO + name)).decode("utf-8")
            n = 0
            for line in data.splitlines():
                if not line.strip():
                    continue
                seen += 1
                try:
                    o = json.loads(line)
                except json.JSONDecodeError:
                    continue
                img = o.get("main_image_id")
                nm = english(o.get("item_name"))
                if not img or not nm or img not in paths:
                    continue
                pt = ""
                if o.get("product_type"):
                    pt = o["product_type"][0].get("value", "")
                w.writerow([nm.replace("\t", " ")[:200], pt,
                            english(o.get("brand"))[:60], paths[img]])
                kept += 1
                n += 1
            print(f" {n} usable")
    print(f"index: {kept} listings with an English name and a photograph "
          f"(of {seen}) -> {INDEX}")


# Words that disqualify an ABO listing unless the query asks for them. The
# "ceramic bowl" query found a raised cat-and-dog feeder, photographed with a
# puppy and a kitten in the frame: a correct name match and a useless picture
# for a homeware shop.
NEGATIVE = {"pet", "pets", "dog", "dogs", "cat", "cats", "puppy", "kitten",
            "aquarium", "litter", "leash", "collar", "kennel", "shed"}


STOP = {"the", "a", "of", "and", "or", "with", "for", "set", "pack"}


def stage_search() -> None:
    if not INDEX.exists():
        sys.exit("run the index stage first")
    queries = sorted({classify(r["name"], r["category"], r["id"])[0] for r in rows()})
    # token -> queries needing it, so the index is scanned exactly once
    want = {q: [t for t in slug(q).split("-") if t and t not in STOP] for q in queries}
    best: dict[str, list[tuple[float, str, str, str]]] = {q: [] for q in queries}

    print(f"scanning index for {len(queries)} queries...")
    with INDEX.open(encoding="utf-8") as fh:
        rd = csv.reader(fh, delimiter="\t")
        next(rd, None)
        for i, row in enumerate(rd):
            if len(row) != 4:
                continue
            name, ptype, brand, path = row
            low = name.lower()
            words = set(re.findall(r"[a-z0-9]+", low))
            for q, toks in want.items():
                # Whole words only. Substring matching is what turned the
                # query "wall sign" into six photographs of wallets: " sign"
                # occurs inside " signature". Every token must be a word in
                # the listing's name, not a run of letters inside one.
                if toks[-1] not in words:
                    continue
                if words & NEGATIVE and not (set(toks) & NEGATIVE):
                    continue
                hits = sum(1 for t in toks if t in words)
                if hits < len(toks) and len(toks) > 1 and hits < 2:
                    continue
                # prefer listings that match more of the query and say less
                # else: a short name is a plain product shot, a long one is a
                # ten-piece bundle whose photo shows ten things.
                score = hits * 100 - len(name) / 10
                lst = best[q]
                if len(lst) < VARIANTS * 4:
                    lst.append((score, name, ptype, path))
                else:
                    lst.sort(reverse=True)
                    if score > lst[-1][0]:
                        lst[-1] = (score, name, ptype, path)
            if i % 50000 == 0 and i:
                print(f"  {i} listings scanned")

    chosen = {}
    empty = []
    for q, lst in best.items():
        lst.sort(reverse=True)
        picks, used = [], set()
        for score, name, ptype, path in lst:
            if path in used:
                continue
            used.add(path)
            picks.append({"name": name, "type": ptype, "path": path,
                          "score": round(score, 1)})
            if len(picks) == VARIANTS:
                break
        chosen[q] = picks
        if not picks:
            empty.append(q)
    CHOSEN.write_text(json.dumps(chosen, indent=1))
    print(f"\n{len(chosen) - len(empty)}/{len(chosen)} queries matched -> {CHOSEN}")
    if empty:
        print(f"no ABO match for {len(empty)} queries: {', '.join(sorted(empty)[:14])}"
              + (" ..." if len(empty) > 14 else ""))


def stage_download(size: str, limit: int | None) -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    chosen = json.loads(CHOSEN.read_text()) if CHOSEN.exists() else {}
    jobs = []
    for q, picks in chosen.items():
        for n, p in enumerate(picks, 1):
            jobs.append((f"{slug(q)}-{n}.jpg", f"{ABO}images/{size}/{p['path']}"))
    if OV_CHOSEN.exists():
        for q, picks in json.loads(OV_CHOSEN.read_text()).items():
            for n, p in enumerate(picks, 1):
                jobs.append((f"{slug(q)}-{n}.jpg", p["remote"]))
    if limit:
        jobs = jobs[:limit]
    # A filename is query-slug + variant number, so when a re-run of `search`
    # changes which photograph variant 1 of a query points at, the file on
    # disk keeps its name and a "skip, already present" check silently serves
    # the old picture for ever. That is how six wallets survived the fix to
    # the "wall sign" query. The ledger records which URL each file came
    # from, so a changed pick is re-fetched and an unchanged one is not.
    ledger_file = CACHE / "downloaded.json"
    ledger = json.loads(ledger_file.read_text()) if ledger_file.exists() else {}
    got = skip = fail = stale = 0
    for i, (fname, url) in enumerate(jobs, 1):
        dest = ASSETS / fname
        if dest.exists() and dest.stat().st_size > 1500:
            if ledger.get(fname) == url:
                skip += 1
                continue
            stale += 1
        try:
            data = fetch(url, timeout=60)
            data = shrink(data)
            dest.write_bytes(data)
            ledger[fname] = url
            ledger_file.write_text(json.dumps(ledger, indent=0))
            got += 1
            if got % 25 == 0:
                print(f"  {i}/{len(jobs)}  {fname}")
        except Exception as exc:                      # noqa: BLE001
            fail += 1
            print(f"  !! {fname}: {exc}")
    total = sum(f.stat().st_size for f in ASSETS.glob("*.jpg"))
    ledger_file.write_text(json.dumps(ledger, indent=0))
    print(f"downloaded {got} (of which {stale} replaced a stale pick), "
          f"unchanged {skip}, failed {fail}")
    print(f"  {len(list(ASSETS.glob('*.jpg')))} files, {total/1048576:.1f} MB in {ASSETS}")


def shrink(data: bytes) -> bytes:
    """Downscale a full-resolution catalogue photo. Pillow is optional."""
    try:
        from PIL import Image                          # noqa: PLC0415
    except ImportError:
        return data
    im = Image.open(io.BytesIO(data))
    im = im.convert("RGB")
    im.thumbnail((900, 900), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=86, optimize=True)
    return buf.getvalue()


_USABLE: dict[str, bool] = {}
_DUPES: set[str] | None = None


def placeholder_files() -> set[str]:
    """Files whose bytes repeat across unrelated queries.

    ABO carries two kinds of non-photograph in the image slot: a grey
    "Image Coming Soon" card and a bare AmazonBasics wordmark. Both are
    reused across thousands of listings, so the same bytes turn up under
    "baking pan", "lantern" and "pen set" at once. Identical content under
    three or more different queries is therefore not a product photograph,
    and this finds them without anyone having to recognise them by eye.
    """
    global _DUPES
    if _DUPES is not None:
        return _DUPES
    by_hash: dict[str, set[str]] = {}
    for f in ASSETS.glob("*.jpg"):
        try:
            h = hashlib.md5(f.read_bytes()).hexdigest()
        except OSError:
            continue
        by_hash.setdefault(h, set()).add(f.name)
    _DUPES = set()
    for h, names in by_hash.items():
        queries = {n.rsplit("-", 1)[0] for n in names}
        if len(queries) >= 3:
            _DUPES |= names
    return _DUPES


def usable(path: Path) -> bool:
    """A file counts only if it decodes and looks like a product photograph.

    Present on disk is not the same as usable: the download stage produced one
    112x900 sliver that would have been served to a customer as a product
    image. Anything under 2 KB, under 120 px on a side, or more than 2.5:1 in
    either direction is rejected here rather than discovered on the page.
    """
    key = path.name
    if key in _USABLE:
        return _USABLE[key]
    if key in placeholder_files():
        _USABLE[key] = False
        return False
    ok = False
    try:
        if path.exists() and path.stat().st_size >= 2000:
            dims = image_size(path)
            if dims and min(dims) >= 120 and 0.4 <= dims[0] / dims[1] <= 2.5:
                ok = True
    except OSError:
        ok = False
    _USABLE[key] = ok
    return ok


def build_mappings() -> dict:
    chosen = json.loads(CHOSEN.read_text()) if CHOSEN.exists() else {}
    overse = json.loads(OV_CHOSEN.read_text()) if OV_CHOSEN.exists() else {}
    out, counts = {}, {"exact": 0, "representative": 0, "category": 0, "unmatched": 0}
    for r in rows():
        pid = r["id"]
        query, kind = classify(r["name"], r["category"], r["id"])
        picks = chosen.get(query) or overse.get(query) or []
        from_abo = bool(chosen.get(query))
        if not picks:
            counts["unmatched"] += 1
            continue
        start = int(hashlib.sha256(f"{query}:{pid}".encode()).hexdigest(), 16) % len(picks)
        pick = fname = None
        for step in range(len(picks)):
            idx = (start + step) % len(picks)
            cand = f"{slug(query)}-{idx+1}.jpg"
            if usable(ASSETS / cand):
                pick, fname = picks[idx], cand
                break
        if pick is None:
            counts["unmatched"] += 1
            continue
        counts[kind] += 1
        out[str(pid)] = {
            "product_name": r["name"], "category": r["category"],
            "match": kind, "query": query,
            "image_url": f"/assets/products/{fname}", "file": fname,
            "matched_item": pick["name"], "item_type": pick.get("type", ""),
            "source": "Amazon Berkeley Objects" if from_abo else f"Openverse / {pick.get('type','')}",
            "license": "CC BY 4.0" if from_abo else pick.get("license", "CC"),
            "creator": "Amazon.com" if from_abo else pick.get("creator", ""),
            "attribution": ABO_CREDIT if from_abo
                           else f"{pick.get('creator','unknown')}, {pick.get('license','CC')}",
            "source_page": ABO_PAGE if from_abo else pick.get("page", ""),
        }
    return {"generated": datetime.now().isoformat(timespec="seconds"),
            "counts": counts, "products": out}


def stage_map() -> None:
    m = build_mappings()
    MAPPINGS.parent.mkdir(parents=True, exist_ok=True)
    MAPPINGS.write_text(json.dumps(m, indent=1), encoding="utf-8")
    ASSETS.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(m, indent=1), encoding="utf-8")
    c = m["counts"]
    print(f"mappings for {len(m['products'])} products -> {MAPPINGS}")
    print(f"  exact {c['exact']} · representative {c['representative']} · "
          f"category {c['category']} · unmatched {c['unmatched']}")
    print("  NOTHING has been written to the database.")


def stage_sheet() -> None:
    m = json.loads(MAPPINGS.read_text())
    items = sorted(m["products"].items(), key=lambda kv: (kv[1]["match"], kv[1]["query"]))
    cards = "\n".join(
        f'<figure class=c><img loading=lazy src="{v["image_url"]}" alt="">'
        f'<figcaption><b>{v["product_name"][:54]}</b>'
        f'<span class="m {v["match"]}">{v["match"]}</span>'
        f'<span class=q>&ldquo;{v["query"]}&rdquo; &rarr; {v["matched_item"][:52]}</span>'
        f'</figcaption></figure>' for _, v in items[:800])
    c = m["counts"]
    SHEET.write_text(f"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Image review</title><link rel=stylesheet href="/css/style.css"><style>
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(188px,1fr));gap:14px}}
.c{{margin:0;background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 8px 22px -12px rgba(0,0,0,.7)}}
.c img{{width:100%;aspect-ratio:4/3;object-fit:cover;display:block;background:#f1f1f1}}
.c figcaption{{padding:9px 10px;font-size:11.5px;color:#1c1917;display:grid;gap:3px}}
.m{{justify-self:start;font-size:9.5px;font-weight:700;padding:1px 7px;border-radius:99px;text-transform:uppercase}}
.exact{{background:#d4f3ef;color:#0b4a45}}.representative{{background:#fef3c7;color:#78350f}}
.category{{background:#e7e5e4;color:#44403c}}.q{{color:#78716c}}
</style></head><body><main class="container page">
<h1>Image review</h1>
<p class=muted>{c['exact']} exact &middot; {c['representative']} representative &middot;
{c['category']} category &middot; {c['unmatched']} unmatched. First 800 shown.
Photographs: Amazon Berkeley Objects, CC BY 4.0. Nothing is in the database yet.</p>
<div class=grid>{cards}</div></main></body></html>""", encoding="utf-8")
    print(f"contact sheet -> {SHEET}")
    print("  open http://localhost:8000/_image-review.html")


def snapshot(path: Path) -> dict:
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    cols = ", ".join(PROTECTED)
    data = {str(r["id"]): [str(r[c]) for c in PROTECTED]
            for r in db.execute(f"select {cols} from products order by id")}
    db.close()
    path.write_text(json.dumps(data, indent=0), encoding="utf-8")
    return data


def stage_snapshot() -> None:
    d = snapshot(SNAP_BEFORE)
    print(f"snapshot of {len(d)} products x {len(PROTECTED)} protected columns")
    print(f"  -> {SNAP_BEFORE}")


def stage_commit(apply_: bool) -> None:
    if not MAPPINGS.exists():
        sys.exit("run the map stage first")
    if not SNAP_BEFORE.exists():
        print("no before-snapshot found; taking one now")
        snapshot(SNAP_BEFORE)
    before = json.loads(SNAP_BEFORE.read_text())
    m = json.loads(MAPPINGS.read_text())

    if apply_:
        stage_backup()
        db = sqlite3.connect(DB)
        db.executemany("update products set image_url = ? where id = ?",
                       [(v["image_url"], int(pid)) for pid, v in m["products"].items()])
        db.commit()
        db.close()

    after = snapshot(SNAP_AFTER)

    # column-by-column comparison of everything except image_url
    changed: dict[str, int] = {}
    for pid, row in before.items():
        other = after.get(pid)
        if other is None:
            changed["(row disappeared)"] = changed.get("(row disappeared)", 0) + 1
            continue
        for col, a, b in zip(PROTECTED, row, other):
            if a != b:
                changed[col] = changed.get(col, 0) + 1

    db = sqlite3.connect(DB)
    with_img = db.execute(
        "select count(*) from products where image_url is not null and image_url <> ''"
    ).fetchone()[0]
    db.close()

    c = m["counts"]
    print(f"\n{'APPLIED' if apply_ else 'DRY RUN — nothing written'}")
    print(f"  image_url set on            {with_img} of {len(before)} products")
    print(f"  exact {c['exact']} · representative {c['representative']} · "
          f"category {c['category']} · unmatched {c['unmatched']}")
    print(f"\n  before/after on {len(PROTECTED)} protected columns, {len(before)} products:")
    if changed:
        for col, n in changed.items():
            print(f"    !! {col}: {n} values differ")
        print("    SOMETHING OTHER THAN image_url CHANGED — restore from data/db_backups/")
    else:
        print("    identical — id, seller_id, name, description, category, price,")
        print("    currency, stock, rating, rating_count, is_active, is_demo,")
        print("    created_at and all source_* columns are unchanged")
    print(f"\n  snapshots: {SNAP_BEFORE.name}, {SNAP_AFTER.name}")


def stage_fallback() -> None:
    """Fill queries ABO cannot match, from Openverse.

    ABO is Amazon's catalogue, so it is excellent for furniture, jewellery,
    footwear and electronics and has nothing at all for British gift-shop
    lines — bunting, greeting cards, tealights. Openverse aggregates CC0 and
    CC-BY photographs from Flickr and StockSnap: amateur rather than studio
    work, which is why it is the second choice and not the first, but it is
    genuine photography and it covers the gap.

    Only cc0, pdm and by are requested, and only category=photograph, so
    nothing here is an illustration and every file may be downloaded and kept
    with attribution.
    """
    abo = json.loads(CHOSEN.read_text()) if CHOSEN.exists() else {}
    queries = sorted({classify(r["name"], r["category"], r["id"])[0] for r in rows()})
    gaps = [q for q in queries if not abo.get(q)]
    out = json.loads(OV_CHOSEN.read_text()) if OV_CHOSEN.exists() else {}
    gaps = [q for q in gaps if q not in out]
    print(f"{len(gaps)} queries with no ABO photograph; asking Openverse")

    for i, q in enumerate(gaps, 1):
        url = OPENVERSE + "?" + urllib.parse.urlencode({
            "q": q, "page_size": 12, "license": "cc0,pdm,by",
            "category": "photograph", "mature": "false",
        })
        try:
            data = json.loads(fetch(url, timeout=40))
        except Exception as exc:                      # noqa: BLE001
            print(f"  !! {q}: {exc}")
            continue
        picks = []
        for r in data.get("results", []):
            if not r.get("url"):
                continue
            picks.append({
                "name": (r.get("title") or q)[:120],
                "type": r.get("source", ""),
                "remote": r["url"],
                "creator": (r.get("creator") or "unknown")[:60],
                "license": f"CC {str(r.get('license','')).upper()} {r.get('license_version','')}".strip(),
                "page": r.get("foreign_landing_url") or r.get("url"),
            })
            if len(picks) == VARIANTS:
                break
        out[q] = picks
        print(f"  [{i}/{len(gaps)}] {q:28} {len(picks)} photographs")
        OV_CHOSEN.write_text(json.dumps(out, indent=1))
        time.sleep(1.2)
    print(f"-> {OV_CHOSEN}")


def stage_verify() -> None:
    """Check every mapped file is a real, readable photograph of sane size.

    An assigned image_url is not a finished product. This opens each file,
    confirms it decodes as an image and is large enough to be a photograph
    rather than a spacer or an error page, and lists every product that has
    no usable image so it can be dealt with rather than quietly passed over.
    """
    if not MAPPINGS.exists():
        sys.exit("run the map stage first")
    m = json.loads(MAPPINGS.read_text())
    mapped = m["products"]

    sizes: dict[str, tuple[int, int, int]] = {}
    bad: list[str] = []
    for f in sorted(ASSETS.glob("*.jpg")):
        if not usable(f):
            bad.append(f"{f.name}: {f.stat().st_size} bytes, {image_size(f)}")
            continue
        sizes[f.name] = (f.stat().st_size, *(image_size(f) or (0, 0)))

    missing, broken = [], []
    for pid, v in mapped.items():
        if not (ASSETS / v["file"]).exists():
            missing.append(pid)
        elif v["file"] not in sizes:
            broken.append(pid)

    all_ids = {str(r["id"]) for r in rows()}
    no_image = sorted(all_ids - set(mapped), key=int)
    by_id = {str(r["id"]): r for r in rows()}
    UNMATCHED.write_text(json.dumps({
        "generated": datetime.now().isoformat(timespec="seconds"),
        "count": len(no_image),
        "products": [{"id": i, "name": by_id[i]["name"],
                      "category": by_id[i]["category"],
                      "query_tried": classify(by_id[i]["name"], by_id[i]["category"], int(i))[0]}
                     for i in no_image],
    }, indent=1), encoding="utf-8")

    print(f"{len(sizes)} image files pass (decode, >=2 KB, >=120 px)")
    if bad:
        print(f"  {len(bad)} unusable files:")
        for b in bad[:10]:
            print(f"    !! {b}")
    print(f"products mapped        {len(mapped)}")
    print(f"  file missing         {len(missing)}")
    print(f"  file unusable        {len(broken)}")
    print(f"products with NO image {len(no_image)}  -> {UNMATCHED}")
    if no_image:
        print("  these would fall back to artwork; they are listed, not hidden")


def image_size(path: Path) -> tuple[int, int] | None:
    """Width and height without requiring Pillow."""
    try:
        from PIL import Image                          # noqa: PLC0415
        with Image.open(path) as im:
            return im.size
    except ImportError:
        pass
    except Exception:                                  # noqa: BLE001
        return None
    # minimal JPEG SOF parser, so the check works without Pillow installed
    try:
        data = path.read_bytes()
        if not data.startswith(b"\xff\xd8"):
            return None
        i = 2
        while i < len(data) - 9:
            if data[i] != 0xFF:
                i += 1
                continue
            marker, seglen = data[i + 1], int.from_bytes(data[i + 2:i + 4], "big")
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                h = int.from_bytes(data[i + 5:i + 7], "big")
                w = int.from_bytes(data[i + 7:i + 9], "big")
                return (w, h)
            i += 2 + seglen
    except Exception:                                  # noqa: BLE001
        return None
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["report", "backup", "index", "search", "fallback",
                                      "download", "map", "sheet", "verify",
                                      "snapshot", "commit"])
    ap.add_argument("--size", choices=["small", "original"], default="original",
                    help="small = 256px/7KB each; original = full res, downscaled here")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--apply", action="store_true",
                    help="commit: actually write image_url (backs up first)")
    a = ap.parse_args()
    {"report": lambda: stage_report(),
     "backup": lambda: stage_backup(),
     "index": lambda: stage_index(),
     "search": lambda: stage_search(),
     "fallback": lambda: stage_fallback(),
     "verify": lambda: stage_verify(),
     "download": lambda: stage_download(a.size, a.limit),
     "map": lambda: stage_map(),
     "sheet": lambda: stage_sheet(),
     "snapshot": lambda: stage_snapshot(),
     "commit": lambda: stage_commit(a.apply)}[a.stage]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
