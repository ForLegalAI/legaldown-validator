"""Command-line interface for the LegalDown reference validator.

Specification §16.9 requires structured diagnostic output and recommends both
plain-text and JSON formats for tooling integration; both are provided here,
each diagnostic carrying its stable rule id (§16.1).

Usage::

    legaldown validate contract.lgd
    legaldown validate --format json *.lgd
    legaldown validate --ignore def-unreferenced --warnings-as-errors doc.lgd
    legaldown validate --final signed-contract.lgd
    legaldown validate --fragment clauses/*.lgd
    legaldown validate --fragment --template clauses/*.lgd
    legaldown validate --fragment --no-template clauses/*.lgd
    legaldown validate --fragment --fragment-kind attachment --template schedules/*.lgd
    legaldown assemble template.lgd --answers answers.yaml -o out/
    legaldown assemble template.lgd -i --answers a.yaml --save-answers a.yaml -o out/
    legaldown questions template.lgd --answers answers.yaml --format json
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from . import SPEC_VERSION, __version__
from .answers import Answers, AnswersError, load_answers
from .files import as_relative, file_identity, within, write_atomically
from .frontmatter import FrontmatterError
from .parser import load
from .serializer import write_yaml
from .template import Form, Template, diagnostic_dict, load_template
from .validator import Diagnostic, FragmentKind, validate
from .validator.access import is_legaldown

# Exit codes: 0 clean, 1 diagnostics found, 2 usage/IO failure.
EXIT_OK = 0
EXIT_DIAGNOSTICS = 1
EXIT_ERROR = 2

_LEVEL_ORDER = {"error": 0, "warning": 1, "info": 2}


def _validate_path(
    path: Path,
    *,
    final: bool = False,
    fragment: bool = False,
    fragment_kind: FragmentKind | None = None,
    template: bool | None = None,
    document_root: str | None = None,
) -> tuple[list[dict], str | None]:
    """Validate one file; return (diagnostics, read/parse failure message)."""
    try:
        # Frontmatter that cannot be read is the document's fault, which validate
        # reports (frontmatter-invalid-yaml) along with what the body has (#43).
        document = load(path, on_frontmatter_error="keep")
    except (OSError, UnicodeDecodeError) as exc:
        return [], f"cannot read {path}: {exc}"
    except Exception as exc:
        # Not the document's fault: a bug in this validator. Reported as a
        # failure, never as a diagnostic the author would try to fix.
        return [], (
            f"internal error while parsing {path}: {type(exc).__name__}: {exc} "
            f"(please report this)"
        )

    try:
        result = validate(
            document,
            final=final,
            fragment=fragment,
            fragment_kind=fragment_kind,
            template=template,
            document_root=document_root,
        )
    except Exception as exc:
        # As above: validating reads the files the document refers to, too.
        return [], (
            f"internal error while validating {path}: {type(exc).__name__}: {exc} "
            f"(please report this)"
        )
    return [
        {
            # The file the finding is in: the document, or a fragment it includes, which
            # is named by its path from the document's directory (#35).
            "file": _file_name(path, d.file),
            "rule": d.rule,
            "level": d.level,
            "line": d.line,
            "message": d.message,
            # Always present, so the schema does not depend on the mode: false
            # unless --fragment found what the including document may settle.
            "host_dependent": d.host_dependent,
        }
        for d in result.diagnostics
    ], None


def _file_name(path: str | Path, file: str) -> str:
    """The file a finding is in: *path* as it was given, or the fragment *file* beside it, which may lead out
    of its directory (``../part.lgd``, with a document root, #109) and is shown without the detour."""
    return os.path.normpath(Path(path).parent / file) if file else str(path)


def _print_text(diagnostics: list[dict], *, quiet: bool) -> None:
    for d in diagnostics:
        where = f"{d['file']}:{d['line']}" if d.get("line") else d["file"]
        # A finding the including document may settle (--fragment) says so.
        host = " (host-dependent)" if d.get("host_dependent") else ""
        print(f"{where}: {d['level']}: [{d['rule']}] {d['message']}{host}")
    if quiet:
        return
    # The host-dependent findings (--fragment) are counted apart, as the exit
    # status leaves them out, so the summary agrees with it.
    counts = {level: 0 for level in _LEVEL_ORDER}
    host_count = 0
    for d in diagnostics:
        if d.get("host_dependent"):
            host_count += 1
        else:
            counts[d["level"]] = counts.get(d["level"], 0) + 1
    summary = ", ".join(f"{counts.get(lvl, 0)} {lvl}(s)" for lvl in _LEVEL_ORDER)
    if host_count:
        summary += f"; {host_count} host-dependent"
    print(f"\n{summary}" if diagnostics else "No issues found.", file=sys.stderr)


def _judge(
    d: dict, own_file: tuple[Any, ...], identify: Callable[[str], tuple[Any, ...]]
) -> tuple[bool, tuple[Any, ...]]:
    """Whether finding *d* is in the file of the target that produced it (*own_file*, its
    identity), and not in a fragment it includes, and what makes it one with another: the same
    file, line, rule and message. The message of a finding in a fragment does not name the
    fragment by a path (the file does), so the same finding reached from two directories reads
    the same; one that carries the including document's context (a heading-skip from level 1,
    or from level 2) is another diagnosis."""
    file = identify(d["file"])
    return file == own_file, (file, d.get("line"), d["rule"], d["message"])


def _run_validate(args: argparse.Namespace) -> int:
    ignored = set(args.ignore or [])
    collected: list[dict] = []
    failures: list[str] = []
    # The findings of each target but those ignored, each with whether it is the target's own
    # and what makes it one with another.
    reports: list[list[tuple[dict, bool, tuple[Any, ...]]]] = []
    reached: set[tuple[Any, ...]] = set()  # the targets validated: a file with the directory it is read from
    identities: dict[str, tuple[Any, ...]] = {}

    def identify(path: str) -> tuple[Any, ...]:
        if path not in identities:
            identities[path] = file_identity(path)
        return identities[path]


    for raw_path in args.paths:
        path = Path(raw_path)
        targets = sorted(p for p in path.rglob("*") if is_legaldown(p.name)) if path.is_dir() else [path]
        for target in targets:
            # A file named twice, or by a directory and by its own path, or by a link beside it, is
            # one target: validated and reported once, at its first place. A link in another
            # directory is a target of its own: ``load`` reads the includes from beside it.
            here = identify(str(target))
            reading = (here, identify(str(target.parent)))
            if reading in reached:
                continue
            reached.add(reading)
            diagnostics, failure = _validate_path(
                target,
                final=args.final,
                fragment=args.fragment,
                fragment_kind=args.fragment_kind,
                template=args.host_template,
                document_root=args.document_root,
            )
            if failure:
                failures.append(failure)
                continue
            reports.append([(d, *_judge(d, here, identify)) for d in diagnostics if d["rule"] not in ignored])

    # A fragment several of the documents include is found wrong once, not once for each
    # (#35): across all the targets of the run, a finding in a file other than the one that
    # produced it is printed and counted once per identical (file, line, rule, message). The
    # findings the targets have in themselves are seen first, so a fragment that is also a
    # target is not reported twice whatever the order of the arguments; those are never
    # collapsed: two alike in one document are two findings.
    seen = {identity for found in reports for _d, own, identity in found if own}
    for found in reports:
        for d, own, identity in found:
            if not own:
                if identity in seen:
                    continue
                seen.add(identity)
            collected.append(d)

    if args.warnings_as_errors:
        for d in collected:
            if d["level"] == "warning":
                d["level"] = "error"

    # By file, then in source order (a diagnostic without a line first), then
    # by level and rule.
    collected.sort(key=lambda d: (d["file"], d.get("line") or 0, _LEVEL_ORDER.get(d["level"], 9), d["rule"]))

    if args.format == "json":
        print(
            json.dumps(
                {
                    "legaldown_spec": SPEC_VERSION,
                    "validator_version": __version__,
                    "diagnostics": collected,
                },
                indent=2,
            )
        )
    else:
        _print_text(collected, quiet=args.quiet)

    for failure in failures:
        print(f"error: {failure}", file=sys.stderr)
    if failures:
        return EXIT_ERROR
    # What the including document may settle (--fragment) is shown, but is no
    # failure of the fragment: a clean fragment that uses its host's party or
    # term exits 0 (#39).
    own = [d for d in collected if not d.get("host_dependent")]
    if any(d["level"] == "error" for d in own):
        return EXIT_DIAGNOSTICS
    if own and args.strict:
        return EXIT_DIAGNOSTICS
    return EXIT_OK




def _write_stdout(text: str, errors: str = "strict") -> None:
    """*text* to standard output as UTF-8 bytes, whatever the terminal's encoding
    and line-break translation. A character UTF-8 cannot hold (a lone surrogate) is
    an error, unless *errors* says to write it escaped."""
    data = text.encode("utf-8", errors=errors)  # before anything is written
    sys.stdout.flush()
    stream = getattr(sys.stdout, "buffer", None)
    if stream is not None:
        stream.write(data)
        stream.flush()
    else:
        sys.stdout.write(text)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def _read_answers(path: Path | None) -> tuple[Answers | None, Diagnostic | None, str | None]:
    """The answers set (§T7.1), empty without a file: ``(answers, why it cannot be used, failure to read)``."""
    if path is None:
        return Answers(), None, None
    try:
        return load_answers(path), None, None
    except OSError as exc:
        return None, None, f"cannot read {path}: {exc}"
    except AnswersError as exc:
        return None, Diagnostic("answer-invalid", "error", f"the answers cannot be read: {exc}", exc.line, str(path)), None


def _frontmatter_diagnostic(exc: FrontmatterError, path: Path) -> Diagnostic:
    return Diagnostic(
        "frontmatter-invalid-yaml", "error", f"the frontmatter cannot be read: {exc}", line=exc.line or 1, file=path.name
    )


def _ask(prompt: str) -> str | None:
    """A line from standard input, after *prompt* on standard error (standard output
    is the assembled template); ``None`` at the end of the input. A line that is not
    text in the terminal's encoding is asked for again. It reads the line as it is:
    no editing or history, which Python gives only where standard output is the
    terminal."""
    while True:
        print(prompt, end="", file=sys.stderr, flush=True)
        try:
            line = sys.stdin.readline()
        except UnicodeDecodeError:
            print("That is not text in this terminal's encoding; type it again.", file=sys.stderr, flush=True)
            continue
        return line.rstrip("\r\n") if line else None


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _interview(template: Template, answers: dict, ask=_ask, say=_say) -> bool:
    """Ask for the answers that *answers* does not give, as the form grows, until
    the form has nothing left to ask; *answers* gets what is typed. A decision
    cannot be left open, so it is asked again until it is answered; the empty
    line leaves a value question to its default, or its blank. Returns False at
    the end of the input."""
    skipped: set[str] = set()
    while True:
        form = template.form(answers)
        question = next(
            (q for q in form.questions
             if (answers.get(q.id) is None or form.problem(q.id)) and q.id not in skipped),
            None,
        )
        if question is None:
            return True
        given = answers.get(question.id)
        if given is not None:
            say(f"The answer given to '{question.id}', {question.to_text(given)!r}, is not valid: "
                f"{form.problem(question.id)}")
        default = f" [{question.to_text(question.default)}]" if question.default is not None else ""
        line = ask(f"{question.prompt or question.id} ({question.hint}){default}: ")
        if line is None:
            return False
        try:
            answer = question.from_text(line)
        except ValueError as exc:
            say(str(exc))
            continue
        if answer is not None:
            answers[question.id] = answer
        elif question in form.blocking:
            say("An answer is needed.")
        else:
            answers.pop(question.id, None)  # an answer that is not valid does not stay: the default, or the blank
            if question.default is not None:
                say(f"  {question.id}: the default, {question.to_text(question.default)}")
            skipped.add(question.id)


def _missing_report(template: Template, answers: dict) -> str | None:
    """What must still be answered before assembly, as text; None when nothing."""
    form = template.form(answers)
    if not form.blocking:
        return None
    lines = [f"error: {len(form.blocking)} question(s) must be answered before assembly:"]
    lines += [f"  {q.id}: {q.prompt or q.id} (enter {q.hint})" for q in form.blocking]
    lines.append("run in a terminal with -i to be asked, or give the answers with --answers")
    return "\n".join(lines)


def _save_answers(path: Path, answers: dict) -> str | None:
    """*answers* to the YAML file at *path*; a failure as text. A text that YAML would
    read as something else is quoted."""
    try:
        text = write_yaml(dict(answers))
        text.encode("utf-8")
        write_atomically(path, text)
    except (OSError, ValueError, RuntimeError, yaml.YAMLError) as exc:  # a UnicodeEncodeError is a ValueError; a link loop a RuntimeError
        return f"cannot write the answers to {path}: {exc}"
    return None


def _is_answers_file(path: Path) -> bool:
    """Whether the file at *path* may be replaced by the answers: it holds some, or nothing is there yet."""
    if not path.is_file():
        return True  # (a folder cannot be written: that is an error of its own)
    try:
        load_answers(path)
    except (OSError, AnswersError):
        return False
    return not is_legaldown(path.name)


def _same_file(first: Path, second: Path) -> bool:
    """Whether the two paths are one file: the same path once resolved, or a link, symbolic or
    hard, to it. Stricter than ``file_identity`` on purpose: it guards a file from being
    overwritten, so two spellings of one path count as one file even when it is not there yet."""
    try:
        if first.resolve() == second.resolve():
            return True
        return os.path.samefile(first, second)
    except (OSError, RuntimeError):  # one of them is not there, or a symbolic link loops
        return False


def _run_assemble(args: argparse.Namespace) -> int:
    state: dict[str, Any] = {"answers": None}
    code = EXIT_ERROR
    try:
        code = _assemble(args, state)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
    finally:
        # Also after an interruption or a failure: what was typed is not lost.
        if args.save_answers and state["answers"] is not None:
            if not state["answers"] and not args.answers:
                # Nothing was read and nothing typed: an existing file is not replaced by an empty one.
                print(f"no answers to save; {args.save_answers} was not written", file=sys.stderr)
            else:
                problem = _save_answers(Path(args.save_answers), state["answers"])
                if problem:
                    print(f"error: {problem}", file=sys.stderr)
                    code = EXIT_ERROR if code == EXIT_OK else code
    return code


def _assemble(args: argparse.Namespace, state: dict[str, Any]) -> int:
    template_path = Path(args.template)
    if args.save_answers and _same_file(Path(args.save_answers), template_path):
        print("error: --save-answers names the template itself; it would be overwritten", file=sys.stderr)
        return EXIT_ERROR
    answers, unusable, failure = _read_answers(Path(args.answers) if args.answers else None)
    if failure is None:
        try:
            template = load_template(template_path, document_root=args.document_root)
        except FrontmatterError as exc:
            unusable = _frontmatter_diagnostic(exc, template_path)
        except (OSError, UnicodeDecodeError) as exc:
            failure = f"cannot read {template_path}: {exc}"
        except Exception as exc:
            # Not the template's fault: a bug in this validator, as in ``validate``.
            failure = f"internal error while reading {template_path}: {type(exc).__name__}: {exc} (please report this)"
    saved = Path(args.save_answers) if args.save_answers else None
    if (failure is not None or unusable is not None) and saved is not None and (
        not saved.exists() or (args.answers and _same_file(saved, Path(args.answers)))
    ):
        # Which files the template names is not known, so no other file that is there is replaced.
        state["answers"] = answers
    if failure is not None:
        print(f"error: {failure}", file=sys.stderr)
        return EXIT_ERROR
    if unusable is not None or answers is None:
        if unusable is not None:
            _print_diagnostics([unusable], args)
        return EXIT_DIAGNOSTICS
    named = template._names(saved) if saved is not None else None
    if saved is not None and named is None and not _is_answers_file(saved):
        print(f"error: --save-answers names {saved}, which is there and is no answers file; it would be overwritten", file=sys.stderr)
        return EXIT_ERROR
    if named is not None:
        print(f"error: --save-answers names '{named}', a file of the template; it would be overwritten", file=sys.stderr)
        return EXIT_ERROR
    state["answers"] = answers  # (to be saved from here on, whatever happens)

    try:
        if args.interactive and not template.problems:  # a template that cannot be assembled asks nothing
            if sys.stdin.isatty():
                if not _interview(template, answers):
                    _say("End of the input: the questions left are left to their defaults, or their blanks.")
            else:
                report = _missing_report(template, answers)
                if report:
                    print(report, file=sys.stderr)
                    return EXIT_DIAGNOSTICS
        result = template.form(answers).assemble()
    except Exception as exc:
        # Not the template's fault: a bug in this validator, as in ``validate``.
        print(f"error: internal error while assembling {template_path}: {type(exc).__name__}: {exc} "
              f"(please report this)", file=sys.stderr)
        return EXIT_ERROR
    _print_diagnostics(result.diagnostics, args)
    if result.output_failed:
        print("error: the assembled document has errors (the lines above are its own), so it was not written; "
              "please report this", file=sys.stderr)
    if not result.ok:
        if not args.interactive and any(d.rule == "answer-missing" for d in result.diagnostics):
            print("run with -i in a terminal to be asked for them, or give them with --answers", file=sys.stderr)
        return EXIT_DIAGNOSTICS

    if args.output is None:
        if result.files:
            print(
                f"error: assembly also writes {len(result.files)} other file(s); "
                f"give an output directory with -o",
                file=sys.stderr,
            )
            return EXIT_ERROR
        # Bytes, so that no platform translates the template's line breaks.
        try:
            _write_stdout(result.output)
        except UnicodeEncodeError as exc:
            print(f"error: the assembled template holds text that cannot be written as UTF-8 ({exc.reason}); "
                  f"it was not written", file=sys.stderr)
            return EXIT_ERROR
        return EXIT_OK

    out = Path(args.output)
    problem = None
    if out.exists() and not out.is_dir():
        problem = f"{out} is not a directory"
    elif as_relative(template_path.name) in result.files:
        problem = f"{template_path.name} is both the template and a file it keeps"
    outputs = {template_path.name: result.output, **result.files}
    targets = {relative: within(out, relative) for relative in outputs}
    for relative, target in targets.items():
        if problem is None and target is None:
            problem = f"{relative} leads out of the output directory"
        elif problem is None and target is not None and _same_file(target, template_path):
            problem = f"{relative} would overwrite the template"
        elif problem is None and target is not None and (named := template._names(target)) is not None:
            problem = f"{relative} would overwrite '{named}', a file of the template"
        elif problem is None and target is not None and args.save_answers and _same_file(target, Path(args.save_answers)):
            problem = f"--save-answers names {relative}, which assembly writes"
        elif problem is None and target is not None and args.answers and _same_file(target, Path(args.answers)):
            problem = f"{relative} would overwrite the answers"
    if problem is not None:
        print(f"error: {problem}; nothing was written", file=sys.stderr)
        return EXIT_ERROR
    for relative, text in outputs.items():
        try:
            _write(targets[relative], text)  # an emptied file is written as zero bytes
        except (OSError, UnicodeEncodeError) as exc:
            print(f"error: cannot write {relative}: {exc}; the output is incomplete", file=sys.stderr)
            return EXIT_ERROR
    return EXIT_OK


def _load_for_questions(
    args: argparse.Namespace,
) -> tuple[Template | None, Answers | None, Diagnostic | None, str | None]:
    """The template and the answers for ``questions``: ``(template, answers, why they cannot be used, failure)``."""
    answers, unusable, failure = _read_answers(Path(args.answers) if args.answers else None)
    if answers is None:
        return None, None, unusable, failure
    path = Path(args.template)
    try:
        return load_template(path, document_root=args.document_root), answers, None, None
    except FrontmatterError as exc:
        return None, None, _frontmatter_diagnostic(exc, path), None
    except (OSError, UnicodeDecodeError) as exc:
        return None, None, None, f"cannot read {path}: {exc}"
    except Exception as exc:
        return None, None, None, f"internal error while reading {path}: {type(exc).__name__}: {exc} (please report this)"


def _location(d: dict[str, Any], template: str, answers: str | None) -> str:
    """Where a problem or diagnostic is, as ``assemble`` shows it: a file by its path from the
    folder of the template, the answers by the path given, and the line."""
    name = d["file"] if answers and d["file"] == answers else _file_name(template, d["file"])
    return f"{name}:{d['line']}: " if d["line"] else f"{name}: "


def _print_diagnostics(diagnostics: list[Diagnostic], args: argparse.Namespace) -> None:
    for d in diagnostics:
        where = _location(diagnostic_dict(d), args.template, args.answers)
        print(f"{where}{d.level}: [{d.rule}] {d.message}", file=sys.stderr)


def _format_form(form: Form, template: str, answers: str | None) -> str:
    """The form as text: the questions reached, then what is wrong, then whether it is ready."""
    data = form.as_dict()
    lines = []
    for question in data["questions"]:
        if not question["reached"]:
            continue
        mark = "!" if question["blocking"] else "?" if question["state"] in ("unanswered", "invalid") else " "
        if question["state"] == "answered":
            detail = f"answered: {question['answer_text']}"
        elif question["state"] == "default":
            detail = f"default: {question['default_text']}"
        elif question["state"] == "invalid":
            detail = f"invalid: {question['problem']}"
        else:
            detail = f"enter {question['hint']}"
        lines.append(f"{mark} {question['id']} ({question['type']}) {question['label']} — {detail}")
    others = sum(1 for question in data["questions"] if not question["reached"])
    if others:
        lines.append(f"  ({others} more, not asked yet or not at all with these answers)")
    for d in data["problems"]:
        lines.append(f"problem: {_location(d, template, answers)}[{d['rule']}] {d['message']}")
    for d in data["diagnostics"]:
        lines.append(f"{d['level']}: {_location(d, template, answers)}[{d['rule']}] {d['message']}")
    lines.append("complete" if data["complete"] else "ready, with blanks left" if data["ready"] else "not ready")
    return "\n".join(lines) + "\n"


def _run_questions(args: argparse.Namespace) -> int:
    template, answers, unusable, failure = _load_for_questions(args)
    if failure is not None:
        print(f"error: {failure}", file=sys.stderr)
        return EXIT_ERROR
    if template is None:  # the frontmatter or the answers cannot be read
        problems = [] if unusable is None else [unusable]
        if args.format == "json":
            _write_stdout(json.dumps({"ready": False, "complete": False, "problems": [diagnostic_dict(d) for d in problems],
                                      "diagnostics": [], "questions": []}, indent=2, allow_nan=False) + "\n",
                          errors="backslashreplace")
        else:
            _print_diagnostics(problems, args)
        return EXIT_DIAGNOSTICS
    try:
        form = template.form(answers)
        if args.format == "json":
            text = json.dumps(form.as_dict(), indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        else:
            text = _format_form(form, args.template, args.answers)
        ready, problems_found = form.ready, bool(template.problems)
    except Exception as exc:
        # Not the template's fault: a bug in this validator, as in ``validate``.
        print(f"error: internal error while listing the questions of {args.template}: "
              f"{type(exc).__name__}: {exc} (please report this)", file=sys.stderr)
        return EXIT_ERROR
    _write_stdout(text, errors="backslashreplace")
    if problems_found or (args.check and not ready):
        return EXIT_DIAGNOSTICS
    return EXIT_OK


_DOCUMENT_ROOT_HELP = (
    "The directory every file a document refers to must lie within (§2.3). {what} A path such as "
    "../shared/part.lgd that stays within DIR is read like any other; without --document-root it is "
    "valid but not read (the validator says so in check-not-performed), and nothing outside DIR is ever "
    "read. A path that is absolute or begins with a URI scheme is path-not-relative with or without it."
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="legaldown",
        description=(
            "LegalDown reference validator "
            f"(specification {SPEC_VERSION}; Validate and Assemble, all files)."
        ),
    )
    parser.add_argument("--version", action="version", version=f"legaldown {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser(
        "validate",
        help="Validate LegalDown documents.",
        description=(
            "Validate LegalDown documents. Diagnostics go to standard output, the summary to "
            "standard error. Exit status 0 when clean, 1 when diagnostics are found (errors, "
            "or any with --strict), 2 when a file cannot be read."
        ),
    )
    validate.add_argument(
        "paths",
        nargs="+",
        help="Files or directories to validate (directories are searched recursively).",
    )
    validate.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    validate.add_argument(
        "--ignore",
        action="append",
        metavar="RULE_ID",
        help="Suppress a rule by its stable id (repeatable), e.g. --ignore def-unreferenced.",
    )
    validate.add_argument(
        "--final",
        action="store_true",
        help=(
            "Check that documents are ready for signature: a remaining placeholder, "
            "drafting note, or template construct is an error, and so is a file that was not read (§16.12)."
        ),
    )
    validate.add_argument(
        "--fragment",
        action="store_true",
        help=(
            "Validate each file as an include fragment or attachment file on its own (§12.2, §12.4; "
            "--fragment-kind says which): no frontmatter is expected, and what only the including document can settle (a party, "
            "attachment or question it declares, a section or term it defines) is reported "
            "with \"host_dependent\": true in JSON and \"(host-dependent)\" in text, and does not "
            "affect the exit status."
        ),
    )
    validate.add_argument(
        "--fragment-kind",
        choices=("include", "attachment"),
        default=None,
        help=(
            "With --fragment: what the files are to the document that uses them, include (the "
            "default; an {{include:}} fragment, §12.2) or attachment (a LegalDown attachment file, "
            "§12.4, whose first heading is level 2)."
        ),
    )
    host = validate.add_mutually_exclusive_group()
    # dest is not `template`: assemble and questions have that argument.
    host.add_argument(
        "--template",
        action="store_const",
        const=True,
        default=None,
        dest="host_template",
        help=(
            "With --fragment: the document that includes the fragments is a template (§15), so "
            "they are checked as parts of one. Without --template or --no-template, a fragment is "
            "a template only when it holds a condition or a {{choose:}}."
        ),
    )
    host.add_argument(
        "--no-template",
        action="store_const",
        const=False,
        dest="host_template",
        help=(
            "With --fragment: the including document is not a template, so it declares no "
            "question for a condition or {{choose:}} to name."
        ),
    )
    validate.add_argument(
        "--document-root",
        metavar="DIR",
        help=_DOCUMENT_ROOT_HELP.format(
            what="Each document is read from its own directory, which must be within DIR; a path that "
            "escapes DIR is path-outside-root.",
        ),
    )
    validate.add_argument(
        "--warnings-as-errors",
        action="store_true",
        help="Report warnings at error severity.",
    )
    validate.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero when any diagnostic is reported, not just errors.",
    )
    validate.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress the trailing summary line.",
    )
    validate.set_defaults(func=_run_validate)

    assemble_cmd = sub.add_parser(
        "assemble",
        help="Assemble a template with an answers set (§T7).",
        description=(
            "Assemble a template with an answers set (§T7). Its included files, LegalDown "
            "attachment files and linked translations are read relative to the template and assembled "
            "with it. A template with Errors, or with a file that is not read, is refused, and the "
            "result is validated before it is written. Exit status as for validate."
        ),
    )
    assemble_cmd.add_argument("template", help="The template file.")
    assemble_cmd.add_argument(
        "--answers", metavar="FILE", help="YAML or JSON map of question ids to answers (§T7.1)."
    )
    assemble_cmd.add_argument(
        "--document-root",
        metavar="DIR",
        help=_DOCUMENT_ROOT_HELP.format(
            what="The template must be within DIR, else it reads nothing; a kept file read from outside "
            "the template's directory has its ../ in its path, which -o does not write (it refuses "
            "an output that leads out of the output directory)."
        ),
    )
    assemble_cmd.add_argument(
        "-o",
        "--output",
        metavar="DIR",
        help=(
            "Write the assembled document, and the included files, attachment files and "
            "translations it keeps, under DIR at their relative paths. Without it the template is "
            "written to standard output."
        ),
    )
    assemble_cmd.add_argument(
        "-i",
        "--interactive",
        action="store_true",
        help=(
            "Ask, in the terminal, for the answers --answers does not give, as the "
            "questions are reached (prompts go to standard error). Without a terminal "
            "it lists what must still be answered and exits 1, or assembles if nothing must be."
        ),
    )
    assemble_cmd.add_argument(
        "--save-answers",
        metavar="FILE",
        help="Write the answers used, with those typed, to FILE (YAML), also after an interruption or a failure.",
    )
    assemble_cmd.set_defaults(func=_run_assemble)

    questions_cmd = sub.add_parser(
        "questions",
        help="List what a template asks, given the answers so far (§T7).",
        description=(
            "List the questions a template asks given the answers so far: those reached, "
            "which are unanswered, which stop assembly, and what is wrong with the answers. "
            "Exit status 0 unless the template has problems or cannot be read, or, with "
            "--check, is not ready to assemble."
        ),
    )
    questions_cmd.add_argument("template", help="The template file.")
    questions_cmd.add_argument(
        "--answers", metavar="FILE", help="YAML or JSON map of question ids to answers (§T7.1)."
    )
    questions_cmd.add_argument(
        "--format", choices=("text", "json"), default="text", help="Output format (default: text)."
    )
    questions_cmd.add_argument(
        "--document-root",
        metavar="DIR",
        help=_DOCUMENT_ROOT_HELP.format(what="The template must be within DIR, else it reads nothing."),
    )
    questions_cmd.add_argument(
        "--check", action="store_true", help="Exit non-zero when assembly cannot run with these answers."
    )
    questions_cmd.set_defaults(func=_run_questions)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "host_template", None) is not None and not args.fragment:
        parser.error("--template and --no-template are only valid with --fragment")
    if getattr(args, "fragment_kind", None) is not None and not args.fragment:
        parser.error("--fragment-kind is only valid with --fragment")
    if isinstance(sys.stdout, io.TextIOWrapper):
        # A character that the encoding of the output does not have (a file in a Windows code page) is
        # written as an escape: it must not end the report.
        sys.stdout.reconfigure(errors="backslashreplace")
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
