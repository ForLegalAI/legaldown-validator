"""Specification 0.2: template questions (§T2) and the placeholder and
frontmatter rules they tightened (§3.10, §10.7, §12.2)."""
from __future__ import annotations

import pytest

from legaldown import item_text, serialize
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


def _validate(frontmatter: str = "", body: str = "Text."):
    source = f"---\ntitle: Fixture\n{_SIDES}{frontmatter}---\n\n# Terms {{#terms}}\n\n{body}\n"
    return validate(parse(source, filename="t.lgd"))


# ── Placeholders (§10.7) ──────────────────────────────────────────


def test_unit_is_defined_only_for_duration_placeholders():
    result = _validate(body="For {{placeholder: term, type=money, unit=MO}}.")
    assert result.rules() == {"directive-unknown-param"}


def test_a_frontmatter_currency_counts_for_consistency():
    result = _validate(
        'subtitle: "Fee {{placeholder: fee, type=money, currency=EUR}}"\n',
        "Pay {{placeholder: fee, type=money, currency=USD}}.",
    )
    assert "placeholder-type-inconsistent" in result.rules("error")


def test_an_occurrence_may_leave_the_currency_open():
    result = _validate(
        body="{{placeholder: fee, type=money, currency=EUR}} and {{placeholder: fee, type=money}}."
    )
    assert result.diagnostics == []


# ── Questions and placeholder types (§T2) ───────────────────────

_QUESTIONS = """questions:
  fee:
    type: money
    prompt: Fixed fee
  start:
    type: date
  forum:
    type: choice
    choices:
      courts: State courts
      arbitration: ICC arbitration
"""


def test_inline_type_must_equal_the_declared_type():
    result = _validate(_QUESTIONS, "Pay {{placeholder: fee, type=date}}.")
    assert "placeholder-question-mismatch" in result.rules("error")


def test_a_placeholder_cannot_use_a_decision_question():
    result = _validate(_QUESTIONS, "Disputes go to {{placeholder: forum}}.")
    assert "placeholder-question-mismatch" in result.rules("error")


def test_a_money_default_may_be_the_amount_when_every_placeholder_fixes_the_currency():
    frontmatter = "questions:\n  fee:\n    type: money\n    default: '100.00'\n"
    fixed = _validate(frontmatter, "{{placeholder: fee, currency=EUR}}")
    assert "question-invalid" not in fixed.rules()
    partly = _validate(frontmatter, "{{placeholder: fee, currency=EUR}} {{placeholder: fee}}")
    assert "question-invalid" in partly.rules("error")


def test_a_default_must_agree_with_the_fixed_currency():
    frontmatter = (
        "questions:\n  fee:\n    type: money\n    default:\n"
        "      amount: '100.00'\n      currency: USD\n"
    )
    result = _validate(frontmatter, "{{placeholder: fee, currency=EUR}}")
    assert "question-invalid" in result.rules("error")


def test_a_templates_attachments_must_be_line_editable():
    attachments = "attachments:\n  - title: Schedule\n    id: schedule\n    file: s.pdf\n"
    body = "See {{attach: schedule}}."
    assert "question-invalid" not in _validate(attachments, body).rules()
    template = attachments + "questions:\n  client:\n    type: text\n"
    assert "question-invalid" in _validate(template, body).rules("error")


def test_a_templates_undeclared_placeholder_id_cannot_be_a_yaml_word():
    body = "Answer: {{placeholder: no}}."
    assert "question-invalid" not in _validate(body=body).rules()
    template = "questions:\n  client:\n    type: text\n"
    assert "question-invalid" in _validate(template, body).rules("error")


def test_questions_and_conditional_attachments_round_trip():
    frontmatter = (
        'legaldown: "0.2"\n' + _QUESTIONS
        + "attachments:\n  - id: dpa\n    title: DPA\n    file: dpa.lgd\n    when: personal-data\n"
    )
    source = f"---\ntitle: Fixture\n{_SIDES}{frontmatter}---\n\n# Terms {{#terms}}\n\nText.\n"
    document = parse(source)
    again = parse(serialize(document))
    assert again.metadata == document.metadata
    assert again.metadata.legaldown == "0.2"
    assert again.metadata.attachments[0].when == "personal-data"


# ── Frontmatter placeholders (§3.10) ──────────────────────────────


