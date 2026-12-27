"""Specification 0.2: conditions, alternatives, and reference safety
(§5.5, §5.7, §T3, §T4)."""
from __future__ import annotations

import pytest

from legaldown import serialize
from legaldown.markers import Marker, split_heading
from legaldown.parser import parse
from legaldown.validator import validate

_SIDES = """parties:
  - id: acme
    legal_name: Acme
    type: legal_entity
  - id: beta
    legal_name: Beta
    type: legal_entity
"""
_QUESTIONS = """questions:
  vat:
    type: boolean
  forum:
    type: choice
    choices:
      courts: State courts
      arbitration: ICC arbitration
"""


def _parse(body: str, frontmatter: str = _QUESTIONS):
    return parse(f"---\ntitle: Fixture\n{_SIDES}{frontmatter}---\n\n{body}\n")


def _original(**terms: str) -> str:
    """A LegalDown file declaring the definitions *terms* (id=term), as an
    amended original or an attachment file does."""
    declared = "".join(f'"{term}" {{{{def: {id}}}}} means x.\n\n' for id, term in terms.items())
    return f"---\ntitle: Original\n---\n\n# Terms\n\n{declared}"


def _rules(body: str, frontmatter: str = _QUESTIONS, **options) -> set[str]:
    return validate(_parse(body, frontmatter), **options).rules()


# ── Markers (§T3) ───────────────────────────────────────────────


def test_a_heading_marker_is_split_from_its_text():
    assert split_heading("Non-Solicitation {#non-solicit when=non-solicit}") == (
        "Non-Solicitation",
        Marker("non-solicit", "non-solicit"),
    )
    assert split_heading("Scope {when=vat}") == ("Scope", Marker("", "vat"))
    assert split_heading("Scope {#a #b}") == ("Scope {#a #b}", Marker())


def test_a_conditional_heading_round_trips_and_its_identifier_is_generated():
    document = _parse("# Services {when=vat}\n\nText.")
    section = document.sections[0]
    assert (section.title, section.identifier, section.condition) == ("Services", "", "vat")
    assert "\n# Services {when=vat}\n" in serialize(document)
    result = validate(document)
    assert result.index.sections[0].identifier == "services"
    assert document.sections[0].identifier == ""  # validation leaves the document as it was


# ── condition-invalid (§T3) ─────────────────────────────────────


@pytest.mark.parametrize(
    "body",
    [
        "# A {when=missing}\n\nText.",  # not declared
        "# A {when=vat:yes}\n\nText.",  # a value on a boolean
        "# A {when=forum}\n\nText.",  # no value on a choice
        "# A {when=forum:mediation}\n\nText.",  # not a declared choice
        "# A {when=Forum}\n\nText.",  # not in the identifier format
        "# A\n\nText. {when=missing}",
        "# A\n\n- item {#i when=missing}",
    ],
)
def test_an_invalid_condition_is_reported(body):
    assert "condition-invalid" in _rules(body)


def test_an_attachment_condition_is_checked():
    frontmatter = _QUESTIONS + "attachments:\n  - id: dpa\n    title: DPA\n    file: dpa.pdf\n    when: missing\n"
    assert "condition-invalid" in _rules("# A\n\nSee {{attach: dpa}}.", frontmatter)


def test_valid_conditions_are_valid():
    body = (
        "# A {when=vat}\n\nText. {when=forum:courts}\n\n- item {#i when=!forum:arbitration}\n"
        "- other {when=forum:courts}"
    )
    assert _rules(body) == set()


# ── condition-never-true (§T4) ──────────────────────────────────


@pytest.mark.parametrize(
    "body",
    [
        "# A {when=vat}\n\n## B {when=!vat}\n\nText.",
        "# A {when=forum:courts}\n\n- item {#i when=forum:arbitration}",
        "# A {when=forum:courts}\n\nText. {when=!forum:courts}",
    ],
)
def test_a_unit_that_can_never_appear_is_a_warning(body):
    assert "condition-never-true" in _rules(body)


