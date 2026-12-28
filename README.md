<div align="center">

# legaldown-validator 📐

### The reference implementation of [LegalDown](https://github.com/ForLegalAI/LegalDown)

**Parse, validate, and serialize LegalDown documents, and assemble templates — from the command line or from Python.**

Targets specification **v0.3** · Every diagnostic carries a **stable rule id** · One dependency: PyYAML

</div>

---

## What it does

[LegalDown](https://github.com/ForLegalAI/LegalDown) is an open plain-text standard for legal
documents. This package is the toolkit for working with those documents in code:

📥 **Parses** a `.lgd` file into a typed document model — frontmatter, sections, blocks, parties,
definitions, anchors.

✅ **Validates** it, with the files it is made of, against the specification's rules (§16): broken
cross-references, undefined terms, duplicate identifiers, malformed parties, bad dates and money
values, and more.

📤 **Serializes** the model back to LegalDown source, so you can edit documents programmatically
and write them out again.

🧩 **Assembles** templates (§T7): a template and an answers set in, the finished document out,
byte for byte as the specification defines it.

🏷️ **Names every finding.** Each diagnostic carries the specification's stable rule id (§16.1)
alongside its level and message, so you can suppress one check, escalate another, or gate a
build on exactly the rules you care about.

🖨️ **Rendering** a document to HTML or plain text is the job of
[`legaldown-render`](https://github.com/ForLegalAI/legaldown-render), a separate package built on
this one.

Section numbers such as §16.1 are those of the
[specification](https://github.com/ForLegalAI/LegalDown/blob/main/spec/legaldown-spec.md), and
§T7 and the like those of its companion on
[templates](https://github.com/ForLegalAI/LegalDown/blob/main/spec/legaldown-templates.md).

## Install

```bash
pip install legaldown-validator
```

Python 3.11 or newer. The distribution is named `legaldown-validator`; the import name is
`legaldown`. The package ships a `py.typed` marker, so type checkers use its annotations directly.

Coming from 0.6 (specification 0.2)? See [Moving to 0.7](#moving-to-07).

## Quick start

Given a LegalDown document:

```markdown
---
title: Services Agreement
legaldown: "0.3"
language: en
parties:
  - id: acme
    side: Provider
    type: legal_entity
    legal_name: Acme Corporation
  - id: beta
    side: Client
    type: legal_entity
    legal_name: Beta Industries Inc.
---

# Fees {#fees}

{{party: beta}} shall pay {{party: acme}} {{money: 5000 EUR}} under {{ref: payment-terms}}.

"Services" {{def: services}} means consulting.
```

Validate it:

```bash
legaldown validate contract.lgd
```

```
contract.lgd:18: error: [ref-broken] no section, item or paragraph has the identifier 'payment-terms'
contract.lgd:20: warning: [def-unreferenced] no '{{term:}}' refers to "Services" ('services')

1 error(s), 1 warning(s), 0 info(s)
```

One diagnostic per line, each with its file, line and rule id, in source order. A clean document
reports `No issues found.` and exits `0`.

Diagnostics go to **stdout**; the summary and `No issues found.` go to **stderr**, so
`legaldown validate contracts/ > report.txt` captures the findings alone.

## Command line

```bash
legaldown validate contract.lgd                      # one document
legaldown validate contracts/                        # a whole directory, recursively
legaldown validate --format json contract.lgd        # machine-readable output
legaldown validate --ignore def-unreferenced doc.lgd # mute one rule
legaldown validate --warnings-as-errors doc.lgd      # tighten a CI gate
legaldown validate --final signed-contract.lgd       # nothing left to fill in
legaldown validate --document-root . docs/           # ../ is read within the project, and nothing outside it
legaldown validate --fragment clauses/               # included files, on their own
```

| Option | Effect |
|---|---|
| `--format {text,json}` | Output format (default `text`) |
| `--ignore RULE_ID` | Suppress a rule by its stable id — repeatable |
| `--final` | Check that a document is ready for signature: a remaining placeholder, drafting note, or template construct is an Error, and so is a file that was not read (§16.12) |
| `--document-root DIR` | The directory every file a document refers to must lie within ([below](#the-files-of-a-document)) |
| `--fragment` | Validate each file as an included file or attachment file on its own ([below](#validating-a-fragment)) |
| `--fragment-kind {include,attachment}` | With `--fragment`: which of the two it is (default `include`) |
| `--template` / `--no-template` | With `--fragment`: whether the document that uses it is a template |
| `--warnings-as-errors` | Report Warnings at Error level |
| `--strict` | Exit non-zero on any diagnostic, not just Errors |
| `--quiet` | Drop the trailing summary line |

Directories are searched recursively for `*.lgd`, `*.legaldown`, and `*.legal.md`. Each file found
is checked as a document of its own, and that includes one that another document uses. Name the
main documents, or check a folder that holds only such files with `--fragment`.

**Exit codes:** `0` clean · `1` diagnostics found (Errors, or any diagnostic under `--strict`) ·
`2` a file could not be read.

### JSON output

```json
{
  "legaldown_spec": "0.3",
  "validator_version": "0.7.0",
  "diagnostics": [
    {
      "file": "contract.lgd",
      "rule": "ref-broken",
      "level": "error",
      "line": 18,
      "message": "no section, item or paragraph has the identifier 'payment-terms'",
      "host_dependent": false
    }
  ]
}
```

`file` is the file the finding is in: the document, or a file it is made of. `host_dependent` is
`false` unless `--fragment` found what the including document may settle.

### In CI

```yaml
- run: pip install legaldown-validator
- run: legaldown validate contracts/ --warnings-as-errors
```

### Assembling a template

```bash
legaldown questions template.lgd --answers answers.yaml          # what is asked, given the answers so far
legaldown assemble template.lgd --answers answers.yaml           # the document to stdout
legaldown assemble template.lgd --answers answers.yaml -o out/   # with its files
legaldown assemble template.lgd -i --save-answers a.yaml -o out/ # asked in the terminal, and remembered
```

An answers file is a YAML or JSON map of question ids to texts (§T7.1):

```yaml
forum: courts
vat: true
counterparty: Beta Inc.
fee: 5000 EUR
start: 2026-03-01
```

Each answer is read as it is written, so a boolean question takes `true` or `false`, and not `yes`.
A wrong answer is `answer-invalid`, at its line in the file. A template with an Error, or with a
file that is not read, is refused, and what assembly makes is validated before it is written.

`-i` asks for the answers that are missing, as the questions are reached; there, `yes` and `no` are
understood. The prompts go to standard error. `--save-answers FILE` writes the answers used, with
those typed, also after an interruption; comments in an answers file it replaces are lost. It is
refused for a file that the template names, that assembly writes, or that is there and holds no
answers.

`questions` lists the questions reached, which are unanswered, which stop assembly, and what is
wrong with the answers. `--format json` is `Form.as_dict()`, and `--check` exits 1 for answers that
assembly cannot run with. Otherwise the exit codes are as for `validate`.

## Python API

```python
from legaldown import load, serialize, validate

document = load("contract.lgd")
result = validate(document)

for diagnostic in result.diagnostics:
    print(diagnostic.file, diagnostic.line, diagnostic.level, diagnostic.rule, diagnostic.message)

if result.is_valid:                      # no Error
    print(serialize(document))           # the source text; save(document) writes it to the file
```

`load(path)` reads a UTF-8 file. `parse(text, filename="")` is the same for text that is in no
file: an editor buffer, an HTTP body, a test. Both raise `FrontmatterError` (a `ValueError`, with a
`line`) when the frontmatter cannot be read. With `on_frontmatter_error="keep"` they keep the error
as `document.frontmatter_error` instead, and `validate` reports it (`frontmatter-invalid-yaml`)
together with what is wrong in the body, as the command line does. Such a document cannot be
written out: `serialize`, `save` and `to_dict` raise.

The public API is what `legaldown`, `legaldown.validator`, `legaldown.grammar` and
`legaldown.syntax` export (their `__all__`). Changes are listed in the notes of each
[release](https://github.com/ForLegalAI/legaldown-validator/releases); before 1.0 a minor release
may change the API, a patch release does not. Other modules are internal.

### Working with the result

| `result.…` | Contents |
|---|---|
| `diagnostics` | `Diagnostic(rule, level, message, line, file, host_dependent)`, in document order |
| `is_valid` | True when no Error was reported |
| `errors` / `warnings` / `infos` | Messages by level, taken from `diagnostics` |
| `rules(level=None)` | The set of rule ids present |
| `index` | A `DocumentIndex`: what validating resolved, for a renderer or a UI |

| `result.index.…` | Contents |
|---|---|
| `sections`, `section_lookup` | `SectionIndexEntry(title, identifier, path, level, number, alternative, file)`: the numbered sections of the document, with those of its included files in place, then those of each attachment file; and by identifier. Alternatives that cannot both appear share a number |
| `definition_lookup`, `party_lookup`, `attachment_lookup` | Display text by identifier; an attachment's is its number, or else its title |
| `values` | `dates`, `money`, `durations` and `placeholders`, as written |
| `blanks` | The placeholders by id, each with its type and what it fixes (`Blank`) |
| `is_template` | Whether the document is a template (§T1) |
| `placed_markers` | The `{#id when=…}` markers in body text that apply (`PlacedMarker`) |

Values and markers in the index are as written: check `is_valid` before relying on them.

### The files of a document

`validate` checks a document with its included files (§12.1) and LegalDown attachment files (§12.4)
as one: a `{{ref:}}` into another file resolves, and a finding names the file and the line there.
It also reads the document that `amends.file` names, for the terms it defines (§7.5), and compares
the versions that `translations` links (§14).

- A document from `load` reads its files from its own folder. A document from `parse` has no
  folder and reads none.
- **A path that leads out of the folder, such as `../shared/part.lgd`, is read only with a
  `document_root`**, the directory everything must lie within (§2.3). One that leaves the root,
  also by a symbolic link, is `path-outside-root` and never read.
- `resolve=` reads the files from anywhere else: a function from a path to its text, or `None` for
  a file that is not there. `file_loader(directory, root=None)` is the one for files on disk. The
  paths are normalized (`parts/fees.lgd`); only one that would read as a URI without it keeps its
  `./` (`./fees:v2.lgd`).

```python
validate(document, document_root="/srv/contracts")
validate(document, resolve={"parts/fees.lgd": "The fee is due."}.get)
```

For what a file that was not read could change, nothing is reported as wrong. One Warning,
`check-not-performed`, names those files instead (§17.2).

### Validating a fragment

An included file or attachment file uses parties, questions and terms of the document that includes
it. `validate(document, fragment=True)` checks one on its own, and marks what the document may
settle:

```python
result = validate(load("clauses/payment.lgd"), fragment=True)
own = [d for d in result.diagnostics if not d.host_dependent]
```

`fragment_kind="attachment"` is for an attachment file. `template=True` or `False` says whether the
document is a template; by default the fragment is part of one when it holds a condition or a
`{{choose:}}`. On the command line, `host_dependent` findings do not affect the exit status.

### Reading and editing the document model

`load` and `parse` return a `Document` of plain dataclasses that you can inspect, edit, and write
back out:

```python
from legaldown import load, save

document = load("contract.lgd")
document.metadata.parties[0].legal_name = "Acme Holding"

save(document)                           # to document.path, where load found it
```

- `document.metadata` is the frontmatter: `title`, `parties` (`Party`, with its `Representative`s),
  `attachments`, `amends`, `questions` and so on. What the specification does not name is in the
  `fields` of each.
- `document.preamble` holds the blocks before the first heading, and `document.sections` the
  sections, each with its `blocks`. `document.iter_blocks()` walks them all.
- `document.to_dict()` and `Document.from_dict(data)` round-trip the model through JSON-friendly
  data.
- `document.line_of(section, block)` and `document.layout()` say where a part stands in the file.

`save` replaces the file in one step, or leaves it as it was. `serialize` normalizes formatting,
never content: frontmatter is written as canonical YAML, lists with `-` or `1.`, tables with a pipe
at each end. What the validator reports of a document is what it reports of the document written
back. To edit a file and keep its formatting, change its text at the places the
[tooling API](#tooling-api) gives.

A document changed in code is checked as `serialize` would write it, and its diagnostics have no
line.

### Assembly

```python
from legaldown import load_answers, load_template

template = load_template("nda.lgd")     # reads it, and its files, once
template.questions                      # every question, declared and implicit (§T2)
template.problems                       # why it cannot be assembled, if it cannot

form = template.form(load_answers("answers.yaml"))
form.questions     # the questions reached so far, in order: ask these
form.unanswered    # ... of them, with no valid answer and no default
form.blocking      # ... of those, the decisions: assembly cannot run without them
form.diagnostics   # what is wrong with the answers given
form.ready         # assembly can run
form.complete      # ... and nothing is left blank

result = form.assemble()
if result.ok:
    contract = result.output        # the assembled document
    files = result.files            # its files and translations, by path from the template
for diagnostic in result.diagnostics:
    print(diagnostic.level, diagnostic.rule, diagnostic.message)
```

A form is a snapshot: ask `template.form` for a new one after each answer, as a decision opens or
closes the questions under it. An unanswered value question leaves its blank in the document; an
unanswered decision stops assembly. `parse_template(text)` takes source text, and it and
`load_template` take the `document_root=` of `validate`; `parse_template` also takes `resolve=`.

Answers are texts: `"true"`, `"5000 EUR"`, `"6 months"`, `"2026-03-01"`. A program may also give
`True`, an `int` or a `date`. A `Question` reads what a person types:

```python
answers, skipped = {}, set()
while True:
    form = template.form(answers)
    q = next((q for q in form.questions if q.id not in answers and q.id not in skipped), None)
    if q is None:
        break
    try:
        answer = q.from_text(input(f"{q.prompt or q.id} — enter {q.hint}: "))
    except ValueError as exc:          # says what to enter
        print(exc)
        continue
    if answer is not None:
        answers[q.id] = answer
    elif q not in form.blocking:       # the default applies, or the blank stays
        skipped.add(q.id)
```

`form.as_dict()` is the form as JSON-ready data for a web form, a service or an agent: the
questions with their state, hint and what they accept, and the problems. `result.output_failed` is
true when a valid template and valid answers gave a document with an Error, which is a defect:
please report it.

## Tooling API

Editors, renderers and importers need the language itself. Two modules hand over what the
validator uses, so that a tool and the validator cannot disagree.

**`legaldown.grammar`** needs no document:

| Names | What they are |
|---|---|
| `SPEC_VERSION`, `LEGALDOWN_SUFFIXES`, `is_legaldown` | The specification version; the file name endings of LegalDown source |
| `RULES`, `RENDERER_RULES` | Every rule id with its level; those that only a renderer reports |
| `KNOWN_DIRECTIVES`, `DIRECTIVE_PARAMS`, `PLACEHOLDER_TYPE_PARAMS` | The directives and the parameters of each |
| `VALUE_TYPES`, `DECISION_TYPES` | The types of questions |
| `DURATION_UNITS`, `VALID_DURATION_UNITS`, `KNOWN_CURRENCIES`, `ISO_639_1_CODES`, `DELIMITER_PAIRS` | Units, currencies, languages, and the quotation marks around a defined term |
| `LIST_KINDS`, `PARAGRAPH_KINDS`, `MAX_QUOTE_DEPTH`, `MAX_LIST_DEPTH` | The model's block kinds, and how deep quotes and lists are read |
| `IDENTIFIER_RE`, `is_identifier`, `slugify_identifier`, `generate_identifier` | Identifiers, and the automatic one of a heading (§5.3) |
| `is_number`, `is_valid_iso_date`, `money_problem`, `is_amount_ambiguous`, `duration_problem`, `text_problem` | Checks of values (§10) |
| `parse_condition`, `Condition`, `Questions`, `Presence`, `ALWAYS` | Conditions (§T3), and the reasoning over them (§T4) |

**`legaldown.syntax`** reads source text the way the validator does:

| Names | What they are |
|---|---|
| `SourceFile`, `Section`, `Node`, `Item`, `Text` | A file as sections, blocks and list items, each text with its offsets in the source |
| `scan`, `Inline`, `Link`, `Directive`, `iter_directives`, `is_escaped`, `format_value` | The directives, comments, code and links of a text (§11.4) |
| `read_markers`, `Markers`, `Marker`, `parse_marker`, `format_marker` | `{#id when=…}` markers |
| `iter_document_directives`, `DirectiveLocation`, `collect_source_directives` | Every directive of a document |
| `block_fragments`, `list_fragments`, `text_fragments`, `Fragment`, `ListFragment`, `list_items`, `item_text`, `quote_blocks`, `code_content`, `CodeContent` | The texts of the model's blocks, and what lists, quotes and code hold |
| `is_drafting_note`, `drafting_note_blocks` | Drafting notes (§T6) |
| `collect_definitions`, `DefinitionRef`, `definition_lookup`, `id_term`, `find_definition_anchors`, `DefinitionAnchor` | Definitions (§7) |
| `render_block`, `render_item` | A block or list item as source |
| `body_layout`, `SourceLayout`, `SectionSpan`, `HeadingSpan`, `BlockSpan`, `ItemSpan` | The lines of a body's parts |
| `comment_spans`, `strip_comments`, `closes_fence`, `fence_end`, `dedent`, `indent_width`, `strip_text`, `normalize_label`, `FENCE_OPEN_RE`, `LINE_ENDING_RE` | The Markdown rules the reading is built on |

For example, to find every reference with its place in the source:

```python
from legaldown.syntax import SourceFile

file = SourceFile(open("contract.lgd", encoding="utf-8", newline="").read(), "contract.lgd")
for node in file.nodes():
    for text in node.texts:
        for directive in text.scan.directives:
            if directive.name == "ref" and not directive.malformed:
                print(text.line(directive.start), text.offset(directive.start), directive.positional)
```

## Moving to 0.7

Version 0.7 follows specification 0.3, which changes the format. The specification repository has a
script that converts documents, templates and answers files,
[`tools/migrate.py`](https://github.com/ForLegalAI/LegalDown/blob/main/tools/migrate.py), and its
[changelog](https://github.com/ForLegalAI/LegalDown/blob/main/CHANGELOG.md) lists every change. The
main ones, most of which draw `old-syntax` or another Error where the old form is left:

| 0.2 | 0.3 |
|---|---|
| `sides:`, each with `parties:`; the `name` of a party | One list `parties:`, each with an `id`, and `side` where parties are grouped |
| `label: Provider` of a party | A defined term in the text |
| `{{money: 5000, currency=EUR}}` | `{{money: 5000 EUR}}` |
| `{{duration: 30, unit=D}}` | `{{duration: 30 days}}` |
| `{{side: …}}`, `{{field: …}}` | A defined term, `{{text: …}}` |
| `document_type` | `signs: false` on each party that does not sign |
| Underlined headings, indented code | `#` headings, fenced code |
| Included files that include files | The document includes each file itself |
| Answers as maps (`{amount: 500, currency: EUR}`), `yes` and `no` | `500 EUR`, `true` and `false` |

In the Python API:

- **Parties are flat.** `metadata.sides`, `Side` and `CustomField` are gone. Use
  `metadata.parties`, `party.id`, `party.side` and `party.fields`. `index.side_lookup` and
  `index.values.fields` are gone too.
- **Answers are texts.** `{"amount": "5000", "currency": "EUR"}` is now `"5000 EUR"`, and
  `Question.from_text` returns a text. `Template.coerce` is gone.
- **Files outside the document's folder** are read only with a `document_root`. The Warning about
  files not read is `check-not-performed` (it was `ldv-check-skipped`), and there are no other `ldv-` rules.
- **All files are validated.** Translations are compared, and the existence of images and
  attachments is checked. `CONFORMANCE_LEVEL` is gone, and `CAPABILITIES` is a dict.
- **`AssemblyError` is gone.** `AssemblyResult.output_failed` says what it said.
- **In the tooling API**, `scan` replaces `lex`, `SourceFile` and `read_markers` replace
  `find_markers`, and `Questions` has `together` and `safe` in place of `exclusive`.
  `LEGALDOWN_EXTENSIONS` is `LEGALDOWN_SUFFIXES`.

[CONFORMANCE.md](https://github.com/ForLegalAI/legaldown-validator/blob/main/CONFORMANCE.md#rule-ids-that-changed)
lists the rule ids that changed.

## Scope

This implementation claims **Validate, all files** and **Assemble, all files** (§17.1). It does not
render, so it does not report the rules that depend on a rendering.
[CONFORMANCE.md](https://github.com/ForLegalAI/legaldown-validator/blob/main/CONFORMANCE.md) has the
details, and how the claim is tested.

## Development

```bash
git clone https://github.com/ForLegalAI/legaldown-validator
cd legaldown-validator
pip install -e ".[dev]"
ruff check .
pytest
```

**CI** runs on demand only, as one job on Python 3.12 (the version releases are built with): lint,
the tests with the specification fixtures corpus, and the build with its metadata check. Start it
with *Actions → CI → Run workflow* on the branch you pick (the `conformance` input switches the
corpus off for a quicker run), or by adding the **`ci` label** to a pull request: it then runs again
on each push to that pull request until the label is removed. Nothing else triggers it, so run it
before merging and before a release.

The fixtures corpus lives in the specification repository, so point the tests at a checkout of the
release this version targets:

```bash
git clone --branch v0.3 https://github.com/ForLegalAI/LegalDown ../LegalDown
LEGALDOWN_FIXTURES_DIR=../LegalDown/fixtures pytest
```

Bug reports and pull requests are welcome in
[Issues](https://github.com/ForLegalAI/legaldown-validator/issues); questions about the format
itself belong in the specification repository's
[Discussions](https://github.com/ForLegalAI/LegalDown/discussions).

## License

MIT — see [LICENSE](https://github.com/ForLegalAI/legaldown-validator/blob/main/LICENSE). The
LegalDown specification itself is published separately under CC BY 4.0; it permits implementations
to choose their own license.
