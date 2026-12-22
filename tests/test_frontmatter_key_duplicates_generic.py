"""A key written twice in any frontmatter mapping (#131): the reader keeps the last and says nothing of the others.
Each key that a later key of its mapping replaces is reported at its own line as ``ldv-frontmatter-key-duplicate``,
as the entries of ``translations`` and ``field_types`` are (#126, ``test_frontmatter_key_duplicates.py``), which this
leaves to that check."""
from __future__ import annotations

import time
from unittest import mock

import pytest
import yaml

from legaldown import document_from_dict, parse, parser
from legaldown.positions import repeated_keys
from legaldown.validator import validate

RULE = "ldv-frontmatter-key-duplicate"


def _source(front):
    # The frontmatter's lines: `---` is 1, and `front` starts on 2.
    return f"---\n{front}---\n\n# S {{#s}}\n\nText.\n"


def _found(front, **options):
    result = validate(parse(_source(front), filename="t.lgd"), **options)
    return sorted(((d.line, d.level, d.message) for d in result.diagnostics if d.rule == RULE), key=lambda found: found[0])


def _lines(front):
    return [(line, level) for line, level, _message in _found(front)]


def _questions(default):
    return f"questions:\n  q1:\n    type: text\n    default:\n{default}"


# ── a key written twice, anywhere ──

def test_a_top_level_key_written_twice_is_an_error_at_the_one_dropped():
    front = "title: a\ntitle: b\n"
    assert _found(front) == [
        (2, "error", "The frontmatter key `title` is written again at line 3: this entry is ignored.")
    ]
    assert parse(_source(front)).metadata.title == "b"  # the model keeps the last


def test_a_key_written_three_times_draws_a_finding_for_each_one_dropped():
    assert _lines("title: a\ntitle: b\ntitle: c\n") == [(2, "error"), (3, "error")]


def test_a_key_in_a_mapping_in_a_sequence_names_its_place():
    front = "sides:\n  - name: A\n    parties:\n      - name: X\n        name: Y\n"
    assert _found(front) == [
        (5, "error", "The `sides[0].parties[0]` key `name` is written again at line 6: this entry is ignored.")
    ]


def test_the_index_in_the_message_is_the_entrys_position_in_the_sequence():
    front = "parties:\n  - name: X\n  - name: Y\n    name: Z\n"
    (found,) = _found(front)
    assert found[2].startswith("The `parties[1]` key `name`")
    # not the model's index, which counts mappings only: a scalar entry before it still takes its place
    (found,) = _found("parties:\n  - text\n  - {name: Y, name: Z}\n")
    assert found[2].startswith("The `parties[1]` key `name`")


def test_a_repeat_in_a_dropped_entry_is_not_looked_at():
    # The whole entry is ignored: the model never holds what its value says.
    front = "x:\n  a: {b: 1, b: 2}\n  a: {c: 1}\n"
    assert _found(front) == [
        (3, "error", "The `x` key `a` is written again at line 4: this entry is ignored.")
    ]


def test_a_mapping_without_a_repeat_draws_nothing():
    assert _found("title: a\nx:\n  a: 1\n  b: 2\ny:\n  - a: 1\n  - a: 2\n") == []


# ── what is one key ──

def test_the_same_key_written_alike_or_quoted_is_an_error():
    assert _lines("x:\n  fr: a\n  fr: b\n") == [(3, "error")]
    assert _lines('x: {fr: a, "fr": b}\n') == [(2, "error")]
    assert _lines("x:\n  1: a\n  1: b\n") == [(3, "error")]


def test_keys_that_read_as_the_same_text_are_a_warning():
    # Outside a question's `default` every plain scalar is text: `1` and `'1'` are the model's one key.
    front = "x:\n  1: a\n  '1': b\n"
    assert _found(front) == [
        (
            3,
            "warning",
            "The `x` key `1` is the same key as `'1'` once read as text: this entry is ignored, "
            "and the entry at line 4 is the one read.",
        )
    ]


@pytest.mark.parametrize("front", [
    "x:\n  1: a\n  !!str 1: b\n",
    "x:\n  true: a\n  'true': b\n",
    "x:\n  ~: a\n  '~': b\n",
])
def test_keys_that_differ_in_their_yaml_type_are_a_warning(front):
    assert [level for _line, level, _message in _found(front)] == ["warning"]


@pytest.mark.parametrize("front", [
    "x:\n  ~: a\n  null: b\n",
    "x:\n  1: a\n  01: b\n",
    "x:\n  true: a\n  True: b\n",
])
def test_keys_that_yaml_resolves_equal_but_are_written_differently_are_not_repeats(front):
    # The reader takes each as written, so they are two text keys, and the model keeps both.
    assert _found(front) == []


def test_a_question_default_keeps_the_types_of_its_keys():
    # `1` and `'1'` are an int and a text there: two keys. `1`, `1.0` and `true` are one to a dict.
    assert _found(_questions("      1: a\n      '1': b\n")) == []
    front = _questions("      1: a\n      1.0: b\n      true: c\n")
    assert _found(front) == [
        (
            6,
            "warning",
            "The `questions.q1.default` key `1` is the same key as `true` once read as a YAML value "
            "(Python treats them as equal): this entry is ignored, and the entry at line 8 is the one read.",
        ),
        (
            7,
            "warning",
            "The `questions.q1.default` key `1.0` is the same key as `true` once read as a YAML value "
            "(Python treats them as equal): this entry is ignored, and the entry at line 8 is the one read.",
        ),
    ]
    assert _lines(_questions("      a: 1\n      a: 2\n")) == [(6, "error")]


