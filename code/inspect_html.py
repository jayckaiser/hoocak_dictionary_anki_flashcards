#!/usr/bin/env python3
"""
Find what parse.py is ignoring. Works offline on the cached pages in ./raw/ and
sends no requests.

Usage:
    python code/inspect_html.py                       # list HTML classes parse.py doesn't use
    python code/inspect_html.py --find "First Singular"   # show the HTML around some text
    python code/inspect_html.py --class Entry__Metaphony  # every value of one HTML class

The first mode counts every CSS class name in the cached pages and prints the ones
that parse.py does not read (and that aren't plain layout), with how many entries have
them and a sample of their text. Fields the parser drops show up here.

The second mode prints the HTML of the first few paragraphs containing the text you
give it, which is what is needed to teach the parser to read that field.

The third mode takes a class name from the first mode's list and shows what that field
holds: how many times it appears, its most common values, and the HTML of a few
examples with the markup around them. Use it to find out what an unfamiliar field means.
"""
import argparse
import re
import sys
from collections import Counter
from pathlib import Path

from bs4 import BeautifulSoup



CACHE_DIR = Path("raw") / "html"
CARD_SPLIT = re.compile(r"""<div class=['"]card['"]\s*>""")

# Classes parse.py reads, plus layout/icon classes with no dictionary content.
KNOWN = {
    "Entry", "Entry__Lemma", "Entry__PartOfSpeech", "Entry__AudioMale", "Entry__AudioFemale",
    "Sense", "Definition", "Definition__Definition", "SemanticDomain", "SemanticDomain__SemDomLabel",
    "VariantForm", "VariantForm__WordForm", "Example", "Example__Example", "Example__Translation",
    "Audio", "Audio__FilePath", "Notes", "wordclickL", "wordclickE",
    "card", "content", "card-header-icon", "disclaimer", "icon-comment", "far", "fa-comment",
    "fas", "fa-volume-up", "pagination", "btn-group", "form-theme", "btn", "btn-secondary",
    "current", "column",
}


def cards():
    """(file name, lemma, soup) for every entry card in the cached pages."""
    files = sorted(CACHE_DIR.glob("*.html"))
    if not files:
        sys.exit(f"No cached pages found in {CACHE_DIR}")
    for path in files:
        for chunk in CARD_SPLIT.split(path.read_text(encoding="utf-8", errors="replace"))[1:]:
            soup = BeautifulSoup(chunk, "lxml")
            lemma = soup.select_one("span.Entry__Lemma")
            yield path.name, (lemma.get_text(strip=True) if lemma else "?"), soup


def list_unused() -> None:
    counts, entries, samples, total = Counter(), Counter(), {}, 0
    for _, lemma, soup in cards():
        total += 1
        seen = set()
        for el in soup.find_all(class_=True):
            for cls in el.get("class", []):
                if cls in KNOWN:
                    continue
                counts[cls] += 1
                if cls not in seen:
                    seen.add(cls)
                    entries[cls] += 1
                    samples.setdefault(cls, (lemma, re.sub(r"\s+", " ", el.get_text()).strip()[:90]))
    print(f"Entries scanned: {total:,}\n")
    if not counts:
        print("Every class in the cached pages is one that parse.py already uses.")
        return
    print(f"{'class':<38}{'entries':>8}{'uses':>7}   sample (entry: text)")
    for cls, n in counts.most_common():
        lemma, text = samples[cls]
        print(f"{cls:<38}{entries[cls]:>8,}{n:>7,}   {lemma}: {text!r}")


def find(text: str, limit: int = 3) -> None:
    needle, shown = text.lower(), 0
    for name, lemma, soup in cards():
        hits = [p for p in soup.find_all("p") if needle in re.sub(r"\s+", " ", p.get_text(" ")).lower()]
        if not hits:
            continue
        shown += 1
        print(f"\n=== entry {lemma!r}  ({name}) ===")
        for p in hits[:2]:
            print(str(p)[:1500])
        if shown >= limit:
            break
    if not shown:
        print(f"No paragraph containing {text!r} was found in the cached pages.")


def show_class(name: str, limit: int) -> None:
    compact = lambda el, n: re.sub(r"\s+", " ", str(el)).strip()[:n]
    values, examples, entries = Counter(), [], set()
    for file_name, lemma, soup in cards():
        for el in soup.find_all(class_=name):
            values[re.sub(r"\s+", " ", el.get_text()).strip()] += 1
            entries.add((file_name, lemma))
            if len(examples) < limit:
                examples.append((lemma, file_name, el))
    if not values:
        print(f"No element with the class {name!r} was found.")
        return
    print(f"{name}: {sum(values.values()):,} uses in {len(entries):,} entries")
    print(f"{len(values):,} distinct values; the most common:")
    for text, n in values.most_common(15):
        print(f"  {n:>6,}  {text[:100]!r}")
    print("\nExamples (the element, then the markup around it):")
    for lemma, file_name, el in examples:
        print(f"\n  entry {lemma!r} ({file_name})")
        print("    element: ", compact(el, 300))
        print("    parent:  ", compact(el.parent, 500))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--find", metavar="TEXT", help="show the HTML around this text")
    ap.add_argument("--class", dest="class_name", metavar="NAME", help="show what one HTML class holds")
    ap.add_argument("--limit", type=int, default=3, help="entries to show with --find / --class")
    args = ap.parse_args()
    if args.find:
        find(args.find, args.limit)
    elif args.class_name:
        show_class(args.class_name, args.limit)
    else:
        list_unused()


if __name__ == "__main__":
    main()