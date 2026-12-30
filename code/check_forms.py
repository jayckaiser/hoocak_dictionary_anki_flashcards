"""Show the HTML of conjugation forms that did not make it into the parsed output.
Offline. Run from the repo root:  python code/check_forms.py

Two kinds of problem are reported:
  1. an InflectedForm span with NO label ("First Singular" etc.)
  2. a labeled form that was found but not captured (usually because no word follows it)
"""
import re
import sys

sys.path.insert(0, "code")
from inspect_html import cards
from notes import extract_notes

SHOW = 4  # entries to print for each kind of problem

unlabeled, dropped = [], []
for name, lemma, soup in cards():
    spans = soup.select("span.InflectedForm")
    labels = soup.select("span.InflectedForm__FormType")
    no_label = [el for el in spans if not el.select_one("span.InflectedForm__FormType")]
    if no_label:
        unlabeled.append((lemma, name, no_label))
    if len(extract_notes(soup)["forms"]) < len(labels):
        dropped.append((lemma, name, spans))

compact = lambda el: re.sub(r"\s+", " ", str(el)).strip()[:400]

print(f"{len(unlabeled)} entries have an InflectedForm with no label")
print(f"{len(dropped)} entries have a labeled form that was not captured\n")

print("=== 1. NO LABEL (the span itself, then the paragraph around it) ===")
for lemma, name, els in unlabeled[:SHOW]:
    print(f"\n{lemma!r} ({name})")
    for el in els:
        print("  span:     ", compact(el))
        para = el.find_parent("p")
        print("  paragraph:", compact(para) if para is not None else "(not inside a <p>)")

print("\n\n=== 2. LABELED BUT NOT CAPTURED (every InflectedForm in the entry) ===")
for lemma, name, spans in dropped[:SHOW]:
    print(f"\n{lemma!r} ({name})")
    for el in spans:
        print("  ", compact(el))