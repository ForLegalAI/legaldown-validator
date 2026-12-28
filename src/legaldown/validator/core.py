"""``validate``: the checks of the specification on one document and its files."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from ..files import LoadFile
from ..models import Document
from ..source import SourceFile
from .access import Access
from .combined import CombinedCheck
from .index import build_index
from .linked import TranslationCheck, import_definitions
from .parts import Check, Part, Unread
from .reading import read_document
from .result import ValidationResult

FragmentKind = Literal["include", "attachment"]


def validate(
    document: Document,
    *,
    final: bool = False,
    fragment: bool = False,
    fragment_kind: FragmentKind | None = None,
    template: bool | None = None,
    resolve: LoadFile | None = None,
    document_root: str | os.PathLike[str] | None = None,
) -> ValidationResult:
    """Validate a LegalDown document (§16, §T10) and build its lookup indices.

    A document that says what its source says is checked on that source, and its
    diagnostics give the lines there. One built or changed in code is checked as
    ``serialize`` would write it; its diagnostics have no line (those in the other
    files it names have).

    Parameters
    ----------
    document:
        A ``Document``, from ``load`` or ``parse``.
    final:
        Apply the final check (§16.12): the document is meant for signature,
        so a remaining blank or template construct is an Error.
    fragment:
        The document is an included file or a LegalDown attachment file (§12.2),
        validated without the document that uses it. What that document may
        settle — a party, a question, a definition or a heading that the
        fragment names — is still reported, and marked ``Diagnostic.host_dependent``.
    fragment_kind:
        Only with *fragment*: ``"include"`` (the default) or ``"attachment"``, whose
        first heading is ``##`` and which takes conditions and drafting notes in a template.
    template:
        Only with *fragment*: whether the document that uses it is a template.
        By default it is one when the fragment holds a condition or a ``{{choose:}}``.
    resolve:
        Reads a file that the document names: ``(path) -> text | None``, with
        ``None`` for one that is not there. The path is relative to the document's
        folder, normalized; only one that would read as a URI without it keeps its
        ``./`` (``./a:b.lgd``). By default the files are read from the folder of
        ``document.path`` (``file_loader``); a document without a path reads none.
        ``check-not-performed`` names the files that were not read (§17.2).
    document_root:
        The directory every file must lie within (§2.3). A path that leads out of it
        is ``path-outside-root``. Without one, a file outside the document's own
        folder is not read, and ``check-not-performed`` says so: a document that
        one does not control must not read what it names.
    """
    if not fragment and (fragment_kind is not None or template is not None):
        raise ValueError("fragment_kind and template are only for validate(fragment=True)")
    if fragment_kind not in (None, "include", "attachment"):
        raise ValueError(f"fragment_kind must be 'include' or 'attachment', not {fragment_kind!r}")
    return analyse(
        document, final=final, fragment=(fragment_kind or "include") if fragment else None, template=template,
        resolve=resolve, document_root=document_root,
    ).result()


def is_template(document: Document) -> bool:
    """True if *document* is a template (§15): it declares ``questions``, carries a condition
    or holds a ``{{choose:}}``. Its own text decides, not the files it names; ``validate`` reads those
    too (``DocumentIndex.is_template``)."""
    check = Check(Access.of(None, None, None))
    read_document(check, Part(SourceFile.of(document), name=document.filename or ""))
    return check.is_template


class Analysis:
    """A validated document with everything the checks collected, as assembly needs it."""

    def __init__(self, check: Check, combined: CombinedCheck) -> None:
        self.check = check
        self.combined = combined
        self.metadata = combined.metadata

    def result(self) -> ValidationResult:
        return ValidationResult(
            diagnostics=self.check.sorted_diagnostics(), index=build_index(self.check, self.combined),
        )


def analyse(
    document: Document,
    *,
    final: bool = False,
    fragment: FragmentKind | None = None,
    template: bool | None = None,
    resolve: LoadFile | None = None,
    document_root: str | os.PathLike[str] | None = None,
    access: Access | None = None,
    path_from: str = "",
) -> Analysis:
    """``validate`` with what it collected. *access* reads the files in place of *resolve* and
    *document_root*, and *path_from* is then the path of the document from the folder that
    *access* starts from, when that is another document's (a linked translation)."""
    if access is None:
        access = Access.of(None if document.path is None else Path(document.path), resolve, document_root)
    check = Check(access, final=final, standalone=fragment is not None)
    file = SourceFile.of(document)
    main = Part(file, name=path_from or document.filename or "", path=path_from)
    if fragment is not None:
        main.role = fragment
        main.above = 1 if fragment == "attachment" else None
    metadata = read_document(check, main, template=template)
    imported = import_definitions(check, metadata)
    combined = CombinedCheck(check, metadata, imported)
    combined.run()
    TranslationCheck(check, metadata, combined).run()
    _not_performed(check)
    return Analysis(check, combined)


def _not_performed(check: Check) -> None:
    """The one diagnostic that names the files not read and the checks left out (§17.2)."""
    unread = [each for each in check.unread if each.mentioned]
    if not unread:
        return

    def level(each: Unread) -> str:
        if check.final and each.blocks_final:
            return "error"
        return "info" if each.kind == "existence" else "warning"

    worst = next(found for found in ("error", "warning", "info") if any(level(each) == found for each in unread))
    first = min((each for each in unread if level(each) == worst), key=lambda each: each.order)
    names = list(dict.fromkeys(each.name for each in unread if each.kind != "existence"))
    looked = list(dict.fromkeys(each.name for each in unread if each.kind == "existence"))
    parts = []
    if names:
        parts.append(f"not read: {', '.join(names)}; not checked: their content, and what it could declare or use")
    if looked:
        parts.append(f"not looked for: {', '.join(looked)}")
    part = next((each for each in check.parts if each.name == first.file), check.main)
    check.report("check-not-performed", part, first.line, "; ".join(parts), level=worst)