def test_the_typed_keys_of_a_default_are_a_path_in_braces_not_taken_for_a_position():
    front = _questions("      1: {a: 1, a: 2}\n      2: x\n")
    (found,) = _found(front)
    assert found[2].startswith("The `questions.q1.default{1}` key `a` is written again at line 6")
    # a sequence position is in brackets, so the two differ
    (other,) = _found(_questions("      - x\n      - {a: 1, a: 2}\n"))
    assert other[2].startswith("The `questions.q1.default[1]` key `a` is written again at line 7")
    # and so does the text `'1'`
    (text,) = _found(_questions("      '1': {a: 1, a: 2}\n"))
    assert text[2].startswith('The `questions.q1.default["1"]` key `a`')


@pytest.mark.parametrize("default", [
    "      a: 1\n      a: 2\n",
    "      a: 1\n      \"a\": 2\n",
    "      1: a\n      1: b\n",
    "      yes: a\n      yes: b\n",
    "      ~: a\n      ~: b\n",
])
def test_the_same_key_of_the_same_type_written_again_in_a_default_is_an_error(default):
    # As `read_maps` judges the keys of `translations`: the type YAML gave them and the text are the same.
    assert [level for _line, level, _message in _found(_questions(default))] == ["error"]


@pytest.mark.parametrize("default", [
    "      yes: a\n      true: b\n",
    "      ~: a\n      null: b\n",
    "      1: a\n      01: b\n",
    "      1: a\n      0x1: b\n",
    "      1.0: a\n      1.00: b\n",
])
def test_keys_of_one_type_written_differently_that_a_dict_holds_as_one_are_a_warning_by_value(default):
    ((_line, level, message),) = _found(_questions(default))
    assert level == "warning" and "once read as a YAML value" in message


@pytest.mark.parametrize("default", ["      1: a\n      1.0: b\n", "      1: a\n      true: b\n", "      1.0: a\n      true: b\n"])
def test_keys_of_different_types_that_a_dict_holds_as_one_are_a_warning_by_value(default):
    ((_line, level, message),) = _found(_questions(default))
    assert level == "warning" and "once read as a YAML value" in message


def test_a_key_written_as_an_equals_sign_is_a_different_key_from_the_quoted_one():
    # YAML resolves a plain `=` to its own type, which the reader turns into text before it builds the mapping.
    assert [level for _l, level, _m in _found("x: {=: a, '=': b}\n")] == ["warning"]
    assert [level for _l, level, _m in _found("x:\n  =: a\n  =: b\n")] == ["error"]
    assert [level for _l, level, _m in _found("translations: {=: a, '=': b}\n")] == ["warning"]


# ── aliases ──

def test_a_key_aliased_into_two_mappings_is_reported_under_each_at_the_alias():
    # #133: an alias key is where the alias is written, though the reader gives it its anchor's node.
    front = "x: {&k a: 1, *k : 2}\ny:\n  *k : 1\n  *k : 2\n"
    assert _found(front) == [
        (2, "error", "The `x` key `&k a` is written again at line 2: this entry is ignored."),
        (4, "error", "The `y` key `*k` is written again at line 5: this entry is ignored."),
    ]


def test_a_key_used_three_or_more_times_in_a_mapping_is_reported_at_each_entry_dropped():
    front = "x:\n  &k a: 1\n  *k : 2\n  *k : 3\n  *k : 4\n"
    assert _found(front) == [
        (3, "error", "The `x` key `&k a` is written again at line 4: this entry is ignored."),
        (4, "error", "The `x` key `*k` is written again at line 5: this entry is ignored."),
        (5, "error", "The `x` key `*k` is written again at line 6: this entry is ignored."),
    ]


def test_an_aliased_key_that_is_also_written_again_cites_the_nearest_repeat():
    front = "x:\n  &k a: 1\n  *k : 2\n  a: 3\n"
    assert _lines(front) == [(3, "error"), (4, "error")]
    assert _found(front)[1][2] == "The `x` key `*k` is written again at line 5: this entry is ignored."


def test_an_aliased_key_is_reported_at_its_own_line_not_its_anchor_in_another_mapping():
    # #133: the anchor is in `a`, the alias that is dropped in `b`.
    front = "a:\n  &k t: 1\nb:\n  *k : 1\n  t: 2\n"
    assert _found(front) == [(5, "error", "The `b` key `*k` is written again at line 6: this entry is ignored.")]
    # and an alias that stays names nothing but the entry it replaces
    assert _found("a:\n  &k t: 1\nb:\n  t: 1\n  *k : 2\n") == [
        (5, "error", "The `b` key `t` is written again at line 6: this entry is ignored.")
    ]


def test_a_mapping_shared_through_an_alias_is_reported_once_under_the_first_path():
    front = "x: &m\n  a: 1\n  a: 2\ny: *m\nz:\n  - *m\n"
    assert _found(front) == [(3, "error", "The `x` key `a` is written again at line 4: this entry is ignored.")]


# ── merges ──

def test_a_key_written_over_a_merged_one_is_no_repeat():
    assert _found("base: &b\n  a: 1\nx:\n  <<: *b\n  a: 2\n") == []
    assert _found("base: &b\n  a: 1\nx:\n  a: 2\n  <<: *b\n") == []