def test_placeholders_in_titles_of_references_are_checked_value_fields():
    frontmatter = (
        'amends:\n  title: "{{placeholder: msa, type=bogus}}"\n'
        'supersedes:\n  title: "{{placeholder: nda, type=bogus}}"\n'
    )
    result = _validate(frontmatter)
    assert "placeholder-in-structural-field" not in result.rules()
    assert [d.rule for d in result.diagnostics if d.level == "error"] == [
        "placeholder-type-invalid",
        "placeholder-type-invalid",
    ]


# ── Include-only paragraphs (§12.2) ───────────────────────────────


# ── Review follow-ups ─────────────────────────────────────────────


@pytest.mark.parametrize(
    "questions",
    [
        'questions:\n  "abc\\n":\n    type: text\n',
        'questions:\n  forum:\n    type: choice\n    choices:\n      "a\\n": A\n      b: B\n',
    ],
)
def test_an_id_ending_in_a_line_break_is_not_an_identifier(questions):
    assert "question-invalid" in _validate(questions).rules("error")


def test_keys_yaml_reads_as_booleans_stay_distinct_and_as_written():
    frontmatter = "questions:\n  yes:\n    type: text\n  true:\n    type: date\n"
    result = _validate(frontmatter)
    messages = [d.message for d in result.diagnostics if d.rule == "question-invalid"]
    assert len(messages) == 2
    assert any("'yes'" in message for message in messages)
    source = f"---\ntitle: Fixture\n{_SIDES}{frontmatter}---\n"
    document = parse(source)
    assert list(document.metadata.questions) == ["yes", "true"]
    assert parse(serialize(document)).metadata == document.metadata


def test_an_empty_attachments_key_in_a_template_is_line_editable():
    frontmatter = "attachments:\nquestions:\n  client:\n    type: text\n"
    assert "question-invalid" not in _validate(frontmatter, "{{placeholder: client}}").rules()


def test_an_unquoted_version_is_read_as_written():
    result = _validate("legaldown: 0.10\n")
    assert "legaldown-version-newer" in result.rules("warning")
    source = f"---\ntitle: Fixture\n{_SIDES}legaldown: 0.10\n---\n"
    assert parse(source).metadata.legaldown == "0.10"


@pytest.mark.parametrize("frontmatter", ["questions: {}\n", "attachments: []\nquestions: {}\n"])
def test_empty_flow_collections_have_nothing_to_edit(frontmatter):
    assert "question-invalid" not in _validate(frontmatter).rules()


def test_two_currencies_on_one_blank_are_reported_once():
    body = (
        "{{placeholder: fee, type=money, currency=USD}} {{placeholder: fee, type=money, currency=EUR}}"
        " {{placeholder: fee, type=money, currency=EUR}}"
    )
    rules = [d.rule for d in _validate(body=body).diagnostics]
    assert rules.count("placeholder-type-inconsistent") == 1


def test_a_frontmatter_occurrence_counts_even_with_the_wrong_type():
    frontmatter = (
        'subtitle: "{{placeholder: client, type=date}}"\n'
        "questions:\n  client:\n    type: text\n    default: 'A {{b'\n"
    )
    result = _validate(frontmatter, "{{placeholder: client}}")
    assert "question-invalid" in result.rules("error")


@pytest.mark.parametrize("when", ["no", "on", "true"])
def test_an_attachment_condition_is_read_as_written(when):
    source = (
        f"---\ntitle: Fixture\n{_SIDES}attachments:\n"
        f"  - id: dpa\n    title: DPA\n    file: dpa.lgd\n    when: {when}\n---\n"
    )
    document = parse(source)
    assert document.metadata.attachments[0].when == when
    assert parse(serialize(document)).metadata == document.metadata


def test_choice_labels_are_read_as_written():
    frontmatter = "questions:\n  agree:\n    type: choice\n    choices:\n      accept: Yes\n      reject: No\n"
    assert "question-invalid" not in _validate(frontmatter).rules()


def test_a_boolean_default_keeps_its_yaml_type():
    frontmatter = "questions:\n  vat:\n    type: boolean\n    default: true\n"
    assert "question-invalid" not in _validate(frontmatter).rules()


def test_a_placeholder_with_an_invalid_type_is_still_checked_against_its_question():
    result = _validate(_QUESTIONS, "{{placeholder: forum, type=bogus}}")
    assert {"placeholder-type-invalid", "placeholder-question-mismatch"} <= result.rules("error")
    template = _validate("questions:\n  client:\n    type: text\n", "{{placeholder: yes, type=bogus}}")
    assert {"placeholder-type-invalid", "question-invalid"} <= template.rules("error")


