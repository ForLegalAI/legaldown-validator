"""Files read under the document root (§2.3, #109): with a root configured, a path that
leads out of the document's directory with ``../`` and stays within the root is read like
any other, for includes, attachment files and ``amends.file`` alike, by ``validate``, by
assembly and by the command line. Nothing outside the root is ever read, not even beside a
document that is itself outside it. Without a root such a path is valid and not read."""
from __future__ import annotations

from pathlib import Path

import pytest

from legaldown import load, load_template, validate
from legaldown.cli import EXIT_ERROR, main
from legaldown.files import Reach, file_loader, relative_path, within

_FRONT = (
    "---\ntitle: Fixture\ndocument_type: contract\nsides:\n"
    "  - name: providers\n    label: Provider\n    parties:\n      - name: acme\n        type: legal_entity\n"
    "        legal_name: Acme Corporation\n"
    "  - name: clients\n    label: Client\n    parties:\n      - name: beta\n        type: legal_entity\n"
    "        legal_name: Beta Industries Inc.\n"
    "---\n\n"
)
_RULES = {
    "include-file-missing", "include-has-frontmatter", "include-has-h1", "include-heading-skip",
    "path-outside-root", "path-not-relative", "amend-term-undefined", "amend-term-unresolvable",
    "attachment-file-missing",
}
_ORIGINAL = '---\ntitle: O\n---\n\n# S\n\n"Services" {{def: services}} means x.\n'
_EMPTY_ORIGINAL = "---\ntitle: O\n---\n\n# S\n\nText.\n"
_AMENDMENT = "---\ntitle: A\namends:\n  title: Original\n  file: {file}\n---\n\n# S\n\nUses {{{{term: services}}}}.\n"
_ATTACHED = (
    "---\ntitle: A\nattachments:\n  - id: sched\n    title: Schedule\n    file: {file}\n---\n\n"
    "# S\n\nSee {{{{attach: sched}}}}. Uses {{{{term: services}}}}.\n"
)


class _Loader:
    def __init__(self, files: dict[str, str] | None = None) -> None:
        self.files = files or {}
        self.asked: list[str] = []

    def __call__(self, path: str) -> str | None:
        self.asked.append(path)
        return self.files.get(path)


def _found(result, *rules: str) -> list[tuple[str, str, int | None]]:
    wanted = set(rules) or _RULES
    return [(d.rule, d.file, d.line) for d in result.diagnostics if d.rule in wanted]


@pytest.fixture
def tree(tmp_path):
    """``root/shared/`` and ``root/doc/`` (the documents), with ``outside/`` beside ``root/``."""
    for name in ("root/shared", "root/doc", "outside"):
        (tmp_path / name).mkdir(parents=True)
    return tmp_path


def _write(path, text: str):
    path.write_text(text, encoding="utf-8")
    return path


# ── relative_path ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    ("path", "depth", "relative"),
    [
        ("../a.lgd", None, None), ("../a.lgd", 0, None), ("../a.lgd", 1, "../a.lgd"), ("../a.lgd", 2, "../a.lgd"),
        ("../../a.lgd", 1, None), ("../../a.lgd", 2, "../../a.lgd"),
        ("sub/../../a.lgd", 0, None), ("sub/../../a.lgd", 1, "../a.lgd"), ("sub/../../a.lgd", 2, "../a.lgd"),
        ("../sub/./a.lgd", 1, "../sub/a.lgd"),
        # The rules that stay: a directory, an absolute path, a backslash, a null byte.
        ("..", 2, None), (".", 2, None), ("../", 2, None), ("../..", 2, None), ("../../", 2, None),
        ("../../.", 2, None), ("a/../../..", 2, None), ("../../..", 3, None), ("/a.lgd", 2, None), ("../..\\a.lgd", 2, None),
        ("..\\a.lgd", 2, None), ("../a\0.lgd", 2, None), ("C:/a.lgd", 2, None), ("https://x/a.lgd", 2, None),
        ("a.lgd", 0, "a.lgd"), ("a/../b.lgd", 0, "b.lgd"),
    ],
)
def test_a_path_that_leads_out_is_one_to_read_when_it_stays_within_the_root(path, depth, relative):
    assert relative_path(path, depth=depth) == relative
    assert Reach(None if depth is None else Path("/root"), depth).relative(path) == relative


def test_a_document_outside_the_root_reaches_nothing(tmp_path):
    reach = Reach.of(tmp_path / "root", tmp_path / "elsewhere")
    assert reach.depth is None
    assert reach.check("a.lgd") == (None, "leads-out") and reach.check("../root/a.lgd") == (None, "leads-out")
    assert Reach.of(tmp_path / "root", tmp_path / "root" / "doc").check("../a.lgd") == ("../a.lgd", None)
    assert Reach.of(tmp_path / "root", None).check("../a.lgd") == (None, "leads-out")  # a parsed text is at the root
    assert Reach().check("../a.lgd") == (None, "leads-out") and Reach().check("a.lgd") == ("a.lgd", None)


# ── file_loader ──────────────────────────────────────────────────────────────

