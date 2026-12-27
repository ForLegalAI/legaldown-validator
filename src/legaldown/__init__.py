"""legaldown — Reference implementation of the LegalDown document format.

Parse, serialize, and validate LegalDown documents, and assemble templates.
Every diagnostic carries the specification's stable rule id (§16.1), so
tooling can filter, suppress, or escalate individual checks. Only external
dependency: PyYAML.

``legaldown`` is the workflow and the document model; tools that read
LegalDown source the way the validator does use ``legaldown.syntax`` and
``legaldown.grammar``.

Quick start::

    from legaldown import load, serialize, validate

    doc = load("contract.lgd")
    result = validate(doc)
    for diagnostic in result.diagnostics:
        print(diagnostic.level, diagnostic.rule, diagnostic.message)
    if result.is_valid:
        print(serialize(doc))  # save(doc) writes it back to the file
"""
from __future__ import annotations

# The category legaldown's deprecation warnings are raised with (none are, at present)
from ._deprecation import LegaldownDeprecationWarning

# Templates and their assembly (LegalDown Templates)
from .answers import Answers, AnswersError, Question, load_answers, parse_answers
from .assembly import AssemblyResult
from .files import LoadFile, file_loader

# Parser & serializer
from .frontmatter import FrontmatterError

# Compatibility: the ``grammar`` and ``syntax`` names imported here, and the
# dict factories with ``BLOCK_DEFAULTS``, left ``__all__`` in 0.4.0 but still
# import from ``legaldown``, as the same objects and without a warning. Their
# supported home is the tooling API, ``legaldown.grammar`` and
# ``legaldown.syntax``; for ``document_from_dict`` and ``document_to_dict`` it is
# ``Document.from_dict`` and ``Document.to_dict`` (``models`` is internal, and
# the other factories and ``empty_document`` have no home but this one).
from .grammar import DELIMITER_PAIRS, DIRECTIVE_PARAMS, KNOWN_DIRECTIVES, slugify_identifier  # noqa: F401
from .models import (  # noqa: F401 -- BLOCK_DEFAULTS and the *_from_dict factories are kept for compatibility
    BLOCK_DEFAULTS,
    Amends,
    Attachment,
    Block,
    Document,
    ListItem,
    Metadata,
    Party,
    Representative,
    Section,
    block_from_dict,
    document_from_dict,
    document_to_dict,
    empty_document,
    metadata_from_dict,
    party_from_dict,
    section_from_dict,
)
from .parser import load, parse
from .serializer import save, serialize

# The LegalDown specification version this implementation targets.
from .specification import SPEC_VERSION
from .syntax import (  # noqa: F401 -- kept for compatibility
    DefinitionAnchor,
    DefinitionRef,
    Directive,
    Fragment,
    ListFragment,
    block_fragments,
    collect_definitions,
    collect_source_directives,
    definition_lookup,
    find_definition_anchors,
    id_term,
    is_drafting_note,
    is_escaped,
    item_text,
    iter_directives,
    list_fragments,
    list_items,
    render_block,
    render_item,
)
from .template import Form, Template, load_template, parse_template

# Validator
from .validator import (
    Blank,
    Diagnostic,
    DocumentIndex,
    InlineValues,
    PlacedMarker,
    SectionIndexEntry,
    ValidationResult,
    is_template,
    validate,
)

__version__ = "0.7.0"

#: What this implementation claims (§17.1), and for which files. Rendering is not among it. Which
#: files it reads: https://github.com/ForLegalAI/legaldown-validator/blob/main/CONFORMANCE.md
CAPABILITIES: dict[str, str] = {"validate": "all files", "assemble": "all files"}

__all__ = [
    # Package metadata
    "__version__",
    "SPEC_VERSION",
    "CAPABILITIES",
    # Core workflow
    "load",
    "parse",
    "FrontmatterError",
    "save",
    "serialize",
    "validate",
    # Templates (§T1 to §T10)
    "load_template",
    "parse_template",
    "load_answers",
    "parse_answers",
    "Answers",
    "AnswersError",
    "Template",
    "Form",
    "AssemblyResult",
    "Question",
    "LoadFile",
    "file_loader",
    # Result types
    "ValidationResult",
    "DocumentIndex",
    "InlineValues",
    "SectionIndexEntry",
    "Blank",
    "Diagnostic",
    "PlacedMarker",
    # What validate decides, on its own (§15)
    "is_template",
    # Document model
    "Document",
    "Metadata",
    "Section",
    "Block",
    "ListItem",
    "Party",
    "Representative",
    "Amends",
    "Attachment",
    # The category of the deprecation warnings legaldown raises (none at present), kept so that a
    # ``warnings`` filter naming it keeps working
    "LegaldownDeprecationWarning",
]
