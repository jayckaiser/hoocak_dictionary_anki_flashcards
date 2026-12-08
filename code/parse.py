#!/usr/bin/env python3
"""
Parse: turns the cached HTML in ./raw/ into Anki-ready files. Works entirely
offline; it never contacts the website, so it can be re-run as often as
necessary to fix or refine the parsing.

Usage:   python code/parse.py
Outputs (in ./out/):
    vocab.tsv      one row per dictionary entry
    examples.tsv   one row per example sentence (linked to its entry)
    corpus.jsonl   lemma payloads, including example sentences and audio URLs

TSV columns (no header row; Anki reads the #columns line instead):
    vocab:    entry_id, lemma, pos, definition, domains, variants, notes, kind
    examples: example_id, entry_id, hoocak, english, lemma, definition
"""
import csv
import json
import re
import sys
import textwrap
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup, Comment, NavigableString

from survey import PREFIXES

RAW = Path("raw")
OUT = Path("out")
ANKI_HEADERS = True  # '#...' lines read by Anki 2.1.54+; set False for older Anki

FILE_RE = re.compile(r"^L_(.+)_(\d+)\.html$")
CARD_SPLIT = re.compile(r"""<div class=['"]card['"]\s*>""")
MODAL_RE = re.compile(r'openModal\("([^"]*)",\s*"(\d+)"\)')

VOCAB_COLS = ["entry_id", "lemma", "pos", "definition", "domains", "variants", "notes", "kind"]
EX_COLS = ["example_id", "entry_id", "hoocak", "english", "lemma", "definition"]


def clean(s: str) -> str:
    """Collapse whitespace and remove stray space before punctuation."""
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"\s+([,;:.!?])", r"\1", s)


def text_of(node) -> str:
    return clean(node.get_text()) if node is not None else ""


def strings_after_marker(p) -> str:
    """English translation: every text node after the empty Example__Translation
    marker. Commas sit between the word spans, so span text alone would lose them."""
    parts, started = [], False
    for d in p.descendants:
        if getattr(d, "name", None) == "span" and "Example__Translation" in (d.get("class") or []):
            started = True
            continue
        if started and isinstance(d, NavigableString) and not isinstance(d, Comment):
            parts.append(str(d))
    return clean("".join(parts))


def audio_src(node):
    """ Extract audio source URL for future potential retrieval """
    a = node.select_one("audio") if node is not None else None
    return a.get("src") if a is not None and a.get("src") else None


def parse_card(chunk: str, warnings: list, where: str):
    soup = BeautifulSoup(chunk, "lxml")

    entry_id = None
    for tag in soup.find_all(attrs={"onclick": re.compile("openModal")}):
        m = MODAL_RE.search(tag["onclick"])
        if m:
            entry_id = m.group(2)
            break
    lemma = text_of(soup.select_one("span.Entry__Lemma"))
    if not entry_id or not lemma:
        warnings.append(f"{where}: card without id/lemma skipped")
        return None

    pos = text_of(soup.select_one("span.Entry__PartOfSpeech"))

    senses = []
    for sense in soup.select("span.Sense"):
        defs = [text_of(d) for d in sense.select("span.Definition__Definition")]
        defs = [d for d in defs if d]
        if defs:
            senses.append("; ".join(defs))
    if not senses:
        senses = [d for d in (text_of(x) for x in soup.select("span.Definition__Definition")) if d]
    definition = senses[0] if len(senses) == 1 else " ".join(f"{i}. {s}" for i, s in enumerate(senses, 1))
    if not definition:
        warnings.append(f"{where}: entry {entry_id} ({lemma}) has no definition")

    domains = [text_of(x) for x in soup.select("span.SemanticDomain__SemDomLabel")]
    variants = [text_of(w) for v in soup.select("span.VariantForm") for w in v.select("span.wordclickL")]
    notes = text_of(soup.select_one("span.Notes"))

    examples = []
    for ex in soup.select("span.Example"):
        p = ex.find_parent("p")
        if p is None:
            continue
        hoocak = clean(ex.get_text()).lstrip("\u2022").strip()
        english = strings_after_marker(p)
        audio = audio_src(p.select_one("span.Audio"))
        if not hoocak or not english:
            warnings.append(f"{where}: entry {entry_id} ({lemma}) has an example with "
                            f"empty {'Hoocak' if not hoocak else 'English'} text")
        examples.append({"hoocak": hoocak, "english": english, "audio": audio})

    return {
        "entry_id": entry_id,
        "lemma": lemma,
        "pos": pos,
        "definition": definition,
        "domains": domains,
        "variants": variants,
        "notes": notes,
        "kind": "affix/clitic" if lemma.startswith(("-", "=")) or "affix" in pos.lower() else "word",
        "audio_male": audio_src(soup.select_one("span.Entry__AudioMale")),
        "audio_female": audio_src(soup.select_one("span.Entry__AudioFemale")),
        "examples": examples,
    }