def test_a_loader_with_a_root_reads_a_file_that_leads_out_of_its_base_within_the_root(tree):
    _write(tree / "root" / "shared" / "x.lgd", "shared")
    _write(tree / "outside" / "y.lgd", "outside")
    load_file = file_loader(tree / "root" / "doc", root=tree / "root")
    assert load_file("../shared/x.lgd") == "shared"
    assert load_file("sub/../../shared/x.lgd") == "shared"
    # Nothing beyond the root, however it is written, and no absolute path.
    assert load_file("../../outside/y.lgd") is None
    assert load_file(str(tree / "outside" / "y.lgd")) is None
    assert load_file("../..") is None
    # Without the root, as before.
    assert file_loader(tree / "root" / "doc")("../shared/x.lgd") is None


def test_a_loader_with_a_root_reads_nothing_beside_a_base_that_is_outside_it(tree):
    _write(tree / "outside" / "y.lgd", "outside")
    load_file = file_loader(tree / "outside", root=tree / "root")
    assert load_file("y.lgd") is None
    assert within(tree / "outside", "y.lgd", tree / "root") is None
    assert within(tree / "outside", "y.lgd") == (tree / "outside" / "y.lgd").resolve()
    # Not even by a path that leads back into the root.
    _write(tree / "root" / "shared" / "x.lgd", "shared")
    assert load_file("../root/shared/x.lgd") == "shared"  # the target is within the root: that is the test
    assert load_file("../outside/y.lgd") is None


def test_a_symbolic_link_to_a_file_outside_the_root_is_not_read_even_from_within_it(tree):
    _write(tree / "outside" / "y.lgd", "outside")
    try:
        (tree / "root" / "shared" / "link.lgd").symlink_to(tree / "outside" / "y.lgd")
        (tree / "root" / "dirlink").symlink_to(tree / "outside")
    except OSError:
        pytest.skip("symbolic links are not available")
    load_file = file_loader(tree / "root" / "doc", root=tree / "root")
    assert load_file("../shared/link.lgd") is None and load_file("../dirlink/y.lgd") is None
    _write(tree / "root" / "shared" / "inside.lgd", "fine")
    (tree / "root" / "shared" / "alias.lgd").symlink_to(tree / "root" / "shared" / "inside.lgd")
    assert load_file("../shared/alias.lgd") == "fine"


# ── validate ─────────────────────────────────────────────────────────────────

def _document(tree, body: str, name: str = "main.lgd", where: str = "root/doc"):
    return load(_write(tree / where / name, _FRONT + "# Scope {#scope}\n\n" + body))


def test_a_custom_resolver_is_asked_for_a_parent_path_with_a_root_and_not_beyond_it(tree):
    loader = _Loader({"../shared/part.lgd": "Body.\n"})
    document = _document(tree, "{{include: ../shared/part.lgd}}\n\n{{include: ../../outside/y.lgd}}\n")
    result = validate(document, resolve=loader, document_root=tree / "root")
    assert loader.asked == ["../shared/part.lgd"]
    assert _found(result) == [("path-outside-root", "main.lgd", 23)]


def test_a_document_that_includes_itself_by_a_parent_path_adds_nothing(tree):
    path = _write(tree / "root" / "doc" / "main.lgd", _FRONT + "# Scope {#scope}\n\n{{include: ../doc/main.lgd}}\n")
    result = validate(load(path), document_root=tree / "root")
    assert _found(result) == []


# ── assembly ─────────────────────────────────────────────────────────────────

_TEMPLATE = (
    "---\ntitle: T\nquestions:\n  who:\n    type: text\n---\n\n# Scope {#scope}\n\n{{include: ../shared/part.lgd}}\n"
)
_PART = "Hello {{placeholder: who}}.\n"


def test_a_templates_validation_judges_its_paths_by_the_root_too(tree):
    _write(tree / "root" / "shared" / "part.lgd", _PART)
    path = _write(tree / "root" / "doc" / "t.lgd", _TEMPLATE)
    assert _found(load_template(path, document_root=tree / "root").validation) == []
    assert _found(load_template(path, document_root=tree / "root" / "doc").validation)[0][0] == "path-outside-root"


# ── the command line ─────────────────────────────────────────────────────────

def test_the_output_option_still_refuses_a_file_that_leads_out_of_the_output_directory(tree, capsys):
    _write(tree / "root" / "shared" / "part.lgd", _PART)
    template = _write(tree / "root" / "doc" / "t.lgd", _TEMPLATE)
    answers = _write(tree / "answers.yaml", "who: Ann\n")
    out = tree / "out"
    code = main(["assemble", str(template), "--document-root", str(tree / "root"), "--answers", str(answers),
                 "-o", str(out)])
    assert code == EXIT_ERROR
    assert "../shared/part.lgd leads out of the output directory; nothing was written" in capsys.readouterr().err
    assert not out.exists()


# ── A template that is given no loader reads nothing ────────────────────────

def test_a_relative_root_is_made_absolute_when_it_is_given(tree, monkeypatch):
    _write(tree / "root" / "shared" / "x.lgd", "shared")
    monkeypatch.chdir(tree)
    loader = file_loader("root/doc", root="root")
    reach = Reach.of("root", "root/doc")
    monkeypatch.chdir(tree / "outside")
    assert loader("../shared/x.lgd") == "shared"
    assert reach.root == tree / "root" and reach.depth == 1
