# Conformance

`legaldown-validator` targets version **0.3** of the LegalDown specification and claims two of its
capabilities (§17.1):

- **Validate, all files**: a document, its included files and LegalDown attachment files, its
  images, the earlier documents it amends, and its linked translations;
- **Assemble, all files**: a template or draft with all of these, and an answers set, into the
  finished document (§T7).

It does not claim **Render**. The three rules that only a renderer reports, `ref-not-enumerated`,
`ref-ambiguous` and `content-not-rendered`, are therefore not reported. All 112 others are, each
under the id and at the level the specification gives it. This implementation defines no rules of
its own.

```python
import legaldown

legaldown.SPEC_VERSION       # "0.3": the specification version targeted
legaldown.CAPABILITIES       # {"validate": "all files", "assemble": "all files"} (§17.1)
legaldown.__version__        # the version of this package
```

The JSON output of the command line repeats the first and the last as `legaldown_spec` and
`validator_version`.

## How it is tested

The specification has a
[fixtures corpus](https://github.com/ForLegalAI/LegalDown/tree/v0.3/fixtures), with at least one
case for each rule. The harness in `tests/conformance` runs all of it:

```bash
git clone --branch v0.3 https://github.com/ForLegalAI/LegalDown ../LegalDown
LEGALDOWN_FIXTURES_DIR=../LegalDown/fixtures pytest tests/conformance -q
```

- Each diagnostic a case expects must be there, with its rule, level, line and file, and a case
  marked `exhaustive` must have no other.
- Each assembled document must equal the expected one byte for byte, with all its files.
- The examples of the specification must have no findings.
- The rules this package knows must be those of the corpus.

Every case passes, but for these four:

| Case | Why |
|---|---|
| The cases of the three renderer rules | Skipped: they need a renderer |
| `valid/insertion-positions` | Expected to fail. It holds an image with an `https://` address, which §2.3 makes an Error (`path-not-relative`), as the case `invalid/path-not-relative/character-reference` confirms |

## Files that are not read

The claim covers all files, but a file must be there to be read. Where one is not read, §17.2
applies: what its content could change is not reported, and one `check-not-performed` names it.
This happens in two cases:

- The document has no folder: it comes from `parse`, without a `path` or a `resolve=`.
- The path leads out of the document's folder (`../shared/part.lgd`), and no `document_root` is
  given. Such a path is valid (§2.3). It is not followed, because someone who validates a document
  they received must not have it read files elsewhere on their computer. Give the root
  (`--document-root`, `document_root=`) to have these files read.

A path that leaves the root, by its text or through a symbolic link, is `path-outside-root`.

## A fragment on its own

`validate(document, fragment=True)` and `legaldown validate --fragment` are not in the
specification. They check an included file or attachment file without the document that uses it. The
rules and levels are the same. A finding that the document may settle, such as a party or a
definition that the fragment uses and does not declare, has `Diagnostic.host_dependent` set. A
fragment on its own reads no files.

## Limits

Time grows about in proportion to the length of a document, also for the forms that
`tests/test_limits.py` lists, which are built to be slow. One is known that takes longer: very many
parts with one identifier and conditions on several different questions, where each part is compared
with the others. A report suggests a similar identifier ("did you mean") only as long as looking for
one takes little time. Three limits on nesting apply:

| Limit | Beyond it |
|---|---|
| Block quotes, 16 deep (`MAX_QUOTE_DEPTH`) | The rest is read as one paragraph, and its directives are checked |
| Lists, 64 deep (`MAX_LIST_DEPTH`) | The rest is read as one paragraph |
| Lists and maps in frontmatter, 100 deep | `frontmatter-invalid-yaml` |

Blocks are read as CommonMark and GitHub's tables define them. Two differences in rare forms are
known, each kept as an expected failure in the tests:

- In a list item or quote, a line of `=` or `-` under nothing but link reference definitions, with a
  line of text after it. Link reference definitions are an Error in any case (`link-definition`).
- In a quote within a quote, a line that looks like the delimiter row of a table and follows a line
  without its `>` marks ends the inner quote early.

## Rule ids that changed

Specification 0.3 renamed, merged and removed rules. A configuration that names one of these needs
an update:

| 0.2 | 0.3 |
|---|---|
| `amend-term-undefined` | `term-undefined` |
| `attachment-anchor-duplicate`, `include-anchor-duplicate` | `anchor-duplicate` |
| `attachment-has-frontmatter`, `include-has-frontmatter` | `fragment-has-frontmatter` |
| `attachment-has-h1`, `include-has-h1` | `fragment-heading-level` |
| `include-heading-skip` | `heading-skip`, `fragment-heading-level` |
| `include-cycle` | `include-nested` |
| `party-name-duplicate`, `side-party-name-format` | `party-id-duplicate`, `party-id-format` |
| `party-name-malformed` | `party-unknown` |
| `def-single-quote-ambiguous` | `def-no-quoted-span` |
| `directive-duplicate-param` | `directive-malformed` |
| `note-invalid` | `label-invalid` |
| `ldv-check-skipped` | `check-not-performed` |
| `definition-circular`, `definition-used-before-declaration`, `document-type-invalid`, `field-type-*`, `issuer-side-required`, `metadata-date-invalid`, `parties-minimum`, `side-name-*`, `side-unknown`, `sides-absent`, `sides-minimum`, `supersedes-*`, and every other `ldv-*` | None |

`money-missing-currency` is now an Error, and so is `placeholder-unknown-currency` for a code that
is not three capital letters.
