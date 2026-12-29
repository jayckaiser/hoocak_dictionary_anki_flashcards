#!/usr/bin/env python3
"""
Download the dictionary's audio files, one at a time and politely, into ./audio/.

The URLs come from out/corpus.jsonl: each entry has a male and a female recording of
the headword, and each example sentence may have its own recording. The files are
hosted on an Amazon S3 storage bucket (not on the dictionary's own server).

Every audio URL maps to one local file name that depends only on the URL, so both
scripts always agree, a file shared by two cards is downloaded once, and re-running
never creates duplicates. Names are plain ASCII, because Anki is happiest with that
(the dictionary's own names contain commas, hyphens, and so on).

    https://.../HoChunk/1.6.2.5_aa_appendage_tent_00.mp3
        -> audio/hoocak_1.6.2.5_aa_appendage_tent_00_3fa2c1b8.mp3

Usage:
    python code/download_audio.py --dry-run          # count the files; sends nothing
    python code/download_audio.py                    # TEST RUN: at most 3 files (default)
    python code/download_audio.py --max 500          # up to 500 files this run
    python code/download_audio.py --voices female    # only the female recordings
    python code/download_audio.py --types vocab      # only headwords, no sentences

Rules built in:
  - One request at a time, with a 10 second pause between requests.
  - No retries. Several failures in a row, or any sign of rate limiting (429/5xx),
    stop the script.
  - A file that does not exist (404) is noted in audio/missing.tsv and skipped, and is
    never requested again (use --retry-missing to try them again).
  - Each file is saved under a temporary name and renamed only when complete, so an
    interrupted run never leaves a broken file behind.
"""
import argparse
import csv
import hashlib
import json
import re
import statistics
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests

from survey import CONTACT, DELAY_SEC, OUT_DIR, RAW_DIR


AUDIO_DIR = RAW_DIR / "audio"  # reuses previously-retrieved payloads

CORPUS = OUT_DIR / "corpus.jsonl"
MISSING = AUDIO_DIR / "missing.tsv"


def collect(entries: list, types: set, voices: set):
    """(url -> short description, url -> kind) for the chosen kinds of recording.
    Kinds: vocab_male, vocab_female, sentences."""
    urls, kinds = {}, {}
    for e in entries:
        if "vocab" in types:
            for voice in sorted(voices):
                url = e.get(f"audio_{voice}")
                if url and url not in urls:
                    urls[url], kinds[url] = f"{e['lemma']} ({voice})", f"vocab_{voice}"
        if "examples" in types:
            for i, ex in enumerate(e.get("examples", []), 1):
                url = ex.get("audio")
                if url and url not in urls:
                    urls[url], kinds[url] = f"sentence {e['entry_id']}-{i}", "sentences"
    web = {u for u in urls if u.startswith(("http://", "https://"))}
    return {u: urls[u] for u in urls if u in web}, {u: kinds[u] for u in kinds if u in web}


def load_missing() -> set:
    if not MISSING.exists():
        return set()
    with MISSING.open(encoding="utf-8", newline="") as f:
        return {row[0] for row in csv.reader(f, delimiter="\t") if row}


def local_name(url: str) -> str:
    path = Path(unquote(urlparse(url).path))
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", path.stem).strip("._-")[:60] or "audio"
    ext = re.sub(r"[^a-z0-9.]", "", path.suffix.lower())
    if not re.fullmatch(r"\.[a-z0-9]{2,5}", ext):
        ext = ".mp3"
    return f"hoocak_{stem}_{hashlib.sha1(url.encode('utf-8')).hexdigest()[:8]}{ext}"


