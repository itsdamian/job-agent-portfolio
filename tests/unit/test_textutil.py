"""Shared helpers of the alert parsers: spaces and text the reader cannot see."""

import pytest

from jobagent.ingest.parsers.textutil import clean, strip_hidden, visible_lines


def test_clean_makes_every_space_one_space():
    assert clean("  a\xa0\xa0b\t c\r\n d ") == "a b c d"
    assert clean("") == ""


@pytest.mark.parametrize(
    "attributes",
    [
        'style="display:none"',
        'style="display: none !important"',
        'style="DISPLAY:NONE"',
        'style="visibility:hidden"',
        'style="font-size:0"',
        'style="font-size: 0px;line-height:0"',
        'style="font-size:0pt"',
        'style="max-height:0;overflow:hidden"',
        'style="height:0"',
        'style="width:0px;"',
        'style="opacity:0"',
        'style="mso-hide:all"',
        'style="text-indent:-9999px"',
        "hidden",
        'aria-hidden="true"',
        'ARIA-HIDDEN="True"',
    ],
)
def test_elements_a_reader_cannot_see_are_removed_with_everything_inside(attributes):
    secret = "<p>secret</p><span>more <b>secret</b></span>"
    html = f"<p>before</p><div {attributes}>{secret}</div><p>after</p>"

    assert visible_lines(html) == ["before", "after"]


@pytest.mark.parametrize(
    "attributes",
    [
        'style="display:block"',
        'style="font-size:12px"',
        'style="font-size:0.9em"',
        'style="max-width:600px"',
        'style="opacity:0.5"',
        'style="height:40px"',
        'style="color:#fff"',
        'aria-hidden="false"',
        'class="hidden"',
    ],
)
def test_visible_elements_stay(attributes):
    assert visible_lines(f"<div {attributes}><p>shown</p></div>") == ["shown"]


def test_hiding_nests_and_ends_with_its_element():
    html = (
        '<div><div style="display:none"><div><p>a</p></div><p>b</p></div><p>c</p>'
        '<span aria-hidden="true">d</span><p>e</p></div>'
    )

    assert visible_lines(html) == ["c", "e"]


def test_unclosed_tags_do_not_leak_hidden_text_or_hide_the_rest():
    html = '<div style="display:none"><p>one<p>two<br>three</div><p>shown<p>also shown'

    assert visible_lines(html) == ["shown", "also shown"]


def test_void_elements_do_not_confuse_the_nesting():
    html = '<div style="display:none"><img src="x"><br><hr>hidden</div><img src="y">visible'

    assert visible_lines(html) == ["visible"]


def test_a_hidden_void_element_leaves_no_trace():
    assert visible_lines('before<img style="display:none" src="x">after') == ["beforeafter"]


def test_scripts_styles_heads_and_comments_are_not_text():
    html = (
        "<html><head><title>t</title><style>p{}</style></head><body><!-- note -->"
        "<script>var x = '<p>fake</p>';</script><style>.a{display:none}</style><p>real</p></body>"
    )

    assert visible_lines(html) == ["real"]


def test_an_end_tag_without_a_start_tag_is_ignored():
    assert visible_lines("<p>a</p></div></span><p>b</p>") == ["a", "b"]


def test_entities_are_decoded_and_blocks_become_lines():
    html = "<p>Acme &amp; Co &middot; Taipei</p><p>x&nbsp;y</p><br>z"

    assert visible_lines(html) == ["Acme & Co · Taipei", "x y", "z"]


def test_strip_hidden_keeps_visible_markup_for_link_parsing():
    html = '<a href="https://a.example/">shown</a><a style="display:none" href="https://b.example/">no</a>'

    stripped = strip_hidden(html)

    assert "https://a.example/" in stripped and "https://b.example/" not in stripped


def test_hostile_markup_does_not_raise():
    for html in (
        "<<<>>>",
        "<div",
        "<a href=",
        "&#xZZ;<p>x",
        "\x00<p>y</p>",
        "<p style='display:none'",
        "",
    ):
        visible_lines(html)
