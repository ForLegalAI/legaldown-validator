"""path-not-relative and path-outside-root (§2.3, §16.2, §17.2; #104).

The two Core checks on the paths a document names: ``{{include:}}``, an
image's path, and ``attachments[].file``, ``amends.file``, ``supersedes.file``
and ``translations`` of the frontmatter. They read the text of a path and
never a file; the second runs only when a document root is configured
(``validate(document_root=)``, ``legaldown validate --document-root``).
"""
from __future__ import annotations

import os
import time
from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

import legaldown
from legaldown import Document, load, parse, validate
from legaldown.cli import EXIT_DIAGNOSTICS, EXIT_OK, main
from legaldown.files import (
    has_uri_scheme,
    is_absolute_reference,
    leaves_root,
    names_below,
    relative_path,
)
from legaldown.validator.access import Access

_RULES = {"path-not-relative", "path-outside-root"}
_ROOT_FRONT = "---\ntitle: T\n---\n\n"


def _body(text: str) -> Document:
    """A document whose body is *text*: its first line after the heading is line 7."""
    return parse(f"{_ROOT_FRONT}# A {{#a}}\n\n{text}\n", filename="t.lgd")


def _found(result) -> list[tuple[str, int | None]]:
    return [(d.rule, d.line) for d in result.diagnostics if d.rule in _RULES]


def _messages(result) -> list[str]:
    return [d.message for d in result.diagnostics if d.rule in _RULES]


def _front_source(yaml_text: str, body: str = "Text.") -> str:
    return f"---\ntitle: T\n{yaml_text}---\n\n# A {{#a}}\n\n{body}\n"


def _front(yaml_text: str, body: str = "Text.") -> Document:
    return parse(_front_source(yaml_text, body), filename="t.lgd")


def _line_of(source: str, needle: str) -> int:
    return next(n for n, line in enumerate(source.split("\n"), 1) if needle in line)


# The relative form (§2.3) -------------------------------------------------------


@pytest.mark.parametrize("path", ["./a.lgd", "a.lgd", "sub/a.lgd", "../shared/x.lgd", "../../x.lgd", "a/../../b.lgd"])
def test_a_relative_path_is_valid_without_a_root(path):
    assert _found(validate(_body(f"{{{{include: {path}}}}}"))) == []


def test_a_path_with_a_colon_after_a_slash_is_relative():
    assert _found(validate(_body("{{include: sub/a:b.lgd}}"))) == []
    assert _found(validate(_body("{{include: ./a:b.lgd}}"))) == []


def test_a_file_name_with_a_colon_reads_as_having_a_scheme():
    """RFC 3986: ``a:b`` is the scheme ``a``; the relative path is written ``./a:b``."""
    assert _found(validate(_body("{{include: a:b.lgd}}"))) == [("path-not-relative", 7)]


def test_the_classification_is_the_text_of_the_path_alone():
    assert has_uri_scheme("https://x") and has_uri_scheme("C:x") and not has_uri_scheme("./C:x")
    assert not has_uri_scheme(":x") and not has_uri_scheme("1a:x") and not has_uri_scheme("")
    assert is_absolute_reference("/x") and is_absolute_reference("\\x") and is_absolute_reference("//h/x")
    assert not is_absolute_reference("../x") and not is_absolute_reference("a/b") and not is_absolute_reference("")


def test_an_include_in_code_or_a_comment_is_not_a_reference():
    body = "`{{include: /a.lgd}}`\n\n```\n{{include: /b.lgd}}\n```\n\n<!-- {{include: /c.lgd}} -->\n"
    assert _found(validate(_body(body))) == []


# The frontmatter (§3.2, §3.8, §3.9, §14) ------------------------------------------

_FRONT = (
    "attachments:\n  - id: one\n    title: One\n    file: ok.pdf\n"
    "  - id: two\n    title: Two\n    file: https://x/y.pdf\n"
    "amends:\n  title: Original\n  file: /etc/x.lgd\n"
    "supersedes:\n  title: Old\n  file: file:///x\n"
    "translations:\n  cs: C:/cs.lgd\n  de: de.lgd\n"
)


def test_a_supersedes_that_is_a_string_describes_a_document_and_names_no_file():
    assert _found(validate(_front('supersedes: "Policy: v2"\n'))) == []
    assert _found(validate(_front("supersedes: https://example.com/old\n"))) == []