def test_the_same_key_from_two_sources_is_no_repeat():
    assert _found("x:\n  <<: [{a: 1}, {a: 3}]\n") == []
    assert _found("x:\n  <<: [{a: 1}, {a: 3}]\n  a: 4\n") == []


def test_a_key_repeated_in_a_source_is_reported_at_the_source():
    assert _found("x:\n  <<: &b {a: 1, a: 2}\n  c: 1\n") == [
        (3, "error", "The `x.<<` key `a` is written again at line 3: this entry is ignored.")
    ]
    assert _found("x:\n  <<: [{a: 1, a: 2}, {a: 3}]\n") == [
        (3, "error", "The `x.<<[0]` key `a` is written again at line 3: this entry is ignored.")
    ]


def test_a_source_reachable_by_its_anchor_too_is_reported_once():
    front = "base: &b\n  a: 1\n  a: 2\nx:\n  <<: *b\n"
    assert _found(front) == [(3, "error", "The `base` key `a` is written again at line 4: this entry is ignored.")]


def test_a_key_repeated_in_the_mapping_with_a_merge_is_reported():
    front = "base: &b\n  c: 1\nx:\n  <<: *b\n  a: 1\n  a: 2\n"
    assert _found(front) == [(6, "error", "The `x` key `a` is written again at line 7: this entry is ignored.")]


def test_a_merge_into_the_root_counts_the_entries_written_there():
    front = "<<: {title: a}\nx: 1\nx: 2\n"
    assert _lines(front) == [(3, "error")]


def test_a_mapping_that_merges_itself_ends():
    assert _lines("a: &a\n  <<: *a\n  b: 1\n  b: 2\n") == [(4, "error")]


def test_an_entry_that_the_mapping_overrides_is_not_read_and_not_judged():
    # The merged pair is one key to the model, but the mapping's own `'1'` takes its place: nothing is read of it.
    assert _found("x:\n  <<: {1: a, '1': b}\n  '1': c\n") == []
    # Its value is not read either.
    assert _found("x:\n  <<: {party: {name: A, name: B}}\n  party: {name: C}\n") == []
    assert _found("x:\n  party: {name: C}\n  <<: {party: {name: A, name: B}}\n") == []


def test_an_entry_that_contributes_is_judged_with_its_value():
    ((line, level, message),) = _found("x:\n  <<: {1: a, '1': b}\n")
    assert (line, level) == (3, "warning") and message.endswith("and the entry at line 3 is the one read.")
    assert _found("x:\n  <<: {party: {name: A, name: B}}\n  other: 1\n") == [
        (3, "error", "The `x.<<.party` key `name` is written again at line 3: this entry is ignored.")
    ]


def test_an_entry_of_a_later_source_that_an_earlier_one_overrides_is_not_read():
    front = "x:\n  <<: [{a: {b: 1, b: 2}}, {a: {c: 1, c: 2}, d: {e: 1, e: 2}}]\n"
    assert [message for _l, _lvl, message in _found(front)] == [
        "The `x.<<[0].a` key `b` is written again at line 3: this entry is ignored.",
        "The `x.<<[1].d` key `e` is written again at line 3: this entry is ignored.",
    ]


#: Whether PyYAML merges the last `<<` of a mapping alone, the last entry of a key and the first source of a list winning
#: (6.0.5), but for a key that an alias brings in twice. 6.0.4 merges every `<<`, and keeps the first entry it meets of a one-character key and the last of another.
ONE_MERGE = yaml.safe_load("{<<: {a: 1}, <<: {b: 1}}") == {"b": 1}


def test_a_source_of_a_source_is_judged_as_the_reader_holds_it():
    # The source's own `a` is over that of its source, whose repeated `b` is then not read; to PyYAML 6.0.4 the
    # one-character key met first is held, and its `b` is read and reported (CONFORMANCE.md).
    front = "x:\n  <<: {<<: {a: {b: 1, b: 2}}, a: 1}\n"
    assert yaml.safe_load(front) == {"x": {"a": 1 if ONE_MERGE else {"b": 2}}}
    assert [m for _l, _lvl, m in _found(front)] == ([] if ONE_MERGE else [
        "The `x.<<.<<.a` key `b` is written again at line 3: this entry is ignored."
    ])
    # A longer key: the source's own `fee` comes last and is held by both, the inner one not read.
    front = "x:\n  <<: {<<: {fee: {b: 1, b: 2}}, fee: 1}\n"
    assert yaml.safe_load(front) == {"x": {"fee": 1}}
    assert _found(front) == []


def test_a_key_an_alias_brings_into_a_source_twice_is_judged_as_the_reader_holds_it():
    # Both releases keep the entry they meet first of one key node.
    front = "x: {<<: {&k fee: 1, *k : 2}}\n"
    assert yaml.safe_load(front) == {"x": {"fee": 1}}
    assert [m.split(" is written")[0] for _l, _lvl, m in _found(front)] == ["The `x.<<` key `*k`"]
    # In a list, 6.0.5 meets the last source first; two sources' entries are precedence, no repeat.
    front = "x: {<<: [{&k fee: 1}, {*k : 2}]}\n"
    assert yaml.safe_load(front) == {"x": {"fee": 2 if ONE_MERGE else 1}}
    assert _found(front) == []