def test_compatible_conditions_are_fine():
    body = "# A {when=vat}\n\n## B {when=forum:courts}\n\nText. {when=!forum:arbitration}"
    assert "condition-never-true" not in _rules(body)


# ── Alternatives (§T4) ──────────────────────────────────────────


def test_alternatives_may_share_an_identifier():
    body = (
        "# Disputes {#disputes when=forum:courts}\n\nCourts.\n\n"
        "# Disputes {#disputes when=forum:arbitration}\n\nArbitration.\n\n"
        "# Relief\n\nSee {{ref: disputes}}."
    )
    assert _rules(body) == {"question-unused"}  # vat is declared but not used here


def test_declarations_that_can_appear_together_may_not():
    body = (
        "# Disputes {#disputes when=forum:courts}\n\nCourts.\n\n"
        "# Disputes {#disputes when=vat}\n\nVAT."
    )
    assert "anchor-duplicate" in _rules(body)


@pytest.mark.parametrize(
    "body",
    [
        "# A\n\n- one {#x when=vat}\n- two {#x when=!vat}",
        "# A\n\nOne. {#x when=vat}\n\nTwo. {#x when=!vat}",
    ],
)
def test_item_and_paragraph_alternatives_may_share_an_anchor(body):
    assert "anchor-duplicate" not in _rules(body)


def test_alternative_definitions_may_share_an_identifier():
    body = (
        '# A {when=vat}\n\n"Fee" {{def: fee}} means the fee with VAT.\n\n'
        '# B {when=!vat}\n\n"Fee" {{def: fee}} means the fee.\n\n'
        "# C\n\nPay the {{term: fee}}."
    )
    assert not {"def-duplicate-id", "condition-reference-unsafe"} & _rules(body)


def test_alternative_attachments_may_share_an_id():
    frontmatter = _QUESTIONS + (
        "attachments:\n"
        "  - id: dpa\n    title: DPA\n    file: dpa-a.pdf\n    when: vat\n"
        "  - id: dpa\n    title: DPA\n    file: dpa-b.pdf\n    when: '!vat'\n"
    )
    assert not {"attachment-id-duplicate", "condition-reference-unsafe"} & _rules(
        "# A\n\nSee {{attach: dpa}}.", frontmatter
    )


# ── Generated identifiers (§5.5) ──────────────────────────────────


def test_headings_that_never_appear_together_do_not_collide():
    body = "# Services {when=vat}\n\nA.\n\n# Services {when=!vat}\n\nB."
    result = validate(_parse(body))
    assert [entry.identifier for entry in result.index.sections] == ["services", "services"]
    assert "anchor-autogen-collision" not in result.rules()


# ── Reference safety (§T4) ──────────────────────────────────────


@pytest.mark.parametrize(
    ("body", "unsafe"),
    [
        ("# A {#a when=vat}\n\nText.\n\n# B\n\nSee {{ref: a}}.", True),
        ("# A {#a when=vat}\n\nText.\n\n# B\n\nSee {{ref: a}}. {when=vat}", False),
        ("# A {#a when=vat}\n\nSee {{ref: a}}.", False),
        ("# A {#a when=forum:courts}\n\nText.\n\n# B\n\nSee {{ref: a}}. {when=!forum:arbitration}", False),
        ("# A\n\n- item {#i when=vat}\n\n# B\n\nSee {{ref: i}}.", True),
        ("# A {#a when=vat}\n\nText.\n\n# B\n\n> [!DRAFTING]\n> See {{ref: a}}.", False),
    ],
)
def test_a_reference_must_resolve_whenever_it_is_present(body, unsafe):
    assert ("condition-reference-unsafe" in _rules(body)) == unsafe