def sound_tag(url) -> str:
    """'[sound:name]' for Anki if the file has been downloaded, otherwise ''."""
    if not url:
        return ""
    path = AUDIO_DIR / local_name(url)
    return f"[sound:{path.name}]" if path.exists() and path.stat().st_size > 0 else ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=3, help="max files this run (default 3, a test run)")
    ap.add_argument("--dry-run", action="store_true", help="count the files and exit")
    ap.add_argument("--types", default="vocab,examples", help="vocab, examples, or both")
    ap.add_argument("--voices", default="male,female", help="male, female, or both")
    ap.add_argument("--retry-missing", action="store_true")
    args = ap.parse_args()
    types, voices = set(args.types.split(",")), set(args.voices.split(","))

    if not CORPUS.exists():
        sys.exit(f"{CORPUS} not found. Run parse.py first.")
    with CORPUS.open(encoding="utf-8") as f:
        entries = [json.loads(line) for line in f if line.strip()]

    urls, _ = collect(entries, types, voices)
    missing = set() if args.retry_missing else load_missing()
    have = [u for u in urls if (AUDIO_DIR / local_name(u)).exists()]
    todo = [u for u in urls if u not in set(have) and u not in missing]
    batch = todo[: args.max]

    print(f"Recordings selected ({args.types}; {args.voices}): {len(urls):,}")
    print(f"  already downloaded: {len(have):,}   known missing: {len(missing & set(urls)):,}   "
          f"still to download: {len(todo):,}")
    mins = len(batch) * DELAY_SEC / 60
    print(f"This run would request {len(batch):,} file(s), roughly {mins:.1f} minute(s).")
    if args.dry_run or not batch:
        print("Nothing sent." if args.dry_run else "Nothing left to download.")
        return
    if input("Proceed? [y/N] ").strip().lower() != "y":
        sys.exit("Aborted. Nothing was requested.")

    AUDIO_DIR.mkdir(exist_ok=True)
    session = requests.Session()
    session.headers["User-Agent"] = (f"HoocakDictionary-AnkiFlashcards/0.1 "
                                     f"(personal study project; contact: {CONTACT})")
    done, total_bytes, new_missing = 0, 0, []

    for idx, url in enumerate(batch, start=1):
        if idx > 1:  # Do not sleep before the first request
            time.sleep(DELAY_SEC)
        
        target = AUDIO_DIR / local_name(url)
        part = target.with_name(target.name + ".part")
        try:
            resp = session.get(url, timeout=60, stream=True)
        except requests.RequestException as exc:
            raise Exception(f"Network error for {urls[url]}: {exc}")

        status, ctype = resp.status_code, resp.headers.get("content-type", "")
        if status == 404:
            # S3 can answer 403 for a file that does not exist, so a lone 403 is noted
            # as missing; several in a row are treated as a block.
            new_missing.append([url, str(status)])
            print(f"[{n}/{len(batch)}] {status}  skipped (noted in missing.tsv): {urls[url]}")
            resp.close()
            continue
        if status != 200 or "html" in ctype or "xml" in ctype:
            raise Exception(f"Unexpected response {status} ({ctype or 'no content type'}) for {urls[url]}.\n"
                 "If this is a block or rate limit, do not work around it; contact the Division.")

        size = 0
        with part.open("wb") as f:
            for chunk in resp.iter_content(65536):
                f.write(chunk)
                size += len(chunk)
        if not size:
            part.unlink()
            raise Exception(f"Empty file received for {urls[url]}.")
        part.replace(target)
        done += 1
        total_bytes += size
        print(f"[{idx}/{len(batch)}] saved {target.name}  ({size / 1024:.0f} KB)  {urls[url]}")

    if new_missing:
        with MISSING.open("a", encoding="utf-8", newline="") as f:
            csv.writer(f, delimiter="\t", lineterminator="\n").writerows(new_missing)

    left = len(todo) - len(batch)
    print(f"\nDone. {done} file(s) saved ({total_bytes / 1e6:.1f} MB), "
          f"{len(new_missing)} missing, {left:,} still to download.")
    if done and left:
        print(f"At about {total_bytes / done / 1024:.0f} KB per file, the remaining {left:,} "
              f"would be roughly {left * total_bytes / done / 1e6:,.0f} MB.")


if __name__ == "__main__":
    main()