def test_an_overridden_translations_in_a_source_gives_nothing():
    assert _found("<<: {translations: {fr: a, fr: b}}\ntranslations: {de: x}\n") == []
    assert _found("<<: {translations: {fr: a, fr: b}}\ntranslations: {de: x}\ntitle: T\n") == []
    # one that contributes is #126's
    assert [m for _l, _lvl, m in _found("<<: {translations: {fr: a, fr: b}}\n")] == [
        "The translations key `fr` is written again at line 2: this entry is ignored."
    ]


def test_a_source_judged_for_all_its_keys_and_for_some_is_reported_once():
    front = "x:\n  <<: &b {a: 1, a: 2}\n  c: 1\ny:\n  <<: *b\n  a: 3\n"
    assert _lines(front) == [(3, "error")]
    front = "y:\n  <<: &b {a: 1, a: 2}\n  a: 3\nx:\n  <<: *b\n  c: 1\n"
    # `y` overrides `a`, so the source is read for `x` alone: the finding is under `x.<<`
    ((line, _level, message),) = _found(front)
    assert line == 3 and message.startswith("The `x.<<` key `a`")


def test_a_key_written_twice_among_two_merges_is_judged_as_the_reader_orders_them():
    # (The second `<<` itself is reported apart, #133: `_beyond_merges` leaves it out here.)
    def subjects(front):
        return [message.split(" is written")[0] for _line, _level, message in _beyond_merges(front)]

    # The later source is over the earlier one, so its own repeat is read; to PyYAML 6.0.4 the one-character key met
    # first is held, and the later source's entries of it are never read.
    front = "x:\n  <<: {k: 1}\n  <<: {k: 2, k: 3}\n"
    assert yaml.safe_load(front) == {"x": {"k": 3 if ONE_MERGE else 1}}
    assert subjects(front) == (["The `x.<<#2` key `k`"] if ONE_MERGE else [])
    # What the value of the earlier entry repeats is read when that entry is held.
    assert subjects("x:\n  <<: {k: {a: 1, a: 2}}\n  <<: {k: 1}\n") == ([] if ONE_MERGE else ["The `x.<<#1.k` key `a`"])
    # A longer key: the later source's entries are over the earlier's to both.
    ((line, level, message),) = _beyond_merges("x:\n  <<: {key: 1}\n  <<: {key: 2, key: 3}\n")
    assert (line, level) == (4, "error") and message.startswith("The `x.<<#2` key `key` is written again at line 4")
    assert _beyond_merges("x:\n  <<: {key: {a: 1, a: 2}}\n  <<: {key: 1}\n") == []
    # A key only the earlier source has is held when that source is merged at all.
    front = "x:\n  <<: {k: {a: 1, a: 2}}\n  <<: {j: 1}\n"
    assert yaml.safe_load(front) == {"x": {"j": 1} if ONE_MERGE else {"k": {"a": 2}, "j": 1}}
    assert subjects(front) == ([] if ONE_MERGE else ["The `x.<<#1.k` key `a`"])


def test_a_list_of_sources_and_a_second_merge_are_judged_as_the_reader_holds_them():
    def subjects(front):
        return [message.split(" key ")[0] for _line, _level, message in _beyond_merges(front)]

    # The first source's `a` is held; and a second `<<` is over both, but to PyYAML 6.0.4.
    assert subjects("x:\n  <<: [{a: {b: 1, b: 2}}, {a: {c: 1, c: 2}}]\n") == ["The `x.<<[0].a`"]
    front = "x:\n  <<: [{a: {b: 1, b: 2}}, {a: {c: 1, c: 2}}]\n  <<: {a: 1}\n"
    assert subjects(front) == ([] if ONE_MERGE else ["The `x.<<#1[0].a`"])
    # A longer key: the first source's is held as well, but 6.0.4 holds the last source's; a second `<<` is over both.
    front = "x:\n  <<: [{ab: {b: 1, b: 2}}, {ab: {c: 1, c: 2}}]\n"
    assert subjects(front) == ["The `x.<<[0].ab`" if ONE_MERGE else "The `x.<<[1].ab`"]
    assert subjects(front + "  <<: {ab: 1}\n") == []


def _beyond_merges(front):
    # The findings but those of a `<<` written twice.
    return [found for found in _found(front) if " key `<<` " not in found[2]]


def test_a_merge_key_written_twice_in_a_mapping_is_an_error_at_each_but_the_last():
    # #133: `<<` is a key like any other to YAML, which a strict reader rejects written twice; PyYAML merges both.
    assert _found("x:\n  <<: {a: 1}\n  <<: {b: 2}\n") == [
        (3, "error", "The `x` key `<<` is written again at line 4: YAML allows a mapping one merge key, and a strict "
         "reader rejects the second; write one `<<` with a list of sources.")
    ]
    assert _lines("x:\n  <<: {a: 1}\n  c: 1\n  <<: {b: 2}\n  <<: {d: 2}\n") == [(3, "error"), (5, "error")]
    # at the root, in `translations` too, and once for a mapping that is also a source of another
    assert _lines("<<: {a: 1}\n<<: {b: 2}\n") == [(2, "error")]
    assert _lines("translations:\n  <<: {fr: a}\n  <<: {de: b}\n") == [(3, "error")]
    assert _lines("x: &x\n  <<: {a: 1}\n  <<: {b: 2}\ny:\n  <<: *x\n") == [(3, "error")]
    # one `<<` with a list of sources is the form YAML allows
    assert _found("x:\n  <<: [{a: 1}, {b: 2}]\n") == []


