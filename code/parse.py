#!/usr/bin/env python3
"""
Parse: turns the cached HTML in ./raw/html into Anki-ready files. Works entirely
offline; it never contacts the website, so it can be re-run as often as
necessary to fix or refine the parsing.

Usage:   python code/parse.py
Outputs (in ./out/):
    cards.tsv      vocabulary entries and their example sentences, interleaved
    corpus.jsonl   lemma payloads, including example sentences and audio URLs

TSV columns (no header row; Anki reads the #columns line instead):
    cards:    entry_id, parent_id, Learnable, Definition, pos, domains, kind,
              variants, Extra, Choices, tags, Audio
"""
import csv
import html
import json
import random
import re
import sys
import textwrap
import unicodedata
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup, Comment, NavigableString

from audio import sound_tag
from notes import extract_notes
from survey import PREFIXES, CACHE_DIR, OUT_DIR


ANKI_HEADERS = True  # '#...' lines read by Anki 2.1.54+; set False for older Anki

FILE_RE = re.compile(r"^L_(.+)_(\d+)\.html$")
CARD_SPLIT = re.compile(r"""<div class=['"]card['"]\s*>""")
MODAL_RE = re.compile(r'openModal\("([^"]*)",\s*"(\d+)"\)')

CARD_COLS = [
    "entry_id", "parent_id", "Learnable", "Definition", "pos", "domains",
    "kind", "variants", "Extra", "Choices", "tags", "Audio"
]
CHOICE_COUNT = 6  # Includes the correct answer.


def clean(s: str) -> str:
    """Collapse whitespace and remove stray space before punctuation."""
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"\s+([,;:.!?])", r"\1", s)


def make_tag(value: str) -> str:
    """Anki tags can't contain spaces, so turn every run of characters that
    isn't a letter, digit, underscore, or hyphen into a single underscore."""
    value = unicodedata.normalize("NFC", value).strip()
    return re.sub(r"[^\w-]+", "_", value).strip("_")


def text_of(node) -> str:
    return clean(node.get_text()) if node is not None else ""


def choice_label(lemma: str) -> str:
    """Choice buttons omit the homonym superscript displayed separately in cards."""
    return re.sub(r"<sup>.*?</sup>", "", lemma, flags=re.IGNORECASE).strip()


