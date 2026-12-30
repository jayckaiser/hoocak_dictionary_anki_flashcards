#!/usr/bin/env python3
"""
Extract the extra information on a dictionary card that parse.py used to drop, and
format it as the card's Notes. Used by parse.py; offline, no dependencies beyond
BeautifulSoup.

What it reads (class names as they appear in the cached pages):
    InflectedForm / __FormType      "First Singular", "Second Singular", ... and the form
    Entry__ConjugationClass         "Class:1"
    VariantForm__ConjugationClass   conjugation class of a variant form
    Entry__Morphology               "[ąąk-re]"
    Entry__HomonymNumber            tells apart entries with the same headword
    Notes__GrammaticalNote, __PlantUsageNote, __DisplayNote, __FormationNote,
    __DialectNote, __DerivationNote, __BiologicalNote     (any Notes__* class works)
    plain text directly inside span.Notes

The word after a form label is found by position: everything after the label up to the
next form label (or the end of its paragraph / the next section). This does not depend
on how the page's tags happen to be nested, which matters because the dictionary's HTML
has stray and unclosed tags.

extract_notes(soup) returns:
    forms   [{"label": "First Singular", "value": "..."}]   (structured)
    items   [(label, value), ...]   everything below, in display order
    text    "Label: value | Label: value"                   (plain text)
    html    "<b>Label:</b> value<br><b>Label:</b> value"    (for Anki with #html:true)

Not captured (unclear what they mean):
* Entry__Metaphony: {'+': 157, '-': 148, '+/-': 13, '?': 2}
* Audio__Notes: 125 uses in 71 entries
* References: 5 uses in 2 entries (all "wawiksi": "to overindulge, drunkard')
* Entry__GrammaticalLabel: 4 uses in 4 entries ('hija + ho-verb contractions)
* Entry__UsageLabel: 1 use in 1 entry: {"hahaįk hawįc (too light)": "(MR)"}
* Sense__UsageLabel: 1 use in 1 entry: {"caazuke" (butternut): "(tree nut)"}
"""

import html
import re

from bs4 import Comment, NavigableString

# Tags that start a new section, so a form's words stop there.
STOP_CLASSES = {"InflectedForm", "InflectedForm__FormType", "Example", "VariantForm",
                "SemanticDomain", "Sense", "Notes", "References"}

UNLABELED_FORM_LABEL = "Other form"   # for a form that has words but no "First Singular"-style label

# Labels you decide on for specific unlabeled forms, once checked against a reference.
# The key is the form's text exactly as it appears in the data.
# Anything not listed here is labeled UNLABELED_FORM_LABEL.
FORM_LABEL_OVERRIDES = {
    "hirahi rooragųxjį": "Second Singular",
    "saįkregi ha’ų": "First Singular",
}

NOTE_LABELS = {
    "Notes__GrammaticalNote": "Grammar",
    "Notes__PlantUsageNote": "Plant use",
    "Notes__DisplayNote": "Note",
    "Notes__FormationNote": "Formation",
    "Notes__DialectNote": "Dialect",
    "Notes__DerivationNote": "Derivation",
    "Notes__BiologicalNote": "Latin name",
}


def clean(s: str) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return re.sub(r"\s+([,;:.!?])", r"\1", s)


def classes(el) -> list:
    return (el.get("class") or []) if hasattr(el, "get") else []


