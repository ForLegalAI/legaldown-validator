"""Language codes, and what a document says of its translations by itself (§3.2, §14):
``language-code-invalid``, ``authoritative-not-declared``, ``translation-implicit-id`` and
``translation-authoritative-absent``. The comparison of the versions is in ``test_combined_document.py``.

A value that is no ISO 639-1 code is no language: the rules that compare languages judge only
the codes that pass, so one typo draws one Warning."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from legaldown import Document, parse, validate
from legaldown.frontmatter import FrontmatterError
from legaldown.grammar import ISO_639_1_CODES

_RULES = {"language-code-invalid", "authoritative-not-declared"}
#: The five rules of #116, all Core (§17.2).
_NEW_RULES = _RULES | {
    "translation-implicit-id", "translation-authoritative-absent", "definition-used-before-declaration",
}


def _corpus():
    """The valid and assembly fixtures and the specification's examples, when the corpus is there."""
    root = os.environ.get("LEGALDOWN_FIXTURES_DIR", "")
    if not root or not Path(root).is_dir():
        return []
    spec = Path(root).parent
    paths = [
        *sorted((spec / "fixtures" / "valid").glob("*.lgd")),
        *sorted((spec / "fixtures" / "assembly").rglob("*.lgd")),
        *sorted((spec / "examples").rglob("*.lgd")),
    ]
    return [pytest.param(path, id=path.relative_to(spec).as_posix()) for path in paths]


def _source(front: str = "", body: str = "# Scope {#scope}\n\nText.\n") -> str:
    return f"---\ntitle: Fixture\n{front}---\n\n{body}"


def _found(front: str = "", body: str = "# Scope {#scope}\n\nText.\n", rules: set[str] = _RULES):
    """The (rule, level, line) of each diagnostic of *rules* that *front* draws; the
    frontmatter's first line is 2."""
    result = validate(parse(_source(front, body), filename="t.lgd"))
    return [(d.rule, d.level, d.line) for d in result.diagnostics if d.rule in rules]


# ── language-code-invalid ─────────────────────────────────────────


def test_the_fixture_case_is_reported_at_the_language():
    # fixtures/invalid/language-code-invalid/basic.lgd
    assert _found("language: english\n") == [("language-code-invalid", "warning", 3)]


@pytest.mark.parametrize("front", ["", "language: en\n", "language: cs\n", "language: no\n", "language: bh\n"])
def test_a_language_code_draws_nothing(front):
    assert _found(front) == []


def test_there_are_184_codes_and_all_are_accepted_wherever_a_code_is_written():
    assert len(ISO_639_1_CODES) == 184
    assert all(len(code) == 2 and code.isascii() and code.islower() for code in ISO_639_1_CODES)
    codes = sorted(ISO_639_1_CODES)
    keys = "".join(f"  {code}: {code}.lgd\n" for code in codes)
    for code in codes:
        assert _found(f"language: {code}\nauthoritative: {code}\n") == [], code
    assert _found(f"language: en\nauthoritative: en\ntranslations:\n{keys}") == []


def test_each_bad_translations_key_is_reported_at_its_own_line():
    front = "language: en\nauthoritative: en\ntranslations:\n  cs: x.cs.lgd\n  czech: x.czech.lgd\n  DE: x.de.lgd\n"
    assert _found(front) == [("language-code-invalid", "warning", 7), ("language-code-invalid", "warning", 8)]


def test_a_placeholder_in_a_code_is_the_placeholder_rules_alone():
    # `placeholder-in-structural-field` says what is wrong; the value is no code to judge.
    for front in ("authoritative: '{{placeholder: p}}'\n", "language: '{{placeholder: p}}'\n"):
        result = validate(parse(_source(front), filename="t.lgd"))
        rules = {d.rule for d in result.diagnostics}
        assert "placeholder-in-structural-field" in rules
        assert not rules & _RULES


def test_unreadable_frontmatter_and_a_document_without_it_draw_none():
    unreadable = parse(_source("language: [\n"), filename="t.lgd", on_frontmatter_error="keep")
    assert not {d.rule for d in validate(unreadable).diagnostics} & _RULES
    result = validate(parse("# Scope {#scope}\n\nText.\n", filename="t.lgd"))
    assert not {d.rule for d in result.diagnostics} & _RULES


# ── authoritative-not-declared ────────────────────────────────────