def make_choice_options(entries: list) -> dict:
    """Create a stable set of up to five distinct vocabulary distractors per entry."""
    pool_by_key = {}
    for entry in entries:
        label = choice_label(entry["lemma"])
        key = unicodedata.normalize("NFC", label).casefold()
        if key and "|" not in label:
            pool_by_key.setdefault(key, label)

    pool = list(pool_by_key.items())
    random.Random("hoocak-choice-pool-v1").shuffle(pool)
    pool_index = {key: index for index, (key, _) in enumerate(pool)}
    options_by_entry = {}

    for entry in entries:
        answer_key = unicodedata.normalize("NFC", choice_label(entry["lemma"])).casefold()
        start = pool_index.get(answer_key)
        distractors = []
        if start is not None:
            for offset in range(1, len(pool)):
                key, label = pool[(start + offset) % len(pool)]
                if key != answer_key:
                    distractors.append(label)
                    if len(distractors) == CHOICE_COUNT - 1:
                        break
        options_by_entry[entry["entry_id"]] = "|".join(distractors)

    return options_by_entry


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
    """ Note that all comments in this section were written by AI.
        I have not reviewed the logic in this function.
    """
    soup = BeautifulSoup(chunk, "lxml")

    # --- Find the entry's numeric ID -------------------------------------
    # Every card has "Leave a Comment" icons whose onclick looks like
    # openModal("aa", "684570"): the headword and the dictionary's ID for the
    # entry. We scan every tag with such an onclick and pull out the ID
    # (group 2 of MODAL_RE) from the first one that matches. The ID appears
    # twice per card, so stopping at the first is enough. BeautifulSoup has
    # already decoded &quot; into real quotes, which is what the regex expects.
    entry_id = None
    for tag in soup.find_all(attrs={"onclick": re.compile("openModal")}):
        if m := MODAL_RE.search(tag["onclick"]):
            entry_id = m.group(2)
            break

    # --- Headword, plus a check that the card is usable ------------------
    # The headword lives in span.Entry__Lemma. text_of() joins its text and
    # collapses stray whitespace. Without an ID or a headword we can't build a
    # meaningful row, so we log a warning and return None. The caller then
    # skips this card instead of writing a broken row.
    lemma = text_of(soup.select_one("span.Entry__Lemma"))
    if not entry_id or not lemma:
        warnings.append(f"{where}: card without id/lemma skipped")
        return None

    # --- Part of speech --------------------------------------------------
    # "noun", "adverb", "affix", etc. If the span is missing, text_of()
    # returns an empty string rather than failing.
    pos = text_of(soup.select_one("span.Entry__PartOfSpeech"))

    # --- Definitions -----------------------------------------------------
    # The site wraps each numbered sense in span.Sense, and a sense can hold
    # several glosses (span.Definition__Definition), such as "arm" and
    # "appendage, tentacle". For each sense we gather its non-empty glosses
    # and join them with "; ", so each sense becomes one string.
    senses = []
    for sense in soup.select("span.Sense"):
        defs = [text_of(d) for d in sense.select("span.Definition__Definition")]
        defs = [d for d in defs if d]
        if defs:
            senses.append("; ".join(defs))
    # Fallback: if an entry has no span.Sense wrapper at all, take every
    # gloss on the card directly.
    if not senses:
        senses = [d for d in (text_of(x) for x in soup.select("span.Definition__Definition")) if d]

    # One sense stays as plain text. Several senses are numbered
    # ("1. ... 2. ...") so they stay distinguishable in a single field.
    definition = senses[0] if len(senses) == 1 else " ".join(f"{i}. {s}" for i, s in enumerate(senses, 1))
    if not definition:
        warnings.append(f"{where}: entry {entry_id} ({lemma}) has no definition")

    # --- Domains, variants, and notes ------------------------------------
    # domains: every semantic-domain label on the card (an entry can have more
    #   than one, such as "Physical Spatial" and "Psychic Cognition").
    # variants: for each "Variant:" block, take only the word forms (the
    #   span.wordclickL elements), so the "Variant:" label text is left out.
    # notes: extracted text from different elements in the HTML (see `notes.py`).
    domains = [text_of(x) for x in soup.select("span.SemanticDomain__SemDomLabel")]
    variants = [text_of(w) for v in soup.select("span.VariantForm") for w in v.select("span.wordclickL")]
    
    extra = extract_notes(soup)
    notes = extra["text"]

    # --- Example sentences -----------------------------------------------
    # Each example's Hoocąk sentence sits in a span.Example. Its English
    # translation and audio are siblings of that span, not children, so we
    # climb to the enclosing <p> to reach all three.
    examples = []
    for ex in soup.select("span.Example"):
        p = ex.find_parent("p")
        if p is None:
            continue
        # The span's text starts with a "•" bullet, which we strip off.
        hoocak = clean(ex.get_text()).lstrip("\u2022").strip()
        # English: gathers every text node after the empty
        # span.Example__Translation marker. This keeps the commas that sit
        # between the word spans, which joining span text alone would lose.
        english = strings_after_marker(p)
        # Audio link for the sentence, or None if there isn't one.
        audio = audio_src(p.select_one("span.Audio"))
        # Flag an example missing either side so we can check it by hand.
        if not hoocak or not english:
            warnings.append(f"{where}: entry {entry_id} ({lemma}) has an example with "
                            f"empty {'Hoocak' if not hoocak else 'English'} text")
        examples.append({"hoocak": hoocak, "english": english, "audio": audio})

    # Prepare missing attributes in returned payload.
    if lemma.startswith("-") or "affix" in pos.lower():
        kind = "affix"
    elif lemma.startswith("="):
        kind = "clitic"
    else:
        kind = "word"

    tags = []
    if pos_tag := make_tag(pos):
        tags.append(f"pos::{pos_tag}")
    tags.append(f"kind::{make_tag(kind)}")
    for d in dict.fromkeys(domains):  # de-duplicated, order kept
        if domain_tag := make_tag(d):
            tags.append(f"domain::{domain_tag}")

    # Apply homonym superscripts to the lemma for disambiguation
    if (homonym_superscript := extra["homonym"]):
        lemma = f"{lemma}<sup>{homonym_superscript}</sup>"

    return {
        "entry_id": entry_id,
        "lemma": lemma,
        "pos": pos,
        "definition": definition,
        "domains": domains,
        "variants": variants,
        "notes": notes,
        "forms": extra["forms"],
        "notes_html": extra["html"],
        "kind": kind,
        "tags": tags,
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


def write_tsv(path: Path, cols: list, rows: list) -> None:
    """ Shared write method for both vocab and example sentences """
    with path.open("w", newline="", encoding="utf-8") as f:
        if ANKI_HEADERS:
            header_str = "\t".join(cols)
            
            f.write(textwrap.dedent(f"""\
            #separator:tab
            #html:true
            #notetype:Memrise (Lτ) Hoocak
            #guid column: {cols.index('entry_id') + 1}
            #columns:{header_str}
            #tags column:{cols.index('tags') + 1}
            """))
        
        w = csv.writer(f, delimiter="\t", quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
        for r in rows:
            w.writerow(r)


def main() -> None:
    # Sort cached files into Hoocak alphabetical order.
    files = sorted((p for p in CACHE_DIR.glob("*.html") if FILE_RE.match(p.name)), key=sort_key)
    if not files:
        sys.exit(f"No cached pages found in {CACHE_DIR}.")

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

    # Format the outputs as JSONL payloads and TSV flashcards
    OUT_DIR.mkdir(exist_ok=True)

    card_rows = []
    example_count = 0
    choice_options = make_choice_options(entries)
    for e in entries:
        # Vocabulary and example notes share one Anki note type and field set.
        esc = lambda t: html.escape(t, quote=False)  # Escape if HTML is applied
        card_rows.append([
            e["entry_id"], "", e["lemma"], esc(e["definition"]),
            esc(e["pos"]), esc("; ".join(e["domains"])), e["kind"],
            esc(", ".join(e["variants"])),
            e["notes_html"], choice_options[e["entry_id"]], " ".join(e["tags"]),
            sound_tag(e["audio_male"]) + sound_tag(e["audio_female"]),  # Merge male and female audio samples.
        ])

        # Keep each entry's examples immediately after its vocabulary row.
        for idx, ex in enumerate(e["examples"], 1):
            card_rows.append([
                f"{e['entry_id']}-{idx}", e["entry_id"], ex["hoocak"], ex["english"],
                "", "", "", "",
                f"<b>{e['lemma']}</b>: {esc(e['definition'])}", "", " ".join(e["tags"]),
                sound_tag(ex["audio"]),
            ])
            example_count += 1

    # Write all files to disk.
    write_tsv(OUT_DIR / "cards.tsv", CARD_COLS, card_rows)
    with (OUT_DIR / "corpus.jsonl").open("w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    # ---- Summary ----
    warnings_str = "\n        ".join(f"  - {w}" for w in warnings)  # required to be defined outside summary f-string below

    summary = textwrap.dedent(f"""\
        Files parsed:        {len(files)}
        Entries:             {len(entries)}
          affixes/clitics:   {sum(e['kind'] != 'word' for e in entries)}
        Example sentences:   {example_count}
        Duplicate IDs skipped: {dup_ids}
        Warnings:            {len(warnings)}
        {warnings_str}

        Wrote {OUT_DIR}/cards.tsv, {OUT_DIR}/corpus.jsonl
    """)
    sys.stdout.write(summary)
    sys.stdout.flush()


if __name__ == "__main__":
    main()