def test_an_invalid_unit_fixes_nothing():
    body = "{{placeholder: p, type=duration, unit=M}} {{placeholder: p, type=duration, unit=D}}"
    assert "placeholder-type-inconsistent" not in _validate(body=body).rules()
    frontmatter = "questions:\n  p:\n    type: duration\n    default: 3\n"
    result = _validate(frontmatter, "{{placeholder: p, unit=M}}")
    assert "question-invalid" in result.rules("error")


def test_a_version_takes_ascii_digits_only():
    assert "legaldown-version-newer" not in _validate('legaldown: "\uff10.\uff13"\n').rules()


@pytest.mark.parametrize("default", ["", " null"])
def test_an_empty_default_is_absent(default):
    frontmatter = f"questions:\n  vat:\n    type: boolean\n    default:{default}\n"
    assert "question-invalid" not in _validate(frontmatter).rules()


def test_an_invalid_type_on_a_declared_blank_is_one_error():
    result = _validate(_QUESTIONS, "Pay {{placeholder: fee, type=number}}.")
    assert [d.rule for d in result.diagnostics if d.level == "error"] == ["placeholder-type-invalid"]


# ── Inline choices (§T5) ────────────────────────────────────────

_CHOICES = _QUESTIONS + "  vat:\n    type: boolean\n"


@pytest.mark.parametrize(
    "body",
    [
        'Pay{{choose: vat, true=", plus VAT", false=""}}.',
        "Before {{choose: forum, courts=a court, arbitration=an arbitrator}}.",
        "Before {{choose: forum, arbitration=an arbitrator, courts=a court}}.",
    ],
)
def test_a_choose_listing_every_answer_is_valid(body):
    # The other declared questions are unused here.
    assert _validate(_CHOICES, body).rules() == {"question-unused"}


@pytest.mark.parametrize(
    "body",
    [
        "{{choose: forum, courts=a court}}",  # an answer missing
        "{{choose: vat, true=x, false=y, maybe=z}}",  # not an answer
        "{{choose: forum, courts=a, arbitration=b, note=c}}",
        "{{choose: fee, a=x, b=y}}",  # a value question
        "{{choose: missing, true=x, false=y}}",  # not declared
        "{{choose: vat}}",
    ],
)
def test_a_choose_must_list_exactly_the_answers(body):
    result = _validate(_CHOICES, body)
    assert "choose-invalid" in result.rules("error")
    assert "directive-unknown-param" not in result.rules()


def test_a_choose_makes_the_document_a_template():
    body = '{{choose: vat, true=a, false=b}} {{placeholder: no}}'
    frontmatter = "questions:\n  vat:\n    type: boolean\n"
    assert "question-invalid" in _validate(frontmatter, body).rules("error")


# ── Drafting notes (§T6) ────────────────────────────────────────


@pytest.mark.parametrize("first_line", ["[!DRAFT]", "[!NOTE]", "[!DRAFTING] Use with care."])
def test_a_look_alike_marker_is_an_ordinary_quote(first_line):
    body = f'> {first_line}\n> "Fee" {{{{def: fee}}}} means the fee.\n\nPay the {{{{term: fee}}}}.'
    result = _validate(body=body)
    assert "drafting-note-unrecognized" in result.rules("warning")
    assert "drafting-note-def" not in result.rules()


def test_a_drafting_note_extends_over_lazy_continuation_lines():
    body = '> [!DRAFTING]\n> Guidance.\n"Fee" {{def: fee}} means the fee.\n\nPay the {{term: fee}}.'
    assert "drafting-note-def" in _validate(body=body).rules("error")


def test_references_in_a_drafting_note_are_checked():
    body = "> [!DRAFTING]\n> See {{ref: nowhere}}."
    assert "ref-broken" in _validate(body=body).rules("error")


# ── Terms, insertions, and fragments (§T3, §T5, §T7.3) ─────


@pytest.mark.parametrize(
    "paragraph",
    [
        'The "{{placeholder: short}}" {{def: client}} is the Client.',
        'The "Client {{choose: vat, true=A, false=B}}" {{def: client}} is the Client.',
    ],
)
def test_a_blank_or_choice_in_a_defined_term_is_an_error(paragraph):
    result = _validate("questions:\n  vat:\n    type: boolean\n", paragraph + " {{term: client}}")
    assert "def-term-variable" in result.rules("error")


