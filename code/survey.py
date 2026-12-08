#!/usr/bin/env python3
"""
Survey: requests page 1 (offset 0) of every active prefix group on the
Ho-Chunk dictionary, caches each raw response to ./raw/, and reports how many
pages each group has. Run once; the output tells us the exact request count
for the full fetch before anything else is requested.

Setup:   pip install requests beautifulsoup4 lxml
Run:     python survey.py

Rules built in:
  - Anything already in ./raw/ is never requested again (safe to re-run).
  - One request at a time, with a random 8-12 second pause between requests.
  - No retries. Any non-200 response or network error stops the script.
  - Stops if 3 freshly fetched prefixes in a row return zero entries
    (could mean a block, or a prefix typed in a form the server doesn't expect).
  - Asks for confirmation before sending anything.
"""
import csv
import random
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

CONTACT = "jayckaiser@gmail.com"  # <-- REPLACE with your real email address

URL = "https://dictionary.hochunk.org/index.php/Search"
LANG = "L"
TOKEN = "7"
PAGE_SIZE = 25
DELAY_RANGE = (8.0, 12.0)  # seconds between requests
MAX_EMPTY_STREAK = 3

CACHE_DIR = Path("raw")
OUT_CSV = Path("survey.csv")

# The 39 active buttons from the site's alphabet bar ('u' and 'y' are greyed
# out, so they are left out). Written as escapes so file encoding can't
# garble them:  \u0105=ą  \u012f=į  \u0173=ų  \u0161=š  \u017e=ž  \u01e7=ǧ  \u2019=’
PREFIXES = [
    "a", "aa", "\u0105", "\u0105\u0105",
    "b", "c", "e", "ee",
    "g", "\u01e7", "h",
    "i", "ii", "\u012f", "\u012f\u012f",
    "j", "k", "k\u2019", "m", "n", "o", "oo",
    "p", "p\u2019", "r", "s", "s\u2019", "\u0161", "\u0161\u2019",
    "t", "t\u2019", "uu", "\u0173", "\u0173\u0173",
    "w", "x", "x\u2019", "z", "\u017e",
]

HEADERS = {
    "User-Agent": f"HocakFlashcardSurvey/0.1 (personal study project; contact: {CONTACT})",
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    # The site's own front end sends these on every Search call.
    "X-Requested-With": "XMLHttpRequest",
    "Origin": "https://dictionary.hochunk.org",
    "Referer": "https://dictionary.hochunk.org/",
}


def cache_path(prefix: str, offset: int = 0) -> Path:
    # Same naming scheme as probe.py, so the cached 'a' page is reused.
    return CACHE_DIR / f"{LANG}_{quote(prefix, safe='')}_{offset}.html"


def fetch_one(session: requests.Session, prefix: str) -> bytes:
    try:
        resp = session.post(
            URL,
            data={"lang": LANG, "word": prefix, "token": TOKEN, "page": 0},
            timeout=30,
        )
    except requests.RequestException as exc:
        sys.exit(f"\nNetwork error for {prefix!r}: {exc}\nSTOPPING. Not retrying.")

    if resp.status_code != 200:
        print(f"\nStatus {resp.status_code} for prefix {prefix!r}. STOPPING. Not retrying.")
        print("First 300 characters of the body:")
        print(resp.text[:300])
        print("\nIf this is a block (403/429/challenge page), do not work around it. "
              "Contact the Ho-Chunk Nation instead.")
        sys.exit(1)

    CACHE_DIR.mkdir(exist_ok=True)
    cache_path(prefix).write_bytes(resp.content)
    return resp.content


def parse_page(raw: bytes) -> dict:
    soup = BeautifulSoup(raw.decode("utf-8", errors="replace"), "lxml")

    lemmas = [s.get_text(strip=True) for s in soup.select("span.Entry__Lemma")]

    ids = []
    for tag in soup.find_all(attrs={"onclick": re.compile(r"openModal")}):
        m = re.search(r'openModal\("([^"]*)",\s*"(\d+)"\)', tag["onclick"])
        if m and m.group(2) not in ids:
            ids.append(m.group(2))

    # Page count = highest page number in any pagination link (including
    # "Last" when present). No nav at all means a single page.
    nums = []
    nav = soup.select_one("nav.pagination")
    if nav is not None:
        for a in nav.find_all("a"):
            v = a.get("data-ci-pagination-page")
            if v and v.isdigit():
                nums.append(int(v))
    pages = max(nums, default=1)

    return {"lemmas": lemmas, "ids": ids, "pages": pages}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s).lower().replace("'", "\u2019")
    return s