def test_a_supersedes_object_without_a_file_names_none():
    assert _found(validate(_front("supersedes:\n  title: Old\n"))) == []


def test_a_translations_file_with_a_colon_is_documented_as_a_scheme():
    assert _found(validate(_front('translations:\n  cs: "a:b"\n'))) == [("path-not-relative", 4)]


@pytest.mark.parametrize("yaml_text", ["attachments:\n  - id: a\n    title: A\n    file: ../x.pdf\n", "amends:\n  title: O\n  file: ../o.lgd\n"])
def test_a_relative_file_of_the_frontmatter_is_valid_without_a_root(yaml_text):
    assert _found(validate(_front(yaml_text))) == []


# Images (§8.7) ------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "`![a](/e)`",
        "```\n![a](/e)\n```",
        "~~~\n![a](/e)\n~~~",
        "    ![a](/e)",
        "<!-- ![a](/e) -->",
        '{{placeholder: x, note="![a](/e)"}}',
        "[t](https://example.com/x)",
        "<https://example.com/x>",
        '<img src="/x">',
        "\\![a](https://x)",
        "![a][r]",
        "![a] (/e)",
        "![a](/e",
        "![a]()",
        "![a](<>)",
        "![a]({{placeholder: p}})",
        "![a](<{{placeholder: p}}>)",
        "![a](/e \"unclosed)",
        "!\\[a](/e)",
        "![a [b](/e)",
        "![a](/e (unclosed)",
    ],
)
def test_what_is_not_an_image_with_a_path_is_not_checked(body):
    assert _found(validate(_body(body))) == []


def test_raw_html_is_only_raw_html():
    result = validate(_body('<img src="/x">'))
    assert "raw-html" in result.rules() and _found(result) == []


@pytest.mark.parametrize(
    "body",
    [
        "- item ![a](/e)",
        "1. item\n2. ![a](/e)",
        "- item\n  - nested ![a](/e)",
        "> quoted ![a](/e)",
        "> - quoted item ![a](/e)",
        "| h |\n|---|\n| ![a](/e) |",
        '![a](/e "a title")',
        "![a](/e 'a title')",
        "![a](/e (a title))",
        "![a](</e>)",
        "![a](</e with spaces>)",
        "![a](&#47;e)",
        "![a](&#x2F;e)",
        "![a](&sol;e)",
        "![a](\\/e)",
        "![a]( /e )",
        "[![a](/e)](https://example.com)",
        "![a `]` b](/e)",
        "![{{placeholder: p}}](/e)",
        "![a\\]b](/e)",
        "![a](/e\n\"title\")",
        "\\\\![a](/e)",
    ],
)
def test_an_image_in_text_has_its_path_checked(body):
    result = validate(_body(body))
    assert [rule for rule, _line in _found(result)] == ["path-not-relative"]
    assert "/e'" in _messages(result)[0] or "/e with spaces'" in _messages(result)[0]


def test_a_nested_image_gives_both_paths():
    result = validate(_body("![![g](/in)](/out)"))
    assert sorted(m.split("'")[1] for m in _messages(result)) == ["/in", "/out"]


def test_an_image_is_at_its_own_line_in_a_paragraph_a_list_a_quote_and_a_table():
    body = (
        "One\n![a](/1) two\nthree ![b](/2)\n\n"
        "- item\n  ![c](/3)\n- ![d](/4)\n\n"
        "> quoted\n> ![e](/5)\n\n"
        "| h | i |\n|---|---|\n| x | ![f](/6) |\n"
    )
    result = validate(_body(body))
    assert _found(result) == [
        ("path-not-relative", 8), ("path-not-relative", 9),
        ("path-not-relative", 12), ("path-not-relative", 13),
        ("path-not-relative", 16),
        ("path-not-relative", 20),
    ]


def test_the_same_image_twice_is_at_each_of_its_lines():
    result = validate(_body("![a](/e)\n\n![a](/e)\n\ntext ![a](/e)"))
    assert _found(result) == [("path-not-relative", 7), ("path-not-relative", 9), ("path-not-relative", 11)]


def test_an_image_in_a_table_cell_with_an_escaped_pipe_is_at_its_line():
    body = "| h | i |\n|---|---|\n| a \\| b | ![x\\|y](/e) |\n| c | ![z](/f) |"
    assert _found(validate(_body(body))) == [("path-not-relative", 9), ("path-not-relative", 10)]


