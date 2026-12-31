# Hoocąk Dictionary → Anki Flashcards
<details>
<summary>A note about AI</summary>

This repo was built using Claude, but is fully human-maintained.
I affirm that this code is not malicious and respects the Ho-Chunk dictionary's Search API.

(This kind of project is my field-of-study; I use AI for convienence and thoroughness.)

</details>

<br>

Scripts that collect entries and example sentences from the [Ho-Chunk Online Dictionary](https://dictionary.hochunk.org) and convert them into files that can be imported into [Anki](https://apps.ankiweb.net/), a free, open-source spaced-repetition flashcard program. The goal is a personal study deck for a Hoocąk learner: one flashcard per vocabulary entry and one flashcard per example sentence.

**This repository contains code only.** It does not contain dictionary content, and nothing here grants any rights to it. The dictionary and its contents belong to the Ho-Chunk Nation (see [Acknowledgments](#acknowledgments)).

## Permission and respectful use

- The Hoocąk Waaziija Haci Language Division has confirmed that using the online dictionary for personal language learning is acceptable under the Ho-Chunk Language & Culture Code.
- Discussion of the project is ongoing with the Division's staff, and collection is paused until that conversation concludes.
- The scripts are built to minimize the load on the Nation's servers (see [Safeguards](#safeguards)).
- No data is published in the package.

## How the dictionary site works

The dictionary is a single-page app. The page at `#/L/<prefix>/<offset>` loads its results from one endpoint:

```
POST https://dictionary.hochunk.org/index.php/Search
lang=L&word=<prefix>&token=7&page=<offset>
```

- `word` is a prefix, and the site's alphabet bar defines 39 active prefix groups (for example `a`, `aa`, `ą`, `ąą`, `k`, `k’`, ...). Note that groups do not overlap: `a` does not return `aa` or `ą` entries.
- `page` is a row offset in steps of 25.
- The response is an HTML fragment with up to 25 entries and a pagination `<nav>` whose links carry `data-ci-pagination-page` values.

## Pipeline

The work happens in three stages. Only the first two touch the network.

| Script | Network? | What it does |
|---|---|---|
| `survey.py` | Yes | Requests page 1 of each of the 39 prefix groups and reports how many pages each has. Reports the exact request count for the full job. |
| `fetch.py` | Yes | Requests the remaining pages, in capped batches. |
| `audio.py` | Yes | Requests the audio samples for vocab and examples, in capped batches. |
| `parse.py` | **No** | Reads the cached HTML and writes the output files. Safe to re-run freely. |

### Setup

```bash
pip install -r requirements.txt
```

Open `survey.py` and set `CONTACT` to your own email address. It is included in the User-Agent of every request so the site's operators can reach you.

### Usage

Outputs go to `raw/` and `out/` subfolders under the current directory.

```bash
python code/survey.py                 # 1 request per prefix group; asks before sending

python code/fetch.py --dry-run        # show what remains; calls nothing
python code/fetch.py                  # test run: at most 3 requests by default
python code/fetch.py --max 100        # up to 100 requests this run

python code/audio.py --dry-run        # show what remains; calls nothing
python code/audio.py                  # test run: at most 3 requests by default
python code/audio.py --max 100        # up to 100 requests this run

python code/parse.py                  # offline: build the output files
```

### Safeguards

- **Every response is cached** in `raw/`. A page is never requested twice, and every script can be stopped and resumed at any time.
- **One request at a time**, with a 10 second pause between them.
- **No retries.** Any non-200 response or network error stops the script.
- **Checked before caching.** `fetch.py` stops if a page is empty, repeats entry IDs already seen (a sign the site's paging isn't working), or isn't a full 25 entries when it isn't the last page.
- **Confirmation first.** Each script states how many requests it will send and waits for a yes.
- **Honest identification.** Requests carry a descriptive User-Agent with a contact address, not a browser's.
- **No audio downloaded.** Audio links are recorded in the data, but no audio files are requested.

## Output files

`parse.py` writes two files to `out/`.

### `corpus.jsonl`

The complete record: one JSON object per line, one line per dictionary entry.

| Field | Description |
|---|---|
| `entry_id` | The dictionary's numeric ID for the entry |
| `lemma` | The headword, exactly as shown (including any `-` or `=` marker) |
| `pos` | Part of speech |
| `definition` | English definition (multiple senses are numbered) |
| `domains` | List of semantic domains |
| `variants` | List of variant forms |
| `notes` | Notes text, if any |
| `kind` | `word`, or `affix/clitic` for entries marked with `-` or `=` |
| `audio_male`, `audio_female` | Links to audio files (not downloaded) |
| `examples` | List of `{hoocak, english, audio}` objects |

### `cards.tsv`

Vocabulary entries and example sentences are flattened into one UTF-8, tab-separated file for import into a shared Anki note type. Each row has these fields:

`entry_id`, `parent_id`, `Learnable`, `Definition`, `pos`, `domains`, `kind`, `variants`, `Extra`, `tags`, `Audio`

Rows are ordered as each vocabulary entry followed immediately by its example sentences. A vocabulary row has an empty `parent_id`; each example row gets a unique ID formed from the entry ID and a counter (for example `686748-1`) and has its parent entry ID in `parent_id`. Fields not used for a particular row type are blank. The example's `Extra` repeats the parent lemma and definition.

The file begins with `#` header lines that Anki 2.1.54+ reads to set the separator, HTML handling, unique-ID column, tags column, and field names. Set `ANKI_HEADERS = False` at the top of `parse.py` for older versions.

### Sample files
 
The [`samples/`](samples/) folder holds small synthetic examples of both output files so you can see the format without running anything.
**They contain synthetic placeholder data only. No real dictionary content is included.**
They show:
 
- a regular entry with two example sentences and a variant,
- an affix entry (the `-` marker, with `kind` set to `affix/clitic`),
- an entry with two numbered senses and no example sentences.

## Importing into Anki

1. Create one shared note type with fields matching the `cards.tsv` columns above.
2. In Anki, choose **File → Import** and select `cards.tsv`, then choose the shared note type and a deck.
3. Check the column-to-field mapping and import.

The first column acts as each note's unique ID, so re-importing a corrected file updates existing notes without duplicating them or losing review history. When switching from the former separate files, ensure the shared note type's fields and templates are configured before importing.

## Known limitations

- The parser was written against a small number of sample entries (a plain noun, an affix, and an entry with variants). Entries with different structures, such as multiple numbered senses, may need adjustments. The parser prints warnings for anything it cannot read.
- Example sentences are attached to an entry as a whole, not to a particular sense of it.
- The prefix list is copied from the site's alphabet bar. If the site changes, the scripts may stop working.
- The scripts depend on the site's current HTML and endpoint, which could change without notice.

## Status and plans

- [x] Survey, fetch, and parse scripts
- [x] Complete collection (paused pending conversation with the Language Division)
- [x] Audio collection and addition to card templates
- [x] Anki note types and card templates
- [ ] Optional learner-level tagging, so that core vocabulary and sentences can be studied first

## Feedback and corrections

Corrections are very welcome, especially from Hoocąk language staff.
If the scripts introduced an error into the data, please open an issue or contact the maintainer.

## Acknowledgments

The Ho-Chunk Online Dictionary was made possible by the Ho-Chunk Nation, including the Hoocąk Waaziija Haci Language Division, with The Language Conservancy as a technical partner.
All dictionary content belongs to the Ho-Chunk Nation. See the dictionary's own Acknowledgements page for full credits.

## License

The code in this repository is released under the MIT License.

The license covers the code only. It does not cover the content of the Ho-Chunk Online Dictionary, which belongs to the Ho-Chunk Nation. Using this code does not grant permission to collect, use, or share that content, and anyone running it is responsible for following the Nation's terms and guidance.