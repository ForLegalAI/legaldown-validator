"""Conformance harness: legaldown over the fixtures of the LegalDown specification.

The specification repository ships a corpus (``fixtures/``, described in its README):
documents with the diagnostics that a conforming implementation gives them, and templates
with the document assembled from them. This test runs every case that legaldown's claim
covers — Validate and Assemble, all files (§17.1) — and checks

- **valid/** and **invalid/**: every expected diagnostic by rule id, level, file and line, no
  Error in a valid document, and nothing else where the case is ``exhaustive``;
- **assembly/**: the same files, byte for byte, and an output without Errors;
- that the rule ids of the corpus and of ``RULES`` are the same.

The corpus lives in a separate repository, so the harness runs only when
``LEGALDOWN_FIXTURES_DIR`` points at its ``fixtures/`` directory:

    LEGALDOWN_FIXTURES_DIR=../LegalDown/fixtures pytest tests/conformance
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from legaldown import AnswersError, Diagnostic, load, load_answers, load_template, validate
from legaldown.grammar import RENDERER_RULES, RULES

FIXTURES_DIR = os.environ.get("LEGALDOWN_FIXTURES_DIR", "")
ROOT = Path(FIXTURES_DIR).resolve() if FIXTURES_DIR else Path()

pytestmark = [
    pytest.mark.conformance,
    pytest.mark.skipif(
        not FIXTURES_DIR or not Path(FIXTURES_DIR).is_dir(),
        reason="LEGALDOWN_FIXTURES_DIR not set (LegalDown specification fixtures corpus)",
    ),
]

#: Cases that contradict the specification's text, by path. (The image of this "valid" document has the
#: address ``https://…``, an Error by §2.3 and by ``invalid/path-not-relative/character-reference``.)
CONTRADICTORY = {"valid/insertion-positions.expected.json"}


def _cases(*folders: str) -> list[Any]:
    if not FIXTURES_DIR:
        return []
    found = []
    for folder in folders:
        for path in sorted((ROOT / folder).glob("**/*expected.json")):
            name = path.relative_to(ROOT).as_posix()
            marks = [pytest.mark.xfail(reason="contradicts §2.3", strict=True)] if name in CONTRADICTORY else []
            found.append(pytest.param(path, id=name.removesuffix(".json").removesuffix(".expected"), marks=marks))
    return found


def _entry(path: Path, case: dict[str, Any]) -> Path:
    return path.parent / (case.get("entry") or path.name.removesuffix(".expected.json") + ".lgd")


def _diagnostics(path: Path, case: dict[str, Any]) -> list[Diagnostic]:
    entry, config = _entry(path, case), case.get("requires_config") or {}
    # The corpus itself is the root of a case that names none, so that the files outside its folder are read.
    root = path.parent / config["document_root"] if "document_root" in config else ROOT
    if "answers" not in config:
        return validate(load(entry, on_frontmatter_error="keep"), final=config.get("final", False), document_root=root).diagnostics
    answers = path.parent / config["answers"]
    try:
        given = load_answers(answers)
    except AnswersError as exc:
        return [Diagnostic("answer-invalid", "error", str(exc), exc.line, str(answers))]
    return load_template(entry, document_root=root).form(given).assemble().diagnostics


@pytest.mark.parametrize("path", _cases("valid", "invalid"))
def test_diagnostics(path: Path) -> None:
    case = json.loads(path.read_text(encoding="utf-8"))
    if case["requires"] == "render":
        pytest.skip("needs a renderer (§17.1)")
    entry = _entry(path, case)
    rest = _diagnostics(path, case)
    for expected in case["diagnostics"]:
        match = next((
            each for each in rest
            if (each.rule, each.level) == (expected["rule"], expected["level"])
            and expected.get("line") in (None, each.line)
            and (path.parent / each.file).resolve() == (path.parent / expected.get("file", entry.name)).resolve()
        ), None)
        assert match is not None, f"{expected} is not among {rest}"
        rest.remove(match)
    if case.get("exhaustive"):
        assert not rest
    if path.is_relative_to(ROOT / "valid"):
        assert not [each for each in rest if each.level == "error"]


def _assembly_cases() -> list[Any]:
    return [pytest.param(path, id=path.name) for path in sorted((ROOT / "assembly").iterdir())] if FIXTURES_DIR else []


@pytest.mark.parametrize("folder", _assembly_cases())
def test_assembly(folder: Path) -> None:
    template = load_template(folder / "template.lgd")
    assert not template.problems
    result = template.form(load_answers(folder / "answers.yaml")).assemble()
    assert result.ok, result.diagnostics
    written = {"template.lgd": result.output, **result.files}
    if (folder / "expected.lgd").exists():
        expected = {"template.lgd": folder / "expected.lgd"}
    else:
        expected = {
            path.relative_to(folder / "expected").as_posix(): path
            for path in (folder / "expected").rglob("*") if path.is_file()
        }
    assert {name: text.encode() for name, text in written.items()} == {
        name: path.read_bytes() for name, path in expected.items()
    }


def test_the_corpus_and_legaldown_know_the_same_rules() -> None:
    named = {path.name for path in (ROOT / "invalid").iterdir() if path.is_dir()}
    assert named <= set(RULES) | set(RENDERER_RULES)
    assert set(RULES) <= named


@pytest.mark.parametrize("path", [
    pytest.param(path, id=path.name) for path in sorted((ROOT.parent / "examples").rglob("*.lgd"))
    if path.read_text(encoding="utf-8").startswith("---")
] if FIXTURES_DIR else [])
def test_the_examples_of_the_specification_have_no_findings(path: Path) -> None:
    assert validate(load(path), document_root=ROOT.parent).diagnostics == []