def test_an_escaped_bang_is_a_link_with_a_bang_before_it():
    assert _found(validate(_body("\\![a](https://x/y.png)"))) == []
    # ... and two backslashes escape one another, not the bang.
    assert _found(validate(_body("\\\\![a](https://x/y.png)"))) == [("path-not-relative", 7)]


def test_an_image_whose_alt_holds_a_directive_is_still_checked():
    result = validate(_body("![{{placeholder: p}}](/etc/x.png)"))
    assert _found(result) == [("path-not-relative", 7)]


@pytest.mark.parametrize("destination", ["1%3A/x", "ab%3Ax", "CD%3Ax", "img/a%3Ab.png"])
def test_a_decoded_colon_that_is_no_drive_is_a_character_of_the_name(destination):
    """Only one letter and a colon at the start is a drive, of either case, as written ``a:b`` is not
    relative either; a colon after more letters, or further in, is a character of the name."""
    assert _found(validate(_body(f"![a]({destination})"))) == []


def test_an_image_in_a_drafting_note_or_in_a_definition_is_checked_all_the_same():
    body = '> **Note**: see ![a](/e).\n\n"Term" {{def: term}} means ![b](/f).\n\nSee {{term: term}} ![c](/g).\n'
    assert _found(validate(_body(body))) == [("path-not-relative", 7), ("path-not-relative", 9), ("path-not-relative", 11)]


@pytest.mark.parametrize("path", ["C:x.png", "c:img/x.png", "C:\\x.png"])
def test_a_drive_relative_path_has_a_scheme(path):
    assert _found(validate(_body(f"![a](<{path}>)"))) == [("path-not-relative", 7)]
    assert _found(validate(_body(f"{{{{include: {path}}}}}"))) == [("path-not-relative", 7)]


def test_a_relative_image_is_valid():
    assert _found(validate(_body("![a](x.png) ![b](img/x.png) ![c](../shared/x.png) ![d](./x.png) ![e](./a:b.png)"))) == []
    assert _found(validate(_body("![e](a:b/x.png)"))) == [("path-not-relative", 7)]  # ``a:`` reads as a scheme


def test_a_percent_sign_that_is_no_escape_stays_as_written():
    assert _found(validate(_body("![a](100%/x.png) ![b](%zz/x.png) ![c](%2)"))) == []
    assert _found(validate(_body("![a](100%/x.png)"), document_root="/r")) == []


def test_percent_encoding_is_not_read_in_the_other_references():
    """Only an image destination is a URL: ``%2Fetc`` in an include is a file name."""
    assert _found(validate(_body("{{include: %2Fetc/x.lgd}}"))) == []
    assert _found(validate(_body("{{include: %2E%2E/%2E%2E/x.lgd}}"), document_root="/r")) == []


# The document root (§2.3) -------------------------------------------------------


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    root.mkdir(exist_ok=True)
    return root


def test_without_a_root_the_containment_check_does_not_run():
    result = validate(_body("{{include: ../../../outside/part.lgd}} ![a](../../../x.png)"))
    assert "path-outside-root" not in result.rules()


def test_a_document_in_a_directory_below_the_root_may_go_up_to_it(tmp_path):
    root = _root(tmp_path)
    (root / "sub").mkdir()
    path = root / "sub" / "doc.lgd"
    path.write_text(f"{_ROOT_FRONT}# A {{#a}}\n\n{{{{include: ../x.lgd}}}}\n\n{{{{include: ../../x.lgd}}}}\n", encoding="utf-8")
    document = load(path)
    assert _found(validate(document, document_root=root)) == [("path-outside-root", 9)]
    # With the document's own directory as the root, one ``..`` leaves it.
    assert _found(validate(document, document_root=root / "sub")) == [("path-outside-root", 7), ("path-outside-root", 9)]
    assert _found(validate(document)) == []


