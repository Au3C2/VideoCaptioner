"""Tests for the fork's version checker parsing helpers."""

from videocaptioner.ui.thread.version_checker_thread import (
    _html_to_text,
    _parse_atom,
    _select_latest_tag,
    _version_number,
)


def test_select_latest_tag() -> None:
    assert _select_latest_tag(["v1.4.3", "v1.4.4"]) == "v1.4.4"
    assert _select_latest_tag([]) == ""


def test_select_latest_tag_ignores_invalid_entries() -> None:
    assert _select_latest_tag(["nightly", "v1.4.3", "1.4.6"]) == "v1.4.3"
    assert _select_latest_tag(["v1.5.0-beta", "v1.4.4"]) == "v1.4.4"


def test_select_latest_tag_accepts_local_version() -> None:
    assert _select_latest_tag(["v1.4.3", "v1.4.4+au3c2"]) == "v1.4.4+au3c2"


def test_version_number_ignores_local_suffix() -> None:
    assert _version_number("v1.4.4+au3c2") == _version_number("v1.4.4")


def test_parse_atom_entry() -> None:
    content = b"""<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>v1.4.4</title>
        <link href="https://github.com/Au3C2/VideoCaptioner/releases/tag/v1.4.4"/>
        <content>Release v1.4.4</content>
      </entry>
    </feed>"""
    assert _parse_atom(content) == [
        {
            "title": "v1.4.4",
            "link": "https://github.com/Au3C2/VideoCaptioner/releases/tag/v1.4.4",
            "content": "Release v1.4.4",
        }
    ]


def test_html_to_text() -> None:
    assert _html_to_text("<p>Release v1.4.4</p>") == "Release v1.4.4"
