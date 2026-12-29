#!/usr/bin/env python3
"""
Survey: requests page 1 (offset 0) of every active prefix group on the
Ho-Chunk dictionary, caches each raw response to ./raw/, and reports how many
pages each group has.

This script is run only once; the output tells us the exact request count
for the full fetch before anything else is requested. This script was built
as a safeguard to determine the total load impact on the dictionary before
beginning an ingestion.

Setup:   pip install requests beautifulsoup4 lxml
Run:     python code/survey.py

Rules built in:
  - Anything already in ./raw/ is never requested again (safe to re-run).
  - One request at a time, with a 10-second pause between requests.
  - No retries. Any non-200 response or network error stops the script.
"""
import csv
import re
import sys
import textwrap
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

CONTACT = "jayckaiser@gmail.com"

URL = "https://dictionary.hochunk.org/index.php/Search"
LANG = "L"  # L = Ho-Chunk; E = English
TOKEN = "7"  # hard-coded in response payload form-data
PAGE_SIZE = 25  # max records returned per page
DELAY_SEC = 10  # seconds between requests

RAW_DIR = Path("raw")
CACHE_DIR = RAW_DIR / "html"  # reuses previously-retrieved payloads
OUT_DIR = Path("out")
OUT_CSV = OUT_DIR / "survey.csv"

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
    "User-Agent": f"HoocakDictionary-AnkiFlashcards/0.1 (personal study project; contact {CONTACT})",
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    # The site's own front end sends these on every Search call.
    "X-Requested-With": "XMLHttpRequest",
    "Origin": "https://dictionary.hochunk.org",
    "Referer": "https://dictionary.hochunk.org/",
}


def cache_path(prefix: str, offset: int = 0) -> Path:
    """ Re-use previously-retrieved payloads to not burden the dictionary. """
    url_prefix = quote(prefix, safe='')
    return CACHE_DIR / f"{LANG}_{url_prefix}_{offset}.html"


def fetch_one(session: requests.Session, prefix: str, offset: int = 0) -> bytes:
    try:
        resp = session.post(
            URL,
            data={"lang": LANG, "word": prefix, "token": TOKEN, "page": offset},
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
    
    return resp.content


def parse_page(raw: bytes) -> dict:
    """
    This is a simple parser that retrieves the lemmas, word IDs, and pagination
    count from a single fetched HTML output. 
    """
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
    # Normalization Form C is the standard encoding for web text interchange.
    s = unicodedata.normalize("NFC", s).lower().replace("'", "\u2019")
    return s


def main() -> None:
    to_fetch = [p for p in PREFIXES if not cache_path(p).exists()]
    cached = len(PREFIXES) - len(to_fetch)

    print(f"{len(PREFIXES)} prefix groups: {cached} already cached, "
          f"{len(to_fetch)} new requests needed.")
    if to_fetch:
        mins = len(to_fetch) * DELAY_SEC / 60
        print(f"At {DELAY_SEC}s between requests, "
              f"that is roughly {mins:.0f} minutes.")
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
                time.sleep(DELAY_SEC)
            made_request = True
            fetched = True

            # Write the raw response to the cache directory
            raw = fetch_one(session, prefix)
            CACHE_DIR.mkdir(exist_ok=True)
            cache_path(prefix).write_bytes(raw)

        info = parse_page(raw)
        info["prefix"] = prefix
        results.append(info)

        n = len(info["lemmas"])
        first = info["lemmas"][0] if n else "-"
        last = info["lemmas"][-1] if n else "-"
        tag = "fetched" if fetched else "cached "
        print(f"[{tag}] {prefix!r:8} entries={n:<3} pages={info['pages']:<3} "
              f"{first} :: {last}")

    # ---- Summary ----
    total_pages = sum(r["pages"] for r in results)
    remaining = sum(r["pages"] - 1 for r in results)
    low = sum(len(r["lemmas"]) if r["pages"] == 1 else (r["pages"] - 1) * PAGE_SIZE + 1
              for r in results)
    high = sum(len(r["lemmas"]) if r["pages"] == 1 else r["pages"] * PAGE_SIZE
               for r in results)
    mins = remaining * DELAY_SEC / 60

    # Optional variables
    empties = [r["prefix"] for r in results if not r["lemmas"]]
    short = [r["prefix"] for r in results if r["pages"] > 1 and len(r["lemmas"]) != PAGE_SIZE]

    summary_output = textwrap.dedent(f"""\
        
        === SUMMARY ===
        Total pages across all groups: {total_pages}
        Requests still needed for the full fetch (page 1 of each is cached): {remaining}
        Estimated entries: {low} to {high}
        Estimated time at the current delay: about {mins:.0f} minutes
        
        Groups that returned ZERO entries: {empties}
        Multi-page groups whose first page isn't {PAGE_SIZE} entries: {short}
    """)
    sys.stdout.write(summary_output)
    sys.stdout.flush()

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