def test_a_relative_document_path_and_a_relative_root_are_compared_as_absolute(tmp_path, monkeypatch):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "doc.lgd").write_text(f"{_ROOT_FRONT}# A {{#a}}\n\n{{{{include: ../x.lgd}}}}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    document = replace(load("sub/doc.lgd"), path=Path("sub/doc.lgd"))  # as a caller may have set it
    assert _found(validate(document, document_root=".")) == []
    assert _found(validate(document, document_root="sub")) == [("path-outside-root", 7)]
    assert _found(validate(document, document_root=Path("sub/../sub"))) == [("path-outside-root", 7)]
    monkeypatch.chdir(tmp_path / "sub")
    assert _found(validate(document, document_root="..")) == []  # the same document: its path read from here


def test_a_document_outside_the_root_that_names_no_file_is_not_reported(tmp_path):
    root = _root(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    path = tmp_path / "elsewhere" / "doc.lgd"
    path.write_text(f"{_ROOT_FRONT}# A {{#a}}\n\nText.\n", encoding="utf-8")
    assert _found(validate(load(path), document_root=root)) == []


def test_the_root_may_be_given_as_text_or_as_a_path(tmp_path):
    root = _root(tmp_path)
    document = _body("{{include: ../x.lgd}}")
    assert _found(validate(document, document_root=root)) == _found(validate(document, document_root=str(root)))


def test_a_symbolic_link_out_of_the_root_leaves_it(tmp_path):
    """§2.3: a path is also outside when a symbolic link leads it there; the file is not read."""
    root = _root(tmp_path)
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "x.lgd").write_text("SECRET {{ref: nowhere}}\n", encoding="utf-8")
    try:
        (root / "link").symlink_to(tmp_path / "outside", target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not available")
    doc_path = root / "doc.lgd"
    doc_path.write_text(f"{_ROOT_FRONT}# A {{#a}}\n\n{{{{include: link/x.lgd}}}}\n", encoding="utf-8")
    result = validate(load(doc_path), document_root=root)
    assert "path-outside-root" in result.rules() and "ref-broken" not in result.rules()


def test_a_root_that_does_not_exist_is_a_root_all_the_same(tmp_path):
    assert _found(validate(_body("{{include: ../x.lgd}}"), document_root=tmp_path / "none")) == [("path-outside-root", 7)]


def test_the_helpers_of_the_containment():
    assert not leaves_root("a/../b", 0) and leaves_root("../b", 0) and leaves_root("a/../../b", 0)
    assert not leaves_root("../b", 1) and leaves_root("../../b", 1)
    assert not leaves_root("", 0) and leaves_root("..\\x", 0) and not leaves_root("./a//b", 0)
    assert names_below("/r/s/t", "/r") == 2 and names_below("/r", "/r") == 0
    assert names_below("/", "/r") is None and names_below("/elsewhere", "/r") is None
    assert names_below("/r2", "/r") is None  # not a prefix of the text: of the names


# Fragments (§12.2, §12.4) -------------------------------------------------------


def test_a_document_whose_frontmatter_cannot_be_read_is_validated_by_its_body():
    text = "---\ntitle: [unclosed\namends: {file: /etc/x}\n---\n\n# A\n\n![a](/etc/x.png)\n"
    result = validate(parse(text, on_frontmatter_error="keep"))
    assert "frontmatter-invalid-yaml" in result.rules() and [rule for rule, _ in _found(result)] == ["path-not-relative"]


# Reading files: relative_path is the same rule (§2.3) ----------------------------


@pytest.mark.parametrize(
    "path",
    [
        "https://example.com/a.lgd", "HTTPS://example.com/a.lgd", "data:text/plain,x", "file:///x", "file://host/x",
        "mailto:a@b.cz", "urn:x:y", "C:/x", "C:x", "a:b.lgd", "//host/x.lgd", "\\\\host\\x.lgd", "/x",
    ],
)
def test_relative_path_refuses_a_scheme_and_a_url(path):
    assert relative_path(path) is None


@pytest.mark.parametrize(
    ("path", "relative"),
    [("a.lgd", "a.lgd"), ("sub/a.lgd", "sub/a.lgd"), ("./sub//a.lgd", "sub/a.lgd"), ("sub/../a.lgd", "a.lgd"), ("sub/a:b.lgd", "sub/a:b.lgd"),
     ("./a:b.lgd", "./a:b.lgd"), ("sub/../a:b.lgd", "./a:b.lgd"), ("./C:/x", "./C:/x"), ("a.b+c/x.lgd", "a.b+c/x.lgd"), ("1a/x:y", "1a/x:y")],
)
def test_relative_path_still_reads_a_relative_one(path, relative):
    assert relative_path(path) == relative


# A file name with a colon (#163): ``a:b.lgd`` is a URI, ``./a:b.lgd`` and ``sub/../a:b.lgd`` are the file --------

_COLON = """---
title: T
language: en
attachments:
  - id: plan
    title: Plan
    file: ./plan:v2.pdf
  - id: terms
    title: Terms
    file: sub/../terms:v2.lgd
translations:
  cs: ./cs:v2.lgd
---

# A {#a}

![Plan](./plan:v2.png) ![Plan](sub/../plan:v2.png)

{{include: ./a:b/part.lgd}}

{{attach: plan}} {{attach: terms}}
"""
_COLON_TEXTS = {
    "./terms:v2.lgd": "## B {#b}\n\n![Plan](./plan:v2.png)\n",
    # Its paths start from its own folder, whose name has the colon.
    "./a:b/part.lgd": "![Plan](x:y.png) ![Plan](./x:y.png) ![Plan](../plan:v2.png) ![Plan](z.png)\n",
    "./cs:v2.lgd": _COLON.replace("language: en", "language: cs").replace("cs: ./cs:v2.lgd", "en: ./t:v2.lgd"),
}
_COLON_IMAGES = ("plan:v2.png", "plan:v2.pdf", "a:b/x:y.png", "a:b/z.png")


@pytest.fixture
def colons(tmp_path):
    """The path of ``_COLON``, reached through a symbolic link where there are any, with its files."""
    folder = tmp_path / "docs"
    (folder / "a:b").mkdir(parents=True)
    for name in _COLON_IMAGES:
        (folder / name).write_bytes(b"x")
    for name, text in {"t:v2.lgd": _COLON, **_COLON_TEXTS}.items():
        (folder / name).write_text(text, encoding="utf-8")
    (tmp_path / "link").symlink_to(folder, target_is_directory=True)
    return tmp_path / "link" / "t:v2.lgd"


_no_colon_in_a_name = pytest.mark.skipif(os.name == "nt", reason="a file name has no colon on Windows")


def _reported(result) -> list[tuple[str, str, int | None]]:
    return [(d.rule, d.file, d.line) for d in result.diagnostics if d.level != "info"]


@_no_colon_in_a_name
@pytest.mark.parametrize("rooted", [False, True])
def test_a_file_with_a_colon_in_its_name_is_there(colons, rooted, capsys):
    root = colons.parent if rooted else None
    only = [("path-not-relative", "./a:b/part.lgd", 1)]  # (``x:y.png``, a URI there too)
    assert _reported(validate(load(colons), document_root=root)) == only
    assert main(["validate", str(colons), *(["--document-root", str(root)] if rooted else [])]) == EXIT_DIAGNOSTICS
    assert capsys.readouterr().out.count("[") == 1


@_no_colon_in_a_name
def test_a_file_with_a_colon_that_is_not_there_is_missing(colons):
    for name in _COLON_IMAGES:
        (colons.parent / name).unlink()
    messages = [d.message for d in validate(load(colons)).diagnostics if d.rule.endswith("-missing")]
    assert messages == [
        "the file './plan:v2.pdf' does not exist",
        "the image file './plan:v2.png' does not exist",
        "the image file 'sub/../plan:v2.png' does not exist",
        *(f"the image file '{path}' does not exist" for path in ("./x:y.png", "../plan:v2.png", "z.png")),
        "the image file './plan:v2.png' does not exist",
    ]


def test_a_resolver_is_asked_for_a_file_with_a_colon_as_a_relative_path():
    asked: list[str] = []

    def resolve(path: str) -> str | None:
        asked.append(path)
        return _COLON_TEXTS.get(path)

    result = validate(parse(_COLON, filename="t:v2.lgd"), resolve=resolve)
    assert _reported(result) == [("path-not-relative", "./a:b/part.lgd", 1)]
    assert set(asked) == {*_COLON_TEXTS, "./plan:v2.png", "./plan:v2.pdf", "./a:b/x:y.png", "./a:b/z.png"}
    assert all(relative_path(path) == path for path in asked)


def test_two_spellings_of_a_file_with_a_colon_name_one_file():
    front = "---\ntitle: T\namends:\n  title: O\n  file: ./x/../t:v2.lgd\n---\n\n# A\n\n"
    text = front + "{{include: ./a:b.lgd}}\n\n{{include: x/../a:b.lgd}}\n"
    result = validate(parse(text, filename="t:v2.lgd"), resolve={"./a:b.lgd": "Text.\n"}.get)
    assert _reported(result) == [("amends-cycle", "t:v2.lgd", 5), ("fragment-repeated", "t:v2.lgd", 12)]


@_no_colon_in_a_name
def test_a_chain_that_returns_to_a_document_with_a_colon_in_its_name_is_a_cycle(colons):
    text = "---\ntitle: T\namends:\n  title: O\n  file: ./{}:v2.lgd\n---\n\n# A\n"
    colons.write_text(text.format("o"), encoding="utf-8")
    (colons.parent / "o:v2.lgd").write_text(text.format("t"), encoding="utf-8")
    messages = [d.message for d in validate(load(colons)).diagnostics if d.rule == "amends-cycle"]
    assert messages == ["the chain of amended documents returns to './t:v2.lgd'"]


@_no_colon_in_a_name
def test_a_template_with_colons_in_its_file_names_is_assembled(colons, tmp_path, capsys):
    part = colons.parent / "a:b" / "part.lgd"
    part.write_text("![Plan](./x:y.png) {{placeholder: who}}\n", encoding="utf-8")
    result = legaldown.load_template(colons).form({"who": "Ann"}).assemble()
    assert result.ok, result.diagnostics
    assert set(result.files) == {*_COLON_TEXTS}  # (not the template, which its translation names)
    assert result.files["./a:b/part.lgd"] == '![Plan](./x:y.png) {{text: "Ann"}}\n'
    (tmp_path / "answers.yaml").write_text("who: Ann\n", encoding="utf-8")
    assert main(["assemble", str(colons), "--answers", str(tmp_path / "answers.yaml"), "-o", str(tmp_path / "out")]) == EXIT_OK
    written = {path.relative_to(tmp_path / "out").as_posix() for path in (tmp_path / "out").rglob("*.lgd")}
    assert written == {"t:v2.lgd", "terms:v2.lgd", "a:b/part.lgd", "cs:v2.lgd"}


@pytest.mark.parametrize("path", ["C:/x.png", "C:x.png", "file:///x.png", "file:x.png", "sub/../C:/x.png", "./C:x.png", "./a/../C:x.png"])
def test_a_name_with_a_colon_stays_in_the_folder_it_is_joined_to_on_windows(path):
    """``D:\\docs`` joined with ``C:x`` is ``C:x``, on another drive; with ``./C:x`` it is below ``D:\\docs``."""
    name = Access.join("", path)
    assert (relative_path(name) is None) == is_absolute_reference(path)
    if not is_absolute_reference(path):
        assert name.startswith("./C:") and PureWindowsPath("D:/docs", name).is_relative_to("D:/docs")
        assert Access.join("./C:/t.lgd", "../" + name) == name and Access.join("sub/t.lgd", "../" + name) == name


_AMENDMENT = "---\ntitle: A\namends:\n  title: Original\n  file: {file}\n---\n\n# S\n\nUses {{{{term: services}}}}.\n"
_ORIGINAL = '---\ntitle: O\n---\n\n# S\n\n"Services" {{def: services}} means x.\n'


def test_a_definition_import_reads_a_relative_path_as_before():
    asked: list[str] = []

    def resolve(path: str) -> str | None:
        asked.append(path)
        return _ORIGINAL

    result = validate(parse(_AMENDMENT.format(file="./sub//o.lgd")), resolve=resolve)
    assert asked == ["sub/o.lgd"] and "amend-term-undefined" not in result.rules() and _found(result) == []


def test_an_attachment_file_import_is_not_handed_a_url():
    text = "---\ntitle: A\nattachments:\n  - id: a\n    title: A\n    file: {file}\n---\n\n# S\n\n{{{{attach: a}}}}\n"
    asked: list[str] = []

    def resolve(path: str) -> str | None:
        asked.append(path)
        return '"Services" {{def: services}} means x.\n'

    assert "services" in validate(parse(text.format(file="sub/a.lgd")), resolve=resolve).index.definition_lookup
    assert asked == ["sub/a.lgd"]
    asked.clear()
    result = validate(parse(text.format(file="https://example.com/a.lgd")), resolve=resolve)
    assert asked == [] and _found(result) == [("path-not-relative", 6)]


_TEMPLATE = "---\ntitle: T\n---\n\n# A\n\n{{include: %s}}\n"


def test_assembly_reads_a_relative_include_as_before():
    files = {"parts/a.lgd": "## B {#b}\n\nText.\n"}
    asked: list[str] = []

    def resolve(path: str) -> str | None:
        asked.append(path)
        return files.get(path)

    result = legaldown.parse_template(_TEMPLATE % "./parts//a.lgd", resolve=resolve).form({}).assemble()
    assert asked == ["parts/a.lgd"] and result.ok and result.files == files


# The command line ---------------------------------------------------------------


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "root" / "sub").mkdir(parents=True)
    doc = tmp_path / "root" / "sub" / "doc.lgd"
    doc.write_text(f"{_ROOT_FRONT}# A {{#a}}\n\n{{{{include: ../shared.lgd}}}}\n\n![a](../../x.png)\n", encoding="utf-8")
    return tmp_path


def test_cli_document_root_reports_a_path_that_escapes_it(tree, capsys):
    doc = tree / "root" / "sub" / "doc.lgd"
    assert main(["validate", str(doc), "--document-root", str(tree / "root")]) == EXIT_DIAGNOSTICS
    out = capsys.readouterr().out
    assert out.count("[path-outside-root]") == 1 and f"{doc}:9:" in out
    # No root: no containment check, and ../shared.lgd is a valid path (§2.3) that this implementation
    # does not read without one: no finding, not even include-file-missing (CONFORMANCE.md, #109).
    assert main(["validate", str(doc)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "[path-outside-root]" not in out and "[include-file-missing]" not in out


def test_cli_reports_a_path_that_is_not_relative_with_or_without_a_root(tree, capsys):
    doc = tree / "root" / "bad.lgd"
    doc.write_text(f"{_ROOT_FRONT}# A {{#a}}\n\n{{{{include: https://example.com/part.lgd}}}}\n", encoding="utf-8")
    for extra in ([], ["--document-root", str(tree / "root")]):
        assert main(["validate", str(doc), "--format", "json", *extra]) == EXIT_DIAGNOSTICS
        out = capsys.readouterr().out
        assert '"rule": "path-not-relative"' in out and '"host_dependent": false' in out


# Hostile text (linear time) -----------------------------------------------------


def _seconds(call, *args) -> float:
    start = time.perf_counter()
    call(*args)
    return time.perf_counter() - start


@pytest.mark.parametrize("shape", ["![a](", "![a](/x \"", "![a](/x (", "![a](![a](", "![a", "![a](/x.png) "])
def test_a_document_of_hostile_paragraphs_is_validated_in_a_time_budget(shape):
    document = _body((shape * (50_000 // len(shape)) + "\n\n") * 4)
    assert _seconds(validate, document) < 10.0


# A destination is a URL (§8.7): what is encoded, what is a query ------------------


@pytest.mark.parametrize("destination", ["img/a%3Ab.png", "https%3A//x/y.png", "%68ttps://x"])
def test_a_percent_encoded_colon_is_a_character_of_the_name_not_a_scheme(destination, tmp_path):
    """``https%3A//x`` names no scheme: a scheme is the one written. (One letter and a colon at the start
    is a drive once decoded, ``test_a_percent_encoded_drive_is_absolute``.)"""
    assert _found(validate(_body(f"![a]({destination})"))) == [], destination
    assert _found(validate(_body(f"![a]({destination})"), document_root=_root(tmp_path))) == [], destination


def test_an_encoded_query_mark_is_a_character_of_the_name(tmp_path):
    """``%3F`` is not a ``?``: ``x%3F/../../../y`` leaves the root."""
    assert _found(validate(_body("![a](x%3F/../../../y.png)"), document_root=_root(tmp_path))) == [("path-outside-root", 7)]


def test_a_query_is_part_of_the_path_of_an_include():
    """Only an image destination is a URL: a ``?`` in an include is a character of the file name."""
    assert _found(validate(_body("{{include: https://x/y?z}}"))) == [("path-not-relative", 7)]
    assert _found(validate(_body("{{include: a?/../../../b.lgd}}"), document_root="/r")) == [("path-outside-root", 7)]


# The document's own directory is the base ------------------------------------------


# Where the known text ends, and what a path of directives names ---------------------


@pytest.mark.parametrize("query", ["?x", "\\?x", "&#63;x", "&quest;x", "&num;x", "\\#x"])
def test_a_directive_then_a_query_names_no_file_however_the_query_is_written(query, tmp_path):
    """``{{placeholder: p}}?x`` names no file, and neither does the same query written with an
    escape or a character reference: the rest is read as the literal start is."""
    document = replace(parse(f"{_ROOT_FRONT}# A {{#a}}\n\n![a]({{{{placeholder: p}}}}{query})\n"), path=tmp_path / "elsewhere" / "d.lgd")
    assert _found(validate(document, document_root=tmp_path / "root")) == []
