"""The rules of §16 and §T10 that this package reports, with the level of each."""
from __future__ import annotations

_ERRORS = """
    heading-skip heading-not-plain heading-depth heading-underlined anchor-duplicate anchor-format
    directive-malformed directive-unknown path-not-relative path-outside-root image-file-missing
    comment-malformed code-indented code-unclosed link-definition table-excess-cells
    ref-broken ref-targets-attachment term-undefined
    def-duplicate-id def-term-variable def-no-quoted-span def-autogen-collision
    date-invalid money-invalid-amount money-missing-currency party-unknown duration-invalid-value
    duration-invalid-unit text-invalid placeholder-id-malformed placeholder-type-invalid
    placeholder-type-inconsistent insertion-boundary placeholder-in-structural-field label-invalid
    party-id-duplicate party-id-format party-type-invalid
    frontmatter-invalid-yaml metadata-form-invalid title-missing metadata-field-missing
    date-of-birth-invalid representative-name-empty
    translation-file-missing translation-hierarchy-mismatch translation-anchor-mismatch
    translation-def-mismatch translation-language-set-mismatch translation-implicit-id
    amends-title-empty amends-file-missing amends-cycle
    attachment-id-duplicate attachment-id-collision attachment-title-empty attachment-file-missing
    attach-undeclared
    include-not-alone include-file-missing include-not-legaldown include-nested
    fragment-has-frontmatter fragment-heading-level fragment-repeated
    placeholder-unfilled template-construct-present old-syntax
    question-invalid placeholder-question-mismatch condition-invalid condition-reference-unsafe
    choose-invalid drafting-note-invalid drafting-note-def template-fragment-invalid
    translation-template-mismatch
    answer-missing answer-invalid
"""
_WARNINGS = """
    anchor-misplaced anchor-autogen-collision anchor-lossy-slug heading-hardcoded-number
    directive-unknown-param brace-stray value-curly-quote list-suspicious link-address-invalid raw-html
    def-lossy-slug def-emphasis def-unreferenced
    money-unknown-currency money-amount-ambiguous placeholder-unknown-currency
    frontmatter-absent language-code-invalid authoritative-not-declared legaldown-version-newer
    translation-position-mismatch translation-authoritative-absent amend-def-override
    check-not-performed attachment-number-mismatch attachment-unreferenced include-text-after
    question-unused condition-never-true drafting-note-unrecognized
    answer-unknown
"""

#: Each rule id and its level: ``error``, ``warning`` or ``info``. A few have another level in the
#: cases the specification names: directive-unknown, placeholder-unknown-currency, check-not-performed.
RULES: dict[str, str] = (
    dict.fromkeys(_ERRORS.split(), "error")
    | dict.fromkeys(_WARNINGS.split(), "warning")
    | {"amend-term-unresolvable": "info"}
)

#: The rules of the specification that depend on the style template or concern rendered
#: output, which a renderer reports and this package does not.
RENDERER_RULES: frozenset[str] = frozenset({"ref-not-enumerated", "ref-ambiguous", "content-not-rendered"})