def test_terms_and_attachments_are_checked_too():
    frontmatter = _QUESTIONS + "attachments:\n  - id: dpa\n    title: DPA\n    file: dpa.pdf\n    when: vat\n"
    body = '# A {when=vat}\n\n"Fee" {{def: fee}} means the fee.\n\n# B\n\nPay the {{term: fee}} under {{attach: dpa}}.'
    result = validate(_parse(body, frontmatter))
    messages = [d.message for d in result.diagnostics if d.rule == "condition-reference-unsafe"]
    assert len(messages) == 2


# ── Misplaced markers (§5.7, §12.2, §T3) ────────────────────────


# ── Templates and the final check ─────────────────────────────────


def test_a_condition_alone_makes_a_template():
    # The only template construct is a condition: undeclared, so invalid.
    assert "condition-invalid" in _rules("# A {when=vat}\n\nText.", "")


def test_the_final_check_reports_conditions():
    body = "# A {when=vat}\n\nText. {when=!vat}\n\n- item {#i when=vat}"
    result = validate(_parse(body), final=True)
    rules = [d.rule for d in result.diagnostics]
    # the questions key and three conditions
    assert rules.count("template-construct-present") == 4


# ── question-unused (§T2) ───────────────────────────────────────


def test_a_question_used_by_a_condition_is_used():
    body = "# A {when=vat}\n\nText {{choose: forum, courts=a, arbitration=b}}."
    assert "question-unused" not in _rules(body)


def test_an_unused_question_is_a_warning():
    assert "question-unused" in _rules("# A {when=vat}\n\nText.")


def test_a_question_may_be_used_in_a_fragment_the_validator_does_not_read():
    assert "question-unused" not in _rules("# A\n\n{{include: parts/a.lgd}}")


def test_a_unit_that_can_never_appear_is_reported_once():
    body = "# A {when=vat}\n\n- item {when=!vat} and {when=!vat}"
    result = validate(_parse(body))
    assert [d.rule for d in result.diagnostics].count("condition-never-true") == 1


# ── Review follow-ups ─────────────────────────────────────────────

_ALTERNATIVE_ATTACHMENTS = _QUESTIONS + (
    "attachments:\n"
    "  - id: sched\n    title: Schedule\n    file: cz.lgd\n    when: forum:courts\n"
    "  - id: sched\n    title: Schedule\n    file: uk.lgd\n    when: forum:arbitration\n"
)


def _with_attachment_definitions(body: str):
    return validate(
        _parse(body, _ALTERNATIVE_ATTACHMENTS),
        resolve=lambda path: _original(fee=f"Fee ({path})"),
    )


def test_alternative_attachments_may_define_the_same_term():
    result = _with_attachment_definitions("# A\n\nSee {{attach: sched}}. {when=forum:courts}")
    assert "def-duplicate-id" not in result.rules()


def test_a_term_from_a_conditional_attachment_is_checked_for_safety():
    covered = _with_attachment_definitions(
        "# A\n\nSee {{attach: sched}} and the {{term: fee}}. {when=vat}"
    )
    assert "condition-reference-unsafe" not in covered.rules()  # one of the two is always present
    frontmatter = _QUESTIONS + "attachments:\n  - id: s\n    title: S\n    file: s.lgd\n    when: vat\n"
    result = validate(
        _parse("# A\n\nSee {{attach: s}}. {when=vat}\n\nThe {{term: fee}}.", frontmatter),
        resolve=lambda path: _original(fee="Fee"),
    )
    assert "condition-reference-unsafe" in result.rules("error")


@pytest.mark.parametrize("heading", ["# Fees \\{#x}", '# Fees {{placeholder: p, note="{#x}"}}'])
def test_escaped_or_quoted_markers_in_a_heading_are_not_look_alikes(heading):
    assert "anchor-misplaced" not in _rules(f"{heading}\n\nText.", "")


def test_a_question_only_a_placeholder_in_a_heading_names_is_unused():
    # Assembly leaves a directive in a section's heading as written (§4.2, §11.4): it asks nothing (#12).
    frontmatter = "questions:\n  name:\n    type: text\n"
    assert "question-unused" in _rules("# Fees for {{placeholder: name}}\n\nText.", frontmatter)


