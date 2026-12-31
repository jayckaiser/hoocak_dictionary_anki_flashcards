"""Build stable multiple-choice distractor lists for vocabulary notes."""
import random
import re
import unicodedata


DEFAULT_OPTION_COUNT = 6


def _choice_label(lemma: str) -> str:
    return re.sub(r"<sup>.*?</sup>", "", lemma, flags=re.IGNORECASE).strip()


def _key(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


def make_choice_options(entries: list, option_count: int = DEFAULT_OPTION_COUNT) -> dict:
    """Prefer distractors sharing any domain; fill remaining slots from all entries."""
    candidates = {}
    entry_keys = {}
    for entry in entries:
        label = _choice_label(entry["lemma"])
        key = _key(label)
        entry_keys[entry["entry_id"]] = key
        if not key or "|" in label:
            continue
        candidate = candidates.setdefault(key, {"label": label, "domains": set()})
        candidate["domains"].update(
            _key(domain.strip()) for domain in entry.get("domains", []) if domain.strip()
        )

    keys_by_domain = {}
    for key, candidate in candidates.items():
        for domain in candidate["domains"]:
            keys_by_domain.setdefault(domain, set()).add(key)

    all_keys = sorted(candidates)
    options_by_entry = {}
    for entry in entries:
        entry_id = entry["entry_id"]
        answer_key = entry_keys[entry_id]
        if answer_key not in candidates:
            options_by_entry[entry_id] = ""
            continue

        matching_keys = set()
        for domain in entry.get("domains", []):
            matching_keys.update(keys_by_domain.get(_key(domain.strip()), ()))
        matching_keys.discard(answer_key)

        same_domain = sorted(matching_keys)
        needed = max(0, option_count - 1)
        rng = random.Random(f"hoocak-choice-{entry_id}")
        selected = rng.sample(same_domain, min(needed, len(same_domain)))
        remaining = needed - len(selected)
        if remaining and all_keys:
            start = rng.randrange(len(all_keys))
            for offset in range(len(all_keys)):
                key = all_keys[(start + offset) % len(all_keys)]
                if key == answer_key or key in matching_keys:
                    continue
                selected.append(key)
                if len(selected) == option_count - 1:
                    break

        options_by_entry[entry_id] = "|".join(candidates[key]["label"] for key in selected)

    return options_by_entry
