"""A ``{{def:}}`` in a drafting note is no definition of the document (#125, §T6): assembly removes the note
with it, and ``drafting-note-def`` reports it. It is not registered, so it makes no duplicate of a real
definition, and a ``{{term:}}`` that only it declares is undefined."""
from __future__ import annotations

import pytest

from legaldown import collect_definitions, definition_lookup, parse, validate
from legaldown.files import file_loader
from legaldown.markdown import DraftingNotes

_SIDES = """sides:
  - name: providers
    parties:
      - name: acme
        type: legal_entity
  - name: clients
    parties:
      - name: beta
        type: legal_entity
"""
_QUESTIONS = "questions:\n  x:\n    type: choice\n    choices:\n      a: A\n      b: B\n"
_NOTE = '> [!DRAFTING]\n> "Fee" {{def: fee}} is a note definition.\n'
_REAL = '"Fee" {{def: fee}} means the real fee.'


def _source(body: str, frontmatter: str = "") -> str:
    return f"---\ntitle: Fixture\n{_SIDES}{frontmatter}---\n\n# Fees {{#fees}}\n\n{body}\n"


def _result(body: str, frontmatter: str = "", **kwargs):
    return validate(parse(_source(body, frontmatter), filename="t.lgd"), **kwargs)


def _rules(body: str, frontmatter: str = "", **kwargs) -> list[str]:
    return [d.rule for d in _result(body, frontmatter, **kwargs).diagnostics]


# ── The two repros of #125 ────────────────────────────────────────

# ── Terms in notes, references, other rules ───────────────────────

def test_a_ref_to_a_notes_definition_id_is_as_broken_as_ever():
    # a definition is no anchor (§5.6): {{ref:}} never reaches one, in a note or out of it
    assert "ref-broken" in _rules(f"{_NOTE}\nSee {{{{ref: fee}}}}.")
    assert "ref-broken" in _rules(f"{_REAL}\n\nSee {{{{ref: fee}}}}.")


def test_a_note_definition_is_not_unreferenced_nor_does_it_hide_the_real_ones_line():
    assert "def-unreferenced" not in _rules(_NOTE + "\nText.")
    # the Warning is the real definition's, at its own line (it was the note's, then)
    result = _result(f"{_NOTE}\n{_REAL}")
    assert [(d.rule, d.line) for d in result.diagnostics if d.rule == "def-unreferenced"] == [("def-unreferenced", 19)]


def test_only_the_definitions_in_the_notes_of_a_list_are_left_out():
    # notes and definitions alternate in one list (and a note holds a quote, which holds a note): each is placed by its own fragment
    items = "\n".join(
        f'- Item {n}\n  > [!DRAFTING]\n  > "N{n}" {{{{def: n{n}}}}} in a note.\n\n  "R{n}" {{{{def: r{n}}}}} means x.' for n in range(3)
    )
    body = f"{items}\n- Last\n  > [!DRAFTING]\n  > > [!DRAFTING]\n  > > \"In\" {{{{def: inner}}}} x.\n\n  \"Out\" {{{{def: out}}}} y."
    document = parse(_source(body))
    assert [ref.id for ref in collect_definitions(document)] == ["r0", "r1", "r2", "out"]


def test_a_definition_after_a_note_in_a_note_is_still_in_the_outer_note():
    body = '> [!DRAFTING]\n> text\n>\n> > [!DRAFTING]\n> > inner\n>\n> "Late" {{def: late}} x.\n\n' + _REAL
    document = parse(_source(body))
    assert [ref.id for ref in collect_definitions(document)] == ["fee"]
    assert "term-undefined" in _rules(body + "\n\nPay the {{term: late}}.")


@pytest.mark.parametrize(
    ("quotes", "inside", "outside"),
    [
        # a note in a note, then more of the outer one
        ([("[!DRAFTING]", range(0, 5)), ("[!DRAFTING]", range(1, 2))], [0, 1, 2, 4], [5]),
        # a note without a fragment, inside a note and after one
        ([("[!DRAFTING]", range(0, 3)), ("[!DRAFTING]", range(1, 1)), ("[!DRAFTING]", range(3, 3))], [0, 1, 2], [3, 4]),
        # quotes that are no notes count for nothing, whatever they hold
        ([("[!NOTE]", range(0, 3)), ("", range(1, 1))], [], [0, 1, 2, 3]),
        # two notes apart
        ([("[!drafting]", range(1, 2)), ("[!DRAFTING]", range(4, 6))], [1, 4, 5], [0, 2, 3, 6]),
    ],
    ids=["nested", "empty", "no notes", "apart"],
)
def test_drafting_notes_place_a_fragment_by_the_outermost_notes(quotes, inside, outside):
    notes = DraftingNotes(quotes)
    assert [i for i in [*inside, *outside] if i in notes] == inside
    assert bool(notes) == bool(inside)


def test_an_ordinary_quote_is_no_note():
    assert "def-duplicate-id" in _rules('> "Fee" {{def: fee}} means x.\n\n' + _REAL)


# ── Conditional alternatives (§T4) ──────────────────────────────

_ALTERNATIVES = """# Fee A {{#fee-a when=x:a}}

{a}"Fee" {{{{def: fee}}}} means A.

# Fee B {{#fee-b when=x:b}}

{b}"Fee" {{{{def: fee}}}} means B.

# Use {{#use}}

Pay the {{{{term: fee}}}}."""


def _alternatives(a: str = "", b: str = "") -> list[str]:
    source = f"---\ntitle: Fixture\n{_SIDES}{_QUESTIONS}---\n\n" + _ALTERNATIVES.format(a=a, b=b) + "\n"
    return [d.rule for d in validate(parse(source)).diagnostics]


# ── Files read for their definitions (§7.5, §12.4) ────────────────

def _files(tmp_path, files: dict[str, str], main: str):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    document = parse((tmp_path / main).read_text(encoding="utf-8"), filename=main)
    return validate(document, resolve=file_loader(tmp_path))


def test_an_amendments_note_definition_does_not_override_the_originals(tmp_path):
    amends = "amends:\n  file: original.lgd\n  title: Original\n"
    result = _files(
        tmp_path,
        {"original.lgd": _source(_REAL), "amendment.lgd": _source(_NOTE + "\nPay the {{term: fee}}.", amends)},
        "amendment.lgd",
    )
    assert "amend-def-override" not in [d.rule for d in result.diagnostics]


def test_an_attachment_files_note_definition_is_not_imported(tmp_path):
    attachments = "attachments:\n  - id: schedule\n    title: Schedule\n    file: schedule.lgd\n"
    main = _source(f"{_REAL}\n\nPay the {{{{term: fee}}}}. See {{{{attach: schedule}}}}.", attachments)
    result = _files(tmp_path, {"schedule.lgd": _source(_NOTE + "\nText."), "main.lgd": main}, "main.lgd")
    assert "def-duplicate-id" not in [d.rule for d in result.diagnostics]


# ── The public helpers agree (#37) ────────────────────────────────

def test_collect_definitions_leaves_out_note_definitions():
    document = parse(_source(f"{_NOTE}\n{_REAL}\n\n> [!DRAFTING]\n> \"Other\" {{{{def: other}}}} x."))
    assert [(ref.id, ref.fragment_index) for ref in collect_definitions(document)] == [("fee", None)]
    assert definition_lookup(collect_definitions(document)) == validate(document).index.definition_lookup == {"fee": "Fee"}
