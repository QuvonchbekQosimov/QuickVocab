"""Tests for text normalization, punctuation stripping, HTML escaping, and truncation."""

from app.translator import (
    MAX_TEXT_LEN,
    escape_html,
    is_single_word,
    normalize_text,
    strip_surrounding_punct,
    truncate_text,
)


def test_normalize_text_collapses_whitespace():
    raw = "   Hello   world\r\n\r\n  foo\t\tbar  \n  "
    assert normalize_text(raw) == "Hello world\nfoo bar"
    assert normalize_text("   \t\n  ") == ""


def test_strip_surrounding_punct():
    assert strip_surrounding_punct('("Hello!"),') == "Hello"
    assert strip_surrounding_punct("“serendipity.”") == "serendipity"
    assert strip_surrounding_punct("don't!") == "don't"


def test_escape_html_prevents_qt_richtext_breakage():
    snippet = '<div class="a">a < b & c > d</div>'
    escaped = escape_html(snippet)
    assert "<div" not in escaped
    assert "&lt;div class=&quot;a&quot;&gt;" in escaped
    assert "&amp;" in escaped
    assert "&lt; b" in escaped


def test_truncate_text_over_limit():
    short, was_trunc = truncate_text("hello world", MAX_TEXT_LEN)
    assert short == "hello world"
    assert was_trunc is False

    long_text = "word " * 400  # 2000 chars
    cut, was_trunc = truncate_text(long_text, MAX_TEXT_LEN)
    assert was_trunc is True
    assert len(cut) <= MAX_TEXT_LEN
    assert not cut.endswith(" ")


def test_is_single_word():
    assert is_single_word("apple") is True
    assert is_single_word("  (hello!) ") is True
    assert is_single_word("well-known") is True
    assert is_single_word("two words") is False
    assert is_single_word("12345") is False
    assert is_single_word("") is False