def sort_key(path: Path):
    """ Custom sort to ensure records are written in Hoocak dictionary order """
    m = FILE_RE.match(path.name)
    prefix, offset = (unquote(m.group(1)), int(m.group(2))) if m else (path.name, 0)
    idx = PREFIXES.index(prefix) if prefix in PREFIXES else 999
    return (idx, prefix, offset)


def write_tsv(path: Path, cols: list, rows: list, guid_note: str) -> None:
    """ Shared write method for both vocab and example sentences """
    with path.open("w", newline="", encoding="utf-8") as f:
        if ANKI_HEADERS:
            f.write("#separator:tab\n#html:false\n#guid column:1\n")
            f.write("#columns:" + "\t".join(cols) + "\n")
        w = csv.writer(f, delimiter="\t", quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
        for r in rows:
            w.writerow(r)


def main() -> None:
    # Sort cached files into Hoocak alphabetical order.
    files = sorted((p for p in RAW.glob("*.html") if FILE_RE.match(p.name)), key=sort_key)
    if not files:
        sys.exit("No cached pages found in ./raw/")

    # Validate each raw output for duplicates and empty text.
    warnings, entries, seen = [], [], set()
    dup_ids = 0
    for path in files:
        raw = path.read_text(encoding="utf-8", errors="replace")
        chunks = CARD_SPLIT.split(raw)[1:]  # split BEFORE parsing: robust to broken HTML nesting
        expected = raw.count("Entry__Lemma")
        got = 0
        for chunk in chunks:
            e = parse_card(chunk, warnings, path.name)
            if e is None:
                continue
            got += 1
            if e["entry_id"] in seen:
                dup_ids += 1
                continue
            seen.add(e["entry_id"])
            entries.append(e)
        if got != expected:
            warnings.append(f"{path.name}: found {expected} lemma spans but parsed {got} entries")

    # Format and write outputs as JSONL payloads and TSV flashcards
    OUT.mkdir(exist_ok=True)

    vocab_rows, ex_rows = [], []
    for e in entries:
        # Write the vocab flashcards...
        vocab_rows.append([
            e["entry_id"], e["lemma"], e["pos"], e["definition"],
            "; ".join(e["domains"]), ", ".join(e["variants"]),
            e["notes"], e["kind"]
        ])

        # And the example sentences...
        # (Note that if more sentences are added later, these indexes will break!)
        for idx, ex in enumerate(e["examples"], 1):
            ex_rows.append([
                f"{e['entry_id']}-{idx}", e["entry_id"],
                ex["hoocak"], ex["english"],
                e["lemma"], e["definition"]
        ])

    write_tsv(OUT / "vocab.tsv", VOCAB_COLS, vocab_rows, "entry_id")
    write_tsv(OUT / "examples.tsv", EX_COLS, ex_rows, "example_id")
    with (OUT / "corpus.jsonl").open("w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    # ---- Summary ----
    warnings_str = "\n        ".join(f"  - {w}" for w in warnings)  # required to be defined outside summary f-string below

    summary = textwrap.dedent(f"""\
        Files parsed:        {len(files)}
        Entries:             {len(entries)}
          affixes/clitics:   {sum(e['kind'] != 'word' for e in entries)}
        Example sentences:   {len(ex_rows)}
        Duplicate IDs skipped: {dup_ids}
        Warnings:            {len(warnings)}
        {warnings_str}

        Wrote {OUT}/vocab.tsv, {OUT}/examples.tsv, {OUT}/corpus.jsonl
    """)
    sys.stdout.write(summary)
    sys.stdout.flush()


if __name__ == "__main__":
    main()
