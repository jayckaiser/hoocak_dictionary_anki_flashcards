#!/usr/bin/env python3
"""
Fetch: requests the remaining pages (offset 25, 50, ...) for every prefix
group, using the page counts the survey already found. Page 1 of each group is
already cached, so it is never requested again.

Setup:   same folder as survey.py (it reuses its settings and parser)
Usage:
    python fetch.py --dry-run        # show the plan; sends nothing
    python fetch.py                  # TEST RUN: at most 3 requests (default)
    python fetch.py --max 100        # up to 100 requests this run
Safe to run as many times as you like: cached pages are never re-requested,
so each run simply picks up where the last one stopped.

Rules built in:
  - One request at a time, random 8-12 second pause between requests.
  - No retries. Any non-200 response or network error stops the script.
  - Every fetched page is sanity-checked BEFORE it is cached. The script stops
    (and saves the page as <name>.html.suspect for inspection) if the page:
      * has no entries,
      * repeats entry IDs we already have (the site's paging may not be working),
      * or isn't a full 25 entries when it isn't the last page.
  - Asks for confirmation before sending anything.
"""
import argparse
import random
import sys
import time

import requests

from survey import (CACHE_DIR, CONTACT, DELAY_RANGE, HEADERS, LANG, PAGE_SIZE,
                    PREFIXES, TOKEN, URL, cache_path, parse_page)


def build_plan() -> list:
    """List of (prefix, offset, total_pages) not yet cached."""
    tasks = []
    for prefix in PREFIXES:
        first = cache_path(prefix)
        if not first.exists():
            sys.exit(f"No cached first page for {prefix!r}. Run survey.py first.")
        pages = parse_page(first.read_bytes())["pages"]
        for k in range(1, pages):
            offset = k * PAGE_SIZE
            if not cache_path(prefix, offset).exists():
                tasks.append((prefix, offset, pages))
    return tasks


def load_seen_ids() -> dict:
    seen = {}
    for path in CACHE_DIR.glob("*.html"):
        for eid in parse_page(path.read_bytes())["ids"]:
            seen[eid] = path.name
    return seen


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=3,
                    help="max requests this run (default 3, a test run)")
    ap.add_argument("--dry-run", action="store_true", help="show the plan and exit")
    args = ap.parse_args()

    tasks = build_plan()
    batch = tasks[: args.max]
    mins_all = len(tasks) * sum(DELAY_RANGE) / 2 / 60
    mins_run = len(batch) * sum(DELAY_RANGE) / 2 / 60

    print(f"Pages still to fetch overall: {len(tasks)} (about {mins_all:.0f} minutes in total)")
    print(f"This run would send: {len(batch)} request(s), about {mins_run:.0f} minute(s).")
    for prefix, offset, pages in batch[:5]:
        print(f"  e.g. word={prefix!r} page={offset}  (page {offset // PAGE_SIZE + 1} of {pages})")
    if len(batch) > 5:
        print(f"  ... and {len(batch) - 5} more")

    if args.dry_run or not batch:
        print("Nothing sent." if args.dry_run else "Nothing left to fetch.")
        return
    if input("Proceed? [y/N] ").strip().lower() != "y":
        sys.exit("Aborted. Nothing was requested.")

    headers = dict(HEADERS)
    headers["User-Agent"] = headers["User-Agent"].replace("Survey", "Fetch")
    session = requests.Session()
    session.headers.update(headers)

    seen = load_seen_ids()
    made = 0

    for prefix, offset, pages in batch:
        if made:
            time.sleep(random.uniform(*DELAY_RANGE))

        try:
            resp = session.post(
                URL,
                data={"lang": LANG, "word": prefix, "token": TOKEN, "page": offset},
                timeout=30,
            )
        except requests.RequestException as exc:
            sys.exit(f"\nNetwork error at word={prefix!r} page={offset}: {exc}\n"
                     "STOPPING. Not retrying.")
        made += 1

        if resp.status_code != 200:
            print(f"\nStatus {resp.status_code} at word={prefix!r} page={offset}. "
                  "STOPPING. Not retrying.")
            print(resp.text[:300])
            print("\nIf this is a block (403/429/challenge page), do not work around it. "
                  "Contact the Ho-Chunk Nation instead.")
            sys.exit(1)

        info = parse_page(resp.content)
        ids = info["ids"]
        is_last = offset // PAGE_SIZE == pages - 1

        problems = []
        if not ids:
            problems.append("no entries on the page")
        repeated = [e for e in ids if e in seen]
        if repeated:
            problems.append(f"{len(repeated)} entry IDs were already seen "
                            "(paging may not be working)")
        if not is_last and len(ids) != PAGE_SIZE:
            problems.append(f"expected {PAGE_SIZE} entries, got {len(ids)}")

        path = cache_path(prefix, offset)
        CACHE_DIR.mkdir(exist_ok=True)
        if problems:
            suspect = path.with_name(path.name + ".suspect")
            suspect.write_bytes(resp.content)
            print(f"\nProblem at word={prefix!r} page={offset}: " + "; ".join(problems))
            print(f"Saved the response to {suspect} for inspection. STOPPING.")
            sys.exit(1)

        path.write_bytes(resp.content)
        for e in ids:
            seen[e] = path.name
        first = info["lemmas"][0] if info["lemmas"] else "-"
        print(f"[{made}/{len(batch)}] word={prefix!r} page={offset}: "
              f"{len(ids)} entries, first={first}")

    left = len(tasks) - len(batch)
    print(f"\nDone. {made} request(s) sent this run; {left} page(s) still to fetch.")


if __name__ == "__main__":
    main()