def test_a_mapping_of_thousands_of_sources_takes_linear_time():
    # Each source is judged for the entries the mapping holds, found in one pass over its entries.
    count = 10_000
    flat, _ = _parse_time("x: {" + ", ".join(f"a{i}: 1" for i in range(count)) + "}\n")
    merged, document = _parse_time("x:\n  <<: [" + ", ".join(f"{{a{i}: 1}}" for i in range(count)) + "]\n")
    again, _ = _parse_time("x:\n  <<: [" + ", ".join(f"{{a: {i}}}" for i in range(count)) + "]\n")
    assert merged < 5 * flat + 0.5 and again < 5 * flat + 0.5, (flat, merged, again)
    assert document.source_map.repeats == ()


def test_the_key_of_a_pair_in_an_omap_may_be_a_sequence_or_a_mapping():
    # No dict holds such a key, so it is never a repeat; the document is read as before.
    for tag in ("!!omap", "!!pairs"):
        front = f"x: {tag} [{{? [a] : 1}}, {{? [a] : 2}}, {{? {{b: 1}} : 3}}]\ny: {{c: 1, c: 2}}\n"
        document = parse(_source(front))
        assert document.frontmatter_error is None
        assert [(line, level) for line, level, _m in _found(front)] == [(3, "error")]


# ── messages and paths ──

def test_a_name_with_a_hyphen_is_not_bracketed_and_an_odd_key_is_escaped():
    front = "my-map:\n  a: 1\n  a: 2\nweird key:\n  b: 1\n  b: 2\n"
    assert [message for _l, _lvl, message in _found(front)] == [
        "The `my-map` key `a` is written again at line 4: this entry is ignored.",
        'The `["weird key"]` key `b` is written again at line 7: this entry is ignored.',
    ]
    assert _found('"a\\"b": {c: 1, c: 2}\n')[0][2].startswith('The `["a\\"b"]` key `c`')
    assert _found("\"é\": {c: 1, c: 2}\n")[0][2].startswith('The `["é"]` key `c`')


def test_a_path_goes_through_the_questions():
    front = "questions:\n  my-q:\n    type: text\n    default:\n      a: 1\n      a: 2\n"
    (found,) = _found(front)
    assert found[2].startswith("The `questions.my-q.default` key `a` is written again at line 7")


def test_a_key_is_shown_as_written_and_a_backtick_gets_a_longer_fence():
    assert _found('x: {"a": 1, a: 2}\n')[0][2].startswith('The `x` key `"a"` is written again')
    assert _found("x: {'a`b': 1, 'a`b': 2}\n")[0][2].startswith("The `x` key ``'a`b'`` is written again")
    assert _found('"x`y": {a: 1, a: 2}\n')[0][2].startswith('The ``["x`y"]`` key `a`')


def test_the_findings_are_in_source_order_on_one_line():
    front = "x: {a: 1, b: 1, a: 2, b: 2}\n"
    assert [message.split(" key ")[1].split(" ")[0] for _l, _lvl, message in _found(front)] == ["`a`", "`b`"]


def test_a_long_key_is_cut_short_in_the_path_of_the_findings_under_it():
    # 8 000 findings under a key of 50 000 characters: the key is not copied into each of them.
    front = "? k" + "x" * 50_000 + "\n:\n" + "  a: 1\n" * 8_000
    start = time.perf_counter()
    found = _found(front)
    assert time.perf_counter() - start < 10
    assert len(found) == 7_999
    assert all(len(message) < 200 for _line, _level, message in found)
    # a key cut in a step may make two paths alike, so the mapping's place is said (#133)
    assert found[0][2].startswith("The `k" + "x" * 39 + "…` (the mapping at line 4, column 3) key `a` is written again at line 5")


def test_a_lone_surrogate_in_a_key_is_escaped_in_the_path_and_czech_letters_are_not():
    ((_line, _level, message),) = _found('"\\ud800": {a: 1, a: 2}\n')
    assert message.startswith('The `["\\ud800"]` key `a`')
    message.encode("utf-8")  # a message that can be printed
    ((_line, _level, message),) = _found('"příliš žluťoučký": {a: 1, a: 2}\n')
    assert message.startswith('The `["příliš žluťoučký"]` key `a`')


def test_a_step_is_cut_before_it_is_escaped_and_closed_after():
    # a 60-character quoted key: the cut is in the text, and the step keeps its closing bracket
    ((_line, _level, message),) = _found('"' + "ab c" * 15 + '": {a: 1, a: 2}\n')
    assert message.startswith('The `["' + "ab c" * 10 + '…"]` (the mapping at line 2, column 65) key `a`')
    # a surrogate at the cut: the escape is whole or it is not there
    for before in (36, 38, 39, 40):
        ((_line, _level, message),) = _found('"' + "x" * before + "\\ud800" + "y" * 30 + '": {a: 1, a: 2}\n')
        step = message.split("`")[1]
        assert step.startswith('["') and step.endswith('…"]')
        assert ("\\ud800" in step) == (before < 40), (before, step)
        message.encode("utf-8")
    # a typed key: the brace is closed too
    ((_line, _level, message),) = _found(_questions("      ? " + "0" * 60 + "1\n      : {a: 1, a: 2}\n"))
    assert message.startswith("The `questions.q1.default{" + "0" * 40 + "…}` (the mapping at line 7, column 9) key `a`")