def test_a_term_redefined_under_a_condition_stays_defined_by_the_original():
    frontmatter = _QUESTIONS + "amends:\n  title: Original\n  file: original.lgd\n"
    body = '# A\n\n"Services" {{def: services}} means x. {when=vat}\n\nWe provide {{term: services}}.'
    result = validate(_parse(body, frontmatter), resolve=lambda path: _original(services="Services"))
    assert "condition-reference-unsafe" not in result.rules()


def test_a_comment_may_follow_a_heading_marker():
    document = _parse("# Termination {when=vat} <!-- optional -->\n\nText.")
    [section] = document.sections
    assert (section.title, section.condition) == ("Termination <!-- optional -->", "vat")
    assert parse(serialize(document)).sections[0].condition == "vat"


def test_a_dotted_path_is_not_a_reference():
    assert "ref-broken" in _rules("# A\n\n## B\n\nSee {{ref: a.b}}.", "")


def test_a_comment_in_a_heading_is_not_part_of_its_identifier():
    result = validate(_parse("# Title {when=vat} <!-- internal note -->\n\nSee {{ref: title}}."))
    assert result.index.sections[0].identifier == "title"
    assert "ref-broken" not in result.rules()


def test_alternatives_share_a_number():
    body = (
        "# Disputes {#disputes when=forum:courts}\n\n## Venue\n\nText.\n\n"
        "# Disputes {#disputes when=forum:arbitration}\n\n## Seat\n\nText.\n\n# Notices\n\nText."
    )
    result = validate(_parse(body))
    assert [s.number for s in result.index.sections] == ["1", "1.1", "1", "1.1", "2"]


def test_what_alternatives_contain_shares_numbers_after_a_skip():
    """Only one alternative is ever present, so what each contains is
    numbered from the same point, skipped levels included (§T8)."""
    body = (
        "# Root\n\n## Choice {#choice when=forum:courts}\n\n### Real\n\n##### Deep One\n\n"
        "## Choice {#choice when=forum:arbitration}\n\n##### Deep Two\n\n## After\n"
    )
    result = validate(_parse(body))
    assert [s.number for s in result.index.sections] == ["1", "1.1", "1.1.1", "1.1.1.1.1", "1.1", "1.1.1.1.1", "1.2"]


def test_a_marker_in_a_heading_comment_is_not_a_marker():
    [section] = _parse("## Fees <!-- was {when=vat} <!-- todo -->\n\nText.").sections
    assert section.condition == ""


def test_a_long_heading_is_parsed_quickly():
    [section] = _parse("# a" + " " * 100_000 + "{#b}\n\nText.").sections
    assert (section.title, section.identifier) == ("a", "b")


# ── Nested list items (§T3, #16) ────────────────────────────────


def test_every_item_a_nested_item_is_in_counts():
    body = "# A\n\n- a {when=vat}\n  - b\n    - c {when=!vat}"
    assert "condition-never-true" in _rules(body)
    # A sibling of the conditional item's parent is not in it.
    assert "condition-never-true" not in _rules("# A\n\n- a {when=vat}\n  - b\n- c {when=!vat}")


@pytest.mark.parametrize(
    ("body", "unsafe"),
    [
        # The anchor is present only with its parent item.
        ("# A\n\n- parent {when=vat}\n  - child {#c}\n\n# B\n\nSee {{ref: c}}.", True),
        ("# A\n\n- parent {when=vat}\n  - child {#c}\n\n# B\n\nSee {{ref: c}}. {when=vat}", False),
        # A reference nested in the same item is present only with it.
        ("# A\n\n- parent {#p when=vat}\n  - See {{ref: p}}.", False),
        ("# A\n\n- parent {when=vat}\n  - child {#c}\n- See {{ref: c}}.", True),
    ],
)
def test_reference_safety_follows_nested_items(body, unsafe):
    assert ("condition-reference-unsafe" in _rules(body)) == unsafe