def test_a_blank_after_the_defined_term_is_fine():
    body = 'The "Client" {{def: client}} is {{placeholder: short}}. See {{term: client}}.'
    assert "def-term-variable" not in _validate(body=body).rules()


@pytest.mark.parametrize(
    "body",
    [
        "- {{placeholder: p}} is due.",
        "1. {{placeholder: p}} is due.",
        "> {{placeholder: p}} is due.",
        "| A | B |\n|---|---|\n| {{placeholder: p}} | x |",
    ],
)
def test_container_content_starts_are_line_starts(body):
    assert "insertion-boundary" not in _validate(body=body).rules()


_TEMPLATE = "questions:\n  vat:\n    type: boolean\n"


# ── The final check (§16.12) ───────────────────────────────────────


def test_the_final_check_rejects_blanks_and_template_constructs():
    frontmatter = (
        'subtitle: "For {{placeholder: client}}"\n' + _CHOICES
        + "attachments:\n  - id: dpa\n    title: DPA\n    file: dpa.pdf\n    when: vat\n"
    )
    body = (
        "Pay {{placeholder: fee, currency=EUR}}{{choose: vat, true=a, false=b}} under "
        "{{attach: dpa}}.\n\n> [!DRAFTING]\n> Check the fee."
    )
    source = f"---\ntitle: Fixture\n{_SIDES}{frontmatter}---\n\n# Terms {{#terms}}\n\n{body}\n"
    document = parse(source)
    assert not {"placeholder-unfilled", "template-construct-present"} & validate(document).rules()
    final = [d.rule for d in validate(document, final=True).diagnostics]
    assert final.count("placeholder-unfilled") == 2
    # questions, the attachment condition, the choose, the drafting note
    assert final.count("template-construct-present") == 4


def test_a_final_document_passes_the_final_check():
    result = validate(
        parse(f"---\ntitle: Fixture\n{_SIDES}---\n\n# Terms\n\nText.\n"), final=True
    )
    assert result.diagnostics == []


# ── Lazy continuation lines (CommonMark) ──────────────────────────


def test_a_lazy_line_continues_its_list_item():
    document = parse("---\ntitle: T\n---\n\n# A\n\n- item\ncontinued {#item}\n")
    assert [[item_text(item) for item in b.items] for b in document.sections[0].blocks] == [["item\ncontinued {#item}"]]
    result = validate(document)
    assert "anchor-misplaced" not in result.rules()
    assert "item" in result.index.section_lookup


def test_a_lazy_line_continues_its_quote():
    document = parse("---\ntitle: T\n---\n\n# A\n\n> quoted\ncontinued\n\nAfter.\n")
    assert [(b.kind, b.text) for b in document.sections[0].blocks] == [
        ("quote", "quoted\ncontinued"),
        ("paragraph", "After."),
    ]
    assert parse(serialize(document)).sections == document.sections


@pytest.mark.parametrize(
    ("body", "kinds"),
    [
        ("- item\n---\n", ["unordered_list", "rule"]),
        ("- item\n# B\n", ["unordered_list"]),
        ("> quote\n- item\n", ["quote", "unordered_list"]),
        ("> # Heading\ntext\n", ["quote", "paragraph"]),
        (">\ntext\n", ["quote", "paragraph"]),
    ],
)
def test_block_starts_are_not_lazy_lines(body, kinds):
    document = parse(f"---\ntitle: T\n---\n\n# A\n\n{body}")
    assert [b.kind for b in document.sections[0].blocks] == kinds


def test_a_directive_in_a_leading_defined_term_stays_checked():
    body = '"{{placeholder: short}}" {{def: client}} means the Client. See {{term: client}}.'
    document = parse(f"---\ntitle: T\n{_SIDES}---\n\n# Terms\n\n{body}\n")
    assert document.sections[0].blocks[0].kind != "definition"
    assert "def-term-variable" in validate(document).rules("error")


# ── Review follow-ups (PR B) ──────────────────────────────────────


@pytest.mark.parametrize("quoted", ["> ```\n> code\n", ">     code\n"])
def test_a_line_after_quoted_code_is_not_lazy(quoted):
    document = parse(f"---\ntitle: T\n---\n\n# A\n\n{quoted}plain text\n")
    assert [b.kind for b in document.sections[0].blocks] == ["quote", "paragraph"]