def main() -> None:
    to_fetch = [p for p in PREFIXES if not cache_path(p).exists()]
    cached = len(PREFIXES) - len(to_fetch)

    print(f"{len(PREFIXES)} prefix groups: {cached} already cached, "
          f"{len(to_fetch)} new requests needed.")
    if to_fetch:
        mins = len(to_fetch) * sum(DELAY_RANGE) / 2 / 60
        print(f"At {DELAY_RANGE[0]:.0f}-{DELAY_RANGE[1]:.0f}s between requests, "
              f"that is roughly {mins:.0f} minutes.")
        if CONTACT == "you@example.com":
            sys.exit("Edit CONTACT at the top of this file first.")
        if input("Proceed? [y/N] ").strip().lower() != "y":
            sys.exit("Aborted. Nothing was requested.")

    session = requests.Session()  # keeps whatever cookie the server hands out
    session.headers.update(HEADERS)

    results = []
    made_request = False
    empty_streak = 0

    for prefix in PREFIXES:
        path = cache_path(prefix)
        if path.exists():
            raw = path.read_bytes()
            fetched = False
        else:
            if made_request:
                time.sleep(random.uniform(*DELAY_RANGE))
            raw = fetch_one(session, prefix)
            made_request = True
            fetched = True

        info = parse_page(raw)
        info["prefix"] = prefix
        results.append(info)

        n = len(info["lemmas"])
        first = info["lemmas"][0] if n else "-"
        last = info["lemmas"][-1] if n else "-"
        tag = "fetched" if fetched else "cached "
        print(f"[{tag}] {prefix!r:8} entries={n:<3} pages={info['pages']:<3} "
              f"first={first}  last={last}")

        if fetched:
            empty_streak = empty_streak + 1 if n == 0 else 0
            if empty_streak >= MAX_EMPTY_STREAK:
                sys.exit(f"\n{MAX_EMPTY_STREAK} fetched prefixes in a row returned zero "
                         "entries. STOPPING so we can work out why before sending more.")

    # ---- Summary ----
    total_pages = sum(r["pages"] for r in results)
    remaining = sum(r["pages"] - 1 for r in results)
    low = sum(len(r["lemmas"]) if r["pages"] == 1 else (r["pages"] - 1) * PAGE_SIZE + 1
              for r in results)
    high = sum(len(r["lemmas"]) if r["pages"] == 1 else r["pages"] * PAGE_SIZE
               for r in results)

    print("\n=== SUMMARY ===")
    print(f"Total pages across all groups: {total_pages}")
    print(f"Requests still needed for the full fetch (page 1 of each is cached): {remaining}")
    print(f"Estimated entries: {low} to {high}")
    mins = remaining * sum(DELAY_RANGE) / 2 / 60
    print(f"Estimated time at the current delay: about {mins:.0f} minutes")

    empties = [r["prefix"] for r in results if not r["lemmas"]]
    if empties:
        print(f"\nGroups that returned ZERO entries: {empties}")
        print("  (could be a prefix the server expects in a different form, or truly empty)")

    short = [r["prefix"] for r in results if r["pages"] > 1 and len(r["lemmas"]) != PAGE_SIZE]
    if short:
        print(f"\nWarning: multi-page groups whose first page isn't {PAGE_SIZE} entries: {short}")

    seen, dups = {}, 0
    for r in results:
        for eid in r["ids"]:
            if eid in seen:
                dups += 1
            seen[eid] = r["prefix"]
    print(f"\nDuplicate entry IDs across groups' first pages: {dups}")

    off = [(r["prefix"], l) for r in results for l in r["lemmas"]
           if not norm(l).startswith(norm(r["prefix"]))]
    print(f"Lemmas on first pages that don't start with their group's prefix: {len(off)}")
    for p, l in off[:10]:
        print(f"  group {p!r}: {l}")

    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["prefix", "entries_page1", "pages", "first_lemma", "last_lemma"])
        for r in results:
            w.writerow([r["prefix"], len(r["lemmas"]), r["pages"],
                        r["lemmas"][0] if r["lemmas"] else "",
                        r["lemmas"][-1] if r["lemmas"] else ""])
    print(f"\nWrote {OUT_CSV}")


if __name__ == "__main__":
    main()