def test_the_fixture_case_is_reported_at_the_authoritative():
    # fixtures/invalid/authoritative-not-declared/basic.lgd: the linked file is never read.
    front = "language: en\nauthoritative: de\ntranslations:\n  fr: doc-fr.lgd\n"
    assert _found(front) == [("authoritative-not-declared", "warning", 4)]


@pytest.mark.parametrize(
    "front",
    [
        "language: en\nauthoritative: en\n",
        "language: en\nauthoritative: fr\ntranslations:\n  fr: x.fr.lgd\n",
        "language: fr\nauthoritative: en\ntranslations:\n  en: x.en.lgd\n",
        "language: en\nauthoritative: de\ntranslations:\n  fr: x.fr.lgd\n  de: x.de.lgd\n  it: x.it.lgd\n",
        "language: en\ntranslations:\n  fr: x.fr.lgd\n",  # no authoritative
        "language: en\nauthoritative: ''\n",
    ],
)
def test_an_authoritative_language_that_is_declared_draws_nothing(front):
    assert _found(front) == []


def test_a_translation_with_no_translations_is_the_authoritative_rules_alone():
    # `fr` against `en`, linking nothing: the authoritative names no declared language. The
    # document is not a translation for the identifier rules (it links no file).
    result = validate(parse(_source("language: fr\nauthoritative: en\n", "# Scope\n\nText.\n"), filename="t.lgd"))
    assert [(d.rule, d.line) for d in result.diagnostics if d.rule.startswith(("translation-", "authoritative-"))] == [
        ("authoritative-not-declared", 4)
    ]


# ── translation-implicit-id and translation-authoritative-absent ───

_IDENTIFIERS = {"translation-implicit-id", "translation-authoritative-absent"}
_FR = "language: fr\nauthoritative: en\ntranslations:\n  en: doc-en.lgd\n"
_EN = "language: en\nauthoritative: en\ntranslations:\n  fr: doc-fr.lgd\n"
_DEF = "\"Services\" {{def: services}} means x. See {{term: services}}.\n"


def _identifiers(front: str, body: str):
    return _found(front, body, _IDENTIFIERS)


def test_the_fixture_case_is_reported_for_the_translation_at_its_heading():
    # fixtures/invalid/translation-implicit-id/doc-fr.lgd (the case's entry is doc-en.lgd, the
    # primary, which a Core validator finds clean: the harness validates doc-fr.lgd, CONFORMANCE.md).
    body = "# Definitions\n\n« Services » {{def: services}} désigne x. Voir {{term: services}}.\n"
    assert _identifiers(_FR, body) == [("translation-implicit-id", "error", 9)]
    assert _identifiers(_EN, "# Definitions {#definitions}\n\n" + _DEF) == []


def test_the_fixture_case_for_an_absent_authoritative_is_reported_for_the_document_itself():
    # fixtures/invalid/translation-authoritative-absent/doc-en.lgd
    front = "language: en\ntranslations:\n  fr: doc-fr.lgd\n"
    assert _identifiers(front, "# Definitions\n\n" + _DEF) == [("translation-authoritative-absent", "warning", 8)]


def test_the_pair_of_section_14_2_is_clean():
    # contract-en.lgd and contract-fr.lgd: identifiers explicit in both, `{{def:}}` included.
    body = "# Definitions {#definitions}\n\n\"Confidential Information\" {{def: confidential-info}} means any information.\n"
    assert _identifiers("language: en\ntranslations:\n  fr: contract-fr.lgd\nauthoritative: en\n", body) == []
    assert _identifiers("language: fr\ntranslations:\n  en: contract-en.lgd\nauthoritative: en\n", body) == []


def test_a_def_without_an_identifier_is_an_error_though_its_heading_has_one():
    body = "# Definitions {#definitions}\n\n« Services » {{def:}} désigne x.\n"
    assert _identifiers(_FR, body) == [("translation-implicit-id", "error", 11)]


def test_the_primary_is_not_a_translation():
    assert _identifiers(_EN, "# Definitions\n\n" + _DEF.replace("{{def: services}}", "{{def:}}")) == [], (
        "the primary's identifiers are generated, and mirrored into the translation (§14.2)"
    )


def test_the_same_language_as_the_authoritative_is_not_a_translation():
    front = "language: en\nauthoritative: en\ntranslations:\n  en: other.lgd\n"
    assert _identifiers(front, "# Definitions\n") == []


def test_a_document_that_links_nothing_is_no_translation():
    # §16.7 is about linked files: `fr` against `en` with no `translations` is the authoritative
    # rule's Warning (above) alone, not an Error on every heading.
    assert _identifiers("language: fr\nauthoritative: en\n", "# Definitions\n\n" + _DEF.replace("{{def: services}}", "{{def:}}")) == []