def test_a_key_is_cut_short_where_a_message_names_it():
    # Thousands of spellings of one integer, the last 50 000 characters long: each finding names it.
    def front(count):
        spellings = "".join(f"      ? {'0' * i}1\n      : v\n" for i in range(count))
        return _questions(spellings + "      ? " + "0" * 50_000 + "1\n      : v\n")

    small, large = _found(front(500)), _found(front(2_000))
    assert len(small) == 500 and len(large) == 2_000
    assert all(len(message) < 400 for _line, _level, message in large)
    assert "…" in large[0][2]
    total = lambda found: sum(len(message) for _line, _level, message in found)  # noqa: E731
    assert total(large) < 5 * total(small)
    # and a key that is short is shown whole
    assert _found(_questions("      1: a\n      01: b\n"))[0][2].count("…") == 0


# ── translations and field_types are #126's alone ──

def test_translations_and_field_types_keep_their_own_findings():
    front = "translations:\n  fr: a\n  fr: b\nfield_types:\n  a: x\n  a: y\n"
    assert [message for _l, _lvl, message in _found(front)] == [
        "The translations key `fr` is written again at line 4: this entry is ignored.",
        "The field_types key `a` is written again at line 7: this entry is ignored.",
    ]


def test_translations_written_twice_is_one_finding_of_the_generic_check_and_none_of_the_other():
    front = "translations:\n  fr: a\n  fr: b\ntranslations:\n  de: a\n  de: b\n"
    assert _found(front) == [
        (2, "error", "The frontmatter key `translations` is written again at line 5: this entry is ignored."),
        (6, "error", "The translations key `de` is written again at line 7: this entry is ignored."),
    ]


def test_translations_shared_through_an_alias_is_reported_once():
    for front in ("x: &t {fr: a, fr: b}\ntranslations: *t\n", "translations: &t {fr: a, fr: b}\nx: *t\n"):
        assert _found(front) == [(2, "error", "The translations key `fr` is written again at line 2: this entry is ignored.")]


def test_translations_as_the_source_of_a_merge_is_reported_once():
    front = "translations: &t {fr: a, fr: b}\nx:\n  <<: *t\n"
    assert [message for _l, _lvl, message in _found(front)] == [
        "The translations key `fr` is written again at line 2: this entry is ignored."
    ]


def test_a_source_of_translations_is_judged_as_a_mapping_of_its_own():
    front = "translations:\n  <<: {fr: a, fr: b}\n  de: c\n"
    assert _found(front) == [
        (3, "error", "The `translations.<<` key `fr` is written again at line 3: this entry is ignored.")
    ]
    assert _found("base: &b {fr: a}\ntranslations:\n  <<: *b\n  fr: c\n") == []


def test_the_values_of_translations_are_walked():
    assert _lines("translations:\n  fr: {a: 1, a: 2}\n") == [(3, "error")]


# ── when nothing is reported ──

def test_frontmatter_that_cannot_be_read_draws_only_that_error():
    source = _source("title: a\ntitle: b\nx: [unclosed\n")
    result = validate(parse(source, on_frontmatter_error="keep"))
    assert RULE not in result.rules()
    assert "frontmatter-invalid-yaml" in result.rules()


def test_a_fragment_has_no_metadata_to_check():
    assert _found("title: a\ntitle: b\n", fragment=True) == []


def test_a_document_built_from_a_dict_has_no_source_map_and_no_finding():
    document = document_from_dict({"metadata": {"title": "T"}})
    assert [d for d in validate(document).diagnostics if d.rule == RULE] == []


def test_a_document_whose_body_no_longer_fits_the_source_draws_no_finding():
    document = parse(_source("title: a\ntitle: b\n"))
    document.sections[0].blocks.clear()
    assert [d for d in validate(document).diagnostics if d.rule == RULE] == []


def test_a_metadata_changed_after_parsing_draws_no_stale_finding():
    document = parse(_source("title: a\ntitle: b\nsides:\n  - name: X\n    name: Y\n"))
    assert len([d for d in validate(document).diagnostics if d.rule == RULE]) == 2
    document.metadata.sides = []
    document.metadata.title = "new"
    assert [d for d in validate(document).diagnostics if d.rule == RULE] == []


def test_an_edit_in_place_draws_no_stale_finding_either():
    document = parse(_source("sides:\n  - name: X\n    name: Z\n    parties: [{name: P}, {name: Q}]\n"))
    assert len([d for d in validate(document).diagnostics if d.rule == RULE]) == 1
    document.metadata.sides[0].parties.clear()
    assert [d for d in validate(document).diagnostics if d.rule == RULE] == []
    document = parse(_source("sides:\n  - name: X\n    name: Z\n"))
    document.metadata.sides[0].name = "Y"
    assert [d for d in validate(document).diagnostics if d.rule == RULE] == []