def inflected_forms(soup) -> list:
    """Conjugation forms as [{"label", "value"}].

    Normally each form is a well-formed <span class="InflectedForm"> holding its own
    label and words, and its value is simply that span's text. If a span holds several
    labels (a badly nested page), the value is instead found by position: everything
    after the label up to the next form or section. Empty forms are skipped, trailing
    commas are trimmed, and a form with words but no label is kept as an "Other form"."""
    forms = []
    for label_el in soup.select("span.InflectedForm__FormType"):
        form_el = label_el.find_parent("span", class_="InflectedForm")
        if form_el is not None and len(form_el.select("span.InflectedForm__FormType")) == 1:
            parts = [str(t) for t in form_el.strings if label_el not in t.parents]
        else:
            paragraph = label_el.find_parent("p")
            parts = []
            for node in label_el.next_elements:
                if label_el in node.parents:
                    continue                                  # the label's own text
                if paragraph is not None and paragraph not in node.parents:
                    break                                     # left the paragraph
                if isinstance(node, NavigableString):
                    if not isinstance(node, Comment):
                        parts.append(str(node))
                elif STOP_CLASSES & set(classes(node)):
                    break                                     # next form or next section
        value, label = clean("".join(parts)).strip(" ,;"), clean(label_el.get_text())
        if label and value:
            forms.append({"label": label, "value": value})

    for form_el in soup.select("span.InflectedForm"):          # words without a label
        if not form_el.select_one("span.InflectedForm__FormType"):
            if value := clean(form_el.get_text()).strip(" ,;"):
                forms.append({"label": FORM_LABEL_OVERRIDES.get(value, UNLABELED_FORM_LABEL),
                              "value": value})
    return forms


def camel_to_words(name: str) -> str:
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.replace("Notes__", "")).split()
    words = [w for w in words if w.lower() != "note"] or words
    return " ".join(words).capitalize()


def note_items(soup) -> list:
    items = []
    for el in soup.select('[class*="Notes__"]'):
        tokens = [c for c in classes(el) if c.startswith("Notes__")]
        if not tokens or any(c.startswith("Notes__") for p in el.parents for c in classes(p)):
            continue                                      # not a note, or nested inside one
        value = clean(el.get_text())
        value = re.sub(r"^[A-Za-z][A-Za-z ]{1,30}:\s*", "", value)   # the displayed "Label:"
        value = re.sub(r"^[;,\s]+", "", value)
        if value:
            items.append((NOTE_LABELS.get(tokens[0]) or camel_to_words(tokens[0]), value))
    return items


def free_note_text(soup) -> str:
    """Text placed directly inside span.Notes, outside any Notes__* sub-field."""
    def in_subfield(string) -> bool:
        return any(c.startswith("Notes__") for p in string.parents for c in classes(p))
    return clean(" ".join(s for el in soup.select("span.Notes") for s in el.strings
                          if not in_subfield(s)))


def extract_notes(soup) -> dict:
    forms = inflected_forms(soup)
    items = {f["label"]: f["value"] for f in forms}

    el = soup.select_one("span.Entry__ConjugationClass")
    if el is not None and (v := re.sub(r"(?i)^\s*class\s*:?\s*", "", clean(el.get_text()))):
        items["Conjugation class"] = v
    variant_classes = [re.sub(r"(?i)^\s*class\s*:?\s*", "", clean(e.get_text()))
                       for e in soup.select("span.VariantForm__ConjugationClass")]
    if variant_classes := [v for v in dict.fromkeys(variant_classes) if v]:
        items["Variant class"] = ", ".join(variant_classes)
    for css, label in (("span.Entry__Morphology", "Morphology"), ("span.Entry__HomonymNumber", "Homonym")):
        el = soup.select_one(css)
        if el is not None and clean(el.get_text()):
            items[label] = clean(el.get_text())

    items.update(dict(note_items(soup)))
    if free := free_note_text(soup):
        items["Note"] = free 

    # Separate Homonym so that it appears in the lemma name as superscript.
    # Remove Homonym from the notes.
    homonym = items.pop("Homonym", None)

    return {
        "forms": forms,
        "items": items,
        "homonym": homonym,
        "text": " | ".join(f"{label}: {value}" for label, value in items.items()),
        "html": "<br>".join(f"<b>{html.escape(label, quote=False)}:</b> "
                            f"{html.escape(value, quote=False)}" for label, value in items.items()),
    }