def test_without_a_language_written_the_document_is_no_translation():
    # The model's "en" is its own default: a document that does not say its language is not
    # said to differ from `authoritative: fr` (its Warning is authoritative-not-declared).
    front = "authoritative: fr\ntranslations:\n  fr: doc-fr.lgd\n"
    assert _identifiers(front, "# Definitions\n") == []
    assert _found(front) == []


def test_a_heading_in_a_quote_or_a_list_is_no_section():
    body = "# Définitions {#definitions}\n\n> ## Quoted\n\n- ## Item\n"
    assert _identifiers(_FR, body) == []


def test_a_document_without_a_source_map_is_judged_by_the_model():
    document = Document.from_dict({
        "metadata": {"title": "Contrat", "language": "fr", "authoritative": "en", "translations": {"en": "doc-en.lgd"}},
        "sections": [{"title": "Définitions", "identifier": "", "blocks": []}, {"title": "Objet", "identifier": "objet"}],
    })
    found = [(d.rule, d.level, d.line) for d in validate(document).diagnostics if d.rule in _IDENTIFIERS]
    assert found == [("translation-implicit-id", "error", None)]


# ── translation-authoritative-absent ──


def test_both_files_of_a_pair_without_an_authoritative_warn_for_their_own_nodes():
    for front in ("language: en\ntranslations:\n  fr: doc-fr.lgd\n", "language: fr\ntranslations:\n  en: doc-en.lgd\n"):
        assert [rule for rule, _level, _line in _identifiers(front, "# Definitions\n")] == ["translation-authoritative-absent"]


def test_explicit_identifiers_and_no_translations_draw_no_warning():
    front = "language: en\ntranslations:\n  fr: doc-fr.lgd\n"
    assert _identifiers(front, "# Definitions {#definitions}\n\n" + _DEF) == []
    assert _identifiers("language: en\n", "# Definitions\n\n" + _DEF.replace("{{def: services}}", "{{def:}}")) == []
    assert _identifiers("language: en\ntranslations: {}\n", "# Definitions\n") == []


# ── The language a document says ──


def test_a_language_is_the_models_only_when_the_document_says_one():
    from legaldown import empty_document, serialize
    from legaldown.models import Metadata

    # §3.2 gives `language` no default: the model holds none, as it holds no `authoritative`.
    assert Metadata().language == "" and Document().metadata.language == ""
    for front in ("", "language:\n", "language: ''\n"):
        unsaid = parse(_source(front), filename="t.lgd")
        assert unsaid.metadata.language == ""
        assert "language" not in serialize(unsaid)  # writing it back does not say one
    said = parse(_source("language: en\n"), filename="t.lgd")
    assert said.metadata.language == "en" and "language: en" in serialize(said)
    # ... and one built by hand says what it holds, "en" or not: the starter document says it.
    assert "language: en" in serialize(empty_document())
    assert "language: en" in serialize(Document(metadata=Metadata(language="en")))
    assert "language: fr" in serialize(Document(metadata=Metadata(language="fr")))
    assert Document.from_dict({"metadata": {"language": "en"}}).metadata.language == "en"
    assert Document.from_dict({}).metadata.language == ""


def test_a_language_declared_key_is_an_unknown_key():
    # An earlier build of #116 kept such a flag; frontmatter cannot set anything of the sort.
    document = parse(_source("language_declared: true\nauthoritative: en\n"), filename="t.lgd")
    assert document.metadata.language == "" and not hasattr(document.metadata, "language_declared")
    assert _found("language_declared: true\nauthoritative: en\n") == [("authoritative-not-declared", "warning", 4)]
    assert Document.from_dict({"metadata": {"language_declared": True}}).metadata.language == ""


# ── The documents the specification gives as right ────────────────


@pytest.mark.parametrize("path", _corpus())
def test_a_document_the_specification_gives_as_valid_draws_none_of_the_new_rules(path: Path):
    """``fixtures/valid``, ``fixtures/assembly`` and ``examples/`` (the bilingual pair included:
    its identifiers are all explicit) are no cases of #116's rules."""
    try:
        document = parse(path.read_text(encoding="utf-8"), filename=path.name)
    except FrontmatterError:
        pytest.skip("unreadable frontmatter")
    assert [(d.rule, d.line) for d in validate(document).diagnostics if d.rule in _NEW_RULES] == []