def test_an_edit_of_another_field_leaves_the_findings_under_a_field_be():
    # #133: each finding is judged against the field of the metadata it is under, not the whole metadata.
    front = "title: a\ntitle: b\nsides:\n  - name: X\n    name: Y\n    parties: [{name: P}]\nx: {a: 1, a: 2}\n"
    document = parse(_source(front))
    lines = lambda: [d.line for d in validate(document).diagnostics if d.rule == RULE]  # noqa: E731
    assert lines() == [2, 5, 8]
    document.metadata.sides[0].parties.clear()  # `sides` is edited: its finding goes, the others stay
    assert lines() == [2, 8]
    document.metadata.title = "new"
    assert lines() == [8]  # `x` is no field of the model: only replacing the metadata drops it
    document.metadata = type(document.metadata)()
    assert lines() == []
    # A frontmatter that shares a collection (an alias, a `<<` source) may hold a mapping under more than one field:
    # its findings are judged against the whole metadata, as before #133.
    for front in ("<<: {title: a, title: b}\nversion: '1'\n", "base: &b {subtitle: A, subtitle: B}\n<<: *b\n",
                  "x: &x {a: 1, a: 2}\nsides: [*x]\nversion: '1'\n"):
        document = parse(_source(front))
        assert len(lines()) == 1
        document.metadata.version = "2"
        assert lines() == [], front


def test_two_sources_of_two_merge_keys_are_told_apart():
    # #133: each `<<` of a mapping that writes more than one is numbered in the path, whichever of them are merged.
    first = [] if ONE_MERGE else ["The `x.<<#1`"]
    found = _beyond_merges("x: {<<: {a: 1, a: 2}, <<: {b: 1, b: 2}}\n")
    assert [message.split(" key ")[0] for _l, _lvl, message in found] == [*first, "The `x.<<#2`"]
    first = [] if ONE_MERGE else ["The `x.<<#1[0]`"]
    found = _beyond_merges("x:\n  <<: [{a: 1, a: 2}]\n  <<: [{cc: 1}, {bb: 1, bb: 2}]\n")
    assert [message.split(" key ")[0] for _l, _lvl, message in found] == [*first, "The `x.<<#2[1]`"]


def test_short_paths_whose_keys_are_cut_alike_are_told_apart():
    front = f"x:\n  {'b' * 50}X:\n    k: 1\n    k: 2\n  {'b' * 50}Y:\n    k: 1\n    k: 2\n"
    first, second = _found(front)
    assert "(the mapping at line 4, column 5)" in first[2] and "(the mapping at line 7, column 5)" in second[2]


def test_paths_that_are_cut_alike_in_one_run_each_name_their_own_mapping():
    # #133: the subject of a cut path is worked out for each mapping, not once for its text.
    long = "a" * 50
    front = f"{long}:\n  {'b' * 50}X:\n    k: 1\n    k: 2\n  {'b' * 50}Y:\n    k: 1\n    k: 2\n"
    first, second = _found(front)
    assert "(the mapping at line 4, column 5)" in first[2] and "(the mapping at line 7, column 5)" in second[2]


def test_a_cut_path_without_a_known_mapping_place_says_none():
    import dataclasses

    document = parse(_source("x: {a: 1, a: 2}\n"))
    (repeat,) = document.source_map.repeats
    document.source_map.repeats = (dataclasses.replace(repeat, path="k" * 90, mapping_line=None, mapping_column=None),)
    (message,) = [d.message for d in validate(document).diagnostics if d.rule == RULE]
    assert "(the mapping" not in message and message.startswith("The `…kkk")


def test_a_merge_key_written_twice_in_translations_names_the_map_as_its_check_does():
    ((_line, _level, message),) = _found("translations:\n  <<: {fr: a}\n  <<: {de: b}\n")
    assert message.startswith("The translations key `<<` is written again at line 4")


def test_a_metadata_that_refers_to_itself_or_shares_much_is_judged_in_linear_time():
    document = parse(_source("x: &a [*a]\ny: {a: 1, a: 2}\n"))
    assert len([d for d in validate(document).diagnostics if d.rule == RULE]) == 1
    # each default holds the one before twice: written out, 2 ** 24 values
    questions = "questions:\n  q0: {type: text, default: &a0 [1, 1]}\n" + "".join(
        f"  q{i}: {{type: text, default: &a{i} [*a{i - 1}, *a{i - 1}]}}\n" for i in range(1, 24)
    )
    start = time.perf_counter()
    document = parse(_source(questions + "title: a\ntitle: b\n"))
    assert len(_found(questions + "title: a\ntitle: b\n")) == 1
    assert time.perf_counter() - start < 5


def test_a_number_too_large_to_write_is_not_written():
    huge = "0x" + "f" * 4000  # about 4800 decimal digits, which `str` and `repr` refuse
    front = f"title: a\ntitle: b\nquestions:\n  q1:\n    type: text\n    default: {huge}\n"
    assert len(_found(front)) == 1
    key = f"questions:\n  q1:\n    type: text\n    default:\n      ? {huge}\n      : {{a: 1, a: 2}}\n"
    document = parse(_source(key))
    assert document.frontmatter_error is None
    ((_line, _level, message),) = _found(key)
    assert message.startswith("The `questions.q1.default{0xffff") and "…}` (the mapping at line 7, column 9) key `a` is written again" in message
    assert len(message) < 200  # the key is cut short, not copied into the finding
    # no repeat of it: nothing to say, and the document is read
    assert _found(f"questions:\n  q1:\n    type: text\n    default:\n      ? {huge}\n      : 1\n") == []