@pytest.mark.parametrize(
    "paragraph",
    [
        'The "{{placeholder: name, note="Party name"}}" {{def: party}} is here.',
        'The "{{choose: vat, true="The Court", false="The Tribunal"}}" {{def: forum}} is here.',
    ],
)
def test_def_term_variable_sees_through_quoted_values(paragraph):
    result = _validate("questions:\n  vat:\n    type: boolean\n", paragraph)
    assert "def-term-variable" in result.rules("error")


@pytest.mark.parametrize(
    ("body", "kinds"),
    [
        ("- \nlazy text\n", ["unordered_list", "paragraph"]),
        ("> quote\n<!-- editor note -->\n", ["quote", "html"]),
    ],
)
def test_lines_that_cannot_continue_a_paragraph_are_not_lazy(body, kinds):
    document = parse(f"---\ntitle: T\n---\n\n# A\n\n{body}")
    assert [b.kind for b in document.sections[0].blocks] == kinds


def test_a_quote_whose_first_line_is_blank_is_not_a_drafting_note():
    body = '>\n> [!DRAFTING]\n> "Fee" {{def: fee}} means the fee.\n\nPay the {{term: fee}}.'
    document = parse(f"---\ntitle: T\n{_SIDES}---\n\n# A\n\n{body}\n")
    assert not {"drafting-note-def", "template-construct-present"} & validate(
        document, final=True
    ).rules()
    assert parse(serialize(document)).sections == document.sections


# ── Quote extents, one scanner for every quote (second review) ────

_DEF_LINE = '"Fee" {{def: fee}} means money.'


def test_quote_lines_in_an_items_code_are_code():
    body = "- Example:\n  ```\n  > [!NOTE]\n  > [!DRAFTING]\n  ```"
    result = validate(
        parse(f"---\ntitle: T\n{_SIDES}---\n\n# A\n\n{body}\n"), final=True
    )
    assert not {"drafting-note-unrecognized", "template-construct-present"} & result.rules()


def test_blanks_in_a_drafting_note_are_never_inserted():
    body = "> [!DRAFTING]\n> Use **{{placeholder: x}}** here."
    assert "insertion-boundary" not in _validate(body=body).rules()


def test_an_empty_questions_key_is_a_template_construct():
    document = parse(f"---\ntitle: T\n{_SIDES}questions:\n---\n\n# A\n\nText.\n")
    assert document.metadata.questions == {}
    assert "template-construct-present" in validate(document, final=True).rules()


# ── Third review ──────────────────────────────────────────────────


@pytest.mark.parametrize("first", ["> # T", ">", "> ---", "> <!-- c -->"])
def test_an_items_text_after_a_closed_quote_is_not_quoted(first):
    document = parse(f"---\ntitle: T\n---\n\n# A\n\n- {first}\n  text after quote\n")
    item = document.sections[0].blocks[0].items[0]
    assert (item.blocks[-1].kind, item.blocks[-1].text) == ("paragraph", "text after quote")
    assert parse(serialize(document)).sections == document.sections


# ── Fourth review ─────────────────────────────────────────────────


def test_an_item_anchor_may_precede_a_note_in_the_item():
    body = "- Pay the fee. {#fee}\n  > [!DRAFTING]\n  > Negotiable.\n\nSee {{ref: fee}}."
    result = _validate(body=body)
    assert not {"anchor-misplaced", "ref-broken"} & result.rules()


@pytest.mark.parametrize(
    "continuation",
    ["<https://intranet/policy> and", "<b>bold</b> text and"],
)
def test_an_autolink_or_inline_tag_continues_a_drafting_note(continuation):
    body = f'> [!DRAFTING]\n> See the policy at\n{continuation} "Foo" {{{{def: foo}}}} x\n\nUse {{{{term: foo}}}}.'
    assert "drafting-note-def" in _validate(body=body).rules("error")


@pytest.mark.parametrize("html", ["<div>", "<!-- note -->", "</table>"])
def test_an_html_block_start_ends_a_quote(html):
    document = parse(f"---\ntitle: T\n---\n\n# A\n\n> quote\n{html}\n")
    assert [b.kind for b in document.sections[0].blocks] == ["quote", "html"]


def test_text_after_a_link_reference_label_is_a_paragraph():
    assert "insertion-boundary" not in _validate(body="[Note]: {{placeholder: x}} shall pay.").rules()


# ── Fifth review: date/text answer validation (§T7.1) ─────────────


# ── The template decision (§15), shared with assembly ───────────