def test_a_key_written_as_nothing_is_shown_readably():
    # #133: `(empty)`, not `''`, which is the key written as an empty string, shown as written
    ((_line, _level, message),) = _found("x:\n  ? \n  : 1\n  ? \n  : 2\n")
    assert message == "The `x` key (empty) is written again at line 5: this entry is ignored."
    ((_line, _level, message),) = _found("x:\n  '': 1\n  '': 2\n")
    assert message == "The `x` key `''` is written again at line 4: this entry is ignored."
    ((_line, _level, message),) = _found("x:\n  ? \n  : 1\n  '': 2\n")
    assert message.startswith("The `x` key (empty) is the same key as `''` once read as text")


def test_the_findings_are_data_of_the_document_not_of_the_run():
    source = _source("title: a\ntitle: b\n")
    first, second = parse(source), parse(source)
    validate(first)
    assert first.source_map == second.source_map


# ── the work is linear ──

def _parse_time(front):
    # The time of the walk alone: the YAML reader's own cost of a shape (deep flow nesting, say) varies too much
    # between machines to judge the walk by the whole parse.
    spent = []

    def timed(*args, **kwargs):
        start = time.perf_counter()
        found = repeated_keys(*args, **kwargs)
        spent.append(time.perf_counter() - start)
        return found

    with mock.patch.object(parser, "repeated_keys", timed):
        document = parse(_source(front))
    return sum(spent), document


def test_a_mapping_of_one_key_written_thousands_of_times_takes_linear_time():
    # The key that repeats each one is found in one pass over the group: a lookup that scans the rest of it for
    # each entry is quadratic. Judged against a mapping of as many keys with no repeat.
    count = 50_000
    wide, _ = _parse_time("".join(f"k{i}: {i}\n" for i in range(count)))
    same, document = _parse_time("x:\n" + "".join(f"  k: {i}\n" for i in range(count)))
    assert same < 5 * wide + 0.5, (wide, same)
    assert len(document.source_map.repeats) == count - 1


def test_a_deep_list_of_thousands_of_scalars_takes_linear_time():
    # A path is made for a mapping or a list entered, not for each of its entries.
    count, depth = 60_000, 300
    deep = "x: " + "[" * depth + ", ".join(["1"] * count) + "]" * depth + "\n"
    flat = "x: [" + ", ".join(["1"] * count) + "]\n"
    deep_time, document = _parse_time(deep)
    flat_time, _ = _parse_time(flat)
    assert deep_time < 5 * flat_time + 0.5, (flat_time, deep_time)
    assert document.source_map.repeats == ()


def test_a_deep_mapping_is_walked_without_recursion():
    # YAML itself reads nesting to about 500 levels (deeper is `frontmatter-invalid-yaml`).
    depth = 300
    deep = "".join("  " * i + f"k{i}:\n" for i in range(depth)) + "  " * depth + "a: 1\n" + "  " * depth + "a: 2\n"
    (found,) = _found(deep)
    # a long path keeps its end
    assert found[2].startswith("The `…") and ".k298.k299` (the mapping at line 302, column 601) key `a`" in found[2]
    assert _found(deep.replace("a: 2", "b: 2")) == []


def test_two_long_paths_that_end_alike_are_told_apart():
    # #133: a path longer than 80 characters keeps its end, and says where its mapping starts.
    def nest(top):
        keys = [top, *(f"k{i}" for i in range(30))]
        return "".join("  " * i + f"{key}:\n" for i, key in enumerate(keys)) + "  " * 31 + "a: 1\n" + "  " * 31 + "a: 2\n"

    first, second = _found(nest("x") + nest("y"))
    cut = lambda message: message.split("` ")[0]  # noqa: E731
    assert cut(first[2]) == cut(second[2])  # the same cut path
    assert first[2] != second[2]
    assert "(the mapping at line 33, column 63) key `a`" in first[2]
    assert "(the mapping at line 66, column 63) key `a`" in second[2]
    # a short path says nothing more
    assert "(the mapping" not in _found("x: {a: 1, a: 2}\n")[0][2]


# ── the parser's composer is PyYAML's ──

@pytest.mark.parametrize("text", [
    "a: 1\nb: {c: [1, {d: 2}], &k e: f}\n*k : g\n",
    "x: &m\n  <<: [{a: 1}, {b: 2}]\n  !!str c: !custom d\ny: *m\n? [1, 2]\n: {}\n",
    "!!omap\n- a: 1\n- b: 2\n",
    "? \n: 1\n'': 2\n",
])
def test_the_parsers_mapping_composer_builds_what_pyyamls_builds(text):
    # #133: the loader writes PyYAML's `compose_mapping_node` out to note where an alias key is; a release of PyYAML
    # that composes a mapping otherwise shows here.
    def shape(node, seen):
        if id(node) in seen:
            return ("alias", seen[id(node)])
        seen[id(node)] = len(seen)
        marks = (node.start_mark.index, node.end_mark.index, node.tag, type(node).__name__)
        if isinstance(node, yaml.MappingNode):
            return (*marks, node.flow_style, tuple((shape(k, seen), shape(v, seen)) for k, v in node.value))
        if isinstance(node, yaml.SequenceNode):
            return (*marks, node.flow_style, tuple(shape(each, seen) for each in node.value))
        return (*marks, node.value, node.style)

    ours = parser._StrDateSafeLoader(text)
    theirs = yaml.SafeLoader(text)
    try:
        assert shape(ours.get_single_node(), {}) == shape(theirs.get_single_node(), {})
    finally:
        ours.dispose()
        theirs.dispose()
