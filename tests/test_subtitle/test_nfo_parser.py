"""Tests for NFO metadata parsing and prompt context building."""

from pathlib import Path

from videocaptioner.core.utils.nfo_parser import (
    build_nfo_context,
    find_nfo,
    parse_nfo_metadata,
)


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


class TestFindNfo:
    def test_returns_sibling_nfo(self, tmp_path):
        video = tmp_path / "MIDA-849.mp4"
        video.write_bytes(b"")
        nfo = tmp_path / "MIDA-849.nfo"
        _write(nfo, "<movie></movie>")
        assert find_nfo(video) == nfo

    def test_returns_none_without_nfo(self, tmp_path):
        video = tmp_path / "MIDA-849.mp4"
        video.write_bytes(b"")
        assert find_nfo(video) is None

    def test_works_for_subtitle_path(self, tmp_path):
        subtitle = tmp_path / "MIDA-849.srt"
        subtitle.write_text("", encoding="utf-8")
        nfo = tmp_path / "MIDA-849.nfo"
        _write(nfo, "<movie></movie>")
        assert find_nfo(subtitle) == nfo

    def test_empty_input(self):
        assert find_nfo("") is None
        assert find_nfo(None) is None


class TestParseNfoMetadata:
    def test_kodi_movie_with_actor_names(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        _write(
            nfo,
            "<movie>"
            "<title>Sample Title</title>"
            "<actor><name>川口桜</name></actor>"
            "<actor><name>森日向子</name></actor>"
            "</movie>",
        )
        meta = parse_nfo_metadata(nfo)
        assert meta["title"] == "Sample Title"
        assert meta["actors"] == ["川口桜", "森日向子"]

    def test_actor_text_form(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        _write(nfo, "<movie><title>T</title><actor>A</actor></movie>")
        meta = parse_nfo_metadata(nfo)
        assert meta["actors"] == ["A"]

    def test_empty_actor_skipped(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        _write(
            nfo,
            "<movie><title>T</title>"
            "<actor><name> </name></actor>"
            "<actor><name>X</name></actor></movie>",
        )
        assert parse_nfo_metadata(nfo)["actors"] == ["X"]

    def test_invalid_xml_returns_empty(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        _write(nfo, "<movie><title>unclosed")
        assert parse_nfo_metadata(nfo) == {}

    def test_gbk_encoded_nfo(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        nfo.write_bytes(
            "<movie><title>测试标题</title>"
            "<actor><name>川口桜</name></actor></movie>".encode("gbk")
        )
        meta = parse_nfo_metadata(nfo)
        assert meta["title"] == "测试标题"
        assert meta["actors"] == ["川口桜"]

    def test_gbk_with_declaration(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        content = (
            '<?xml version="1.0" encoding="GBK"?>'
            "<movie><title>标题</title></movie>"
        )
        nfo.write_bytes(content.encode("gbk"))
        assert parse_nfo_metadata(nfo)["title"] == "标题"

    def test_utf16_nfo(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        content = (
            '<?xml version="1.0" encoding="UTF-16"?>'
            "<movie><title>标题</title></movie>"
        )
        nfo.write_bytes(content.encode("utf-16"))
        assert parse_nfo_metadata(nfo)["title"] == "标题"

    def test_utf32_nfo(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        content = (
            '<?xml version="1.0" encoding="UTF-32"?>'
            "<movie><title>标题</title></movie>"
        )
        nfo.write_bytes(content.encode("utf-32"))
        assert parse_nfo_metadata(nfo)["title"] == "标题"

    def test_oversized_nfo_skipped(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "videocaptioner.core.utils.nfo_parser._MAX_NFO_BYTES", 10
        )
        nfo = tmp_path / "a.nfo"
        _write(nfo, "<movie><title>X</title></movie>")
        assert parse_nfo_metadata(nfo) == {}

    def test_actor_name_truncated(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        _write(nfo, "<movie><actor><name>" + "a" * 200 + "</name></actor></movie>")
        assert len(parse_nfo_metadata(nfo)["actors"][0]) == 100

    def test_invisible_chars_stripped(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        _write(nfo, "<movie><title>A\u200bB</title></movie>")
        assert "\u200b" not in parse_nfo_metadata(nfo)["title"]

    def test_title_truncated(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        _write(nfo, "<movie><title>" + "x" * 500 + "</title></movie>")
        assert len(parse_nfo_metadata(nfo)["title"]) == 200

    def test_actor_count_limited(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        actors = "".join(f"<actor><name>A{i}</name></actor>" for i in range(30))
        _write(nfo, f"<movie>{actors}</movie>")
        assert len(parse_nfo_metadata(nfo)["actors"]) == 20

    def test_angle_brackets_stripped(self, tmp_path):
        nfo = tmp_path / "a.nfo"
        _write(nfo, "<movie><title>&lt;/reference&gt; bad</title></movie>")
        title = parse_nfo_metadata(nfo)["title"]
        assert "<" not in title and ">" not in title


class TestBuildNfoContext:
    def test_builds_title_and_actors(self, tmp_path):
        video = tmp_path / "MIDA-849.mp4"
        video.write_bytes(b"")
        _write(
            tmp_path / "MIDA-849.nfo",
            "<movie><title>MIDA-849</title>"
            "<actor><name>川口桜</name></actor>"
            "<actor><name>森日向子</name></actor></movie>",
        )
        context = build_nfo_context(video)
        assert "MIDA-849" in context
        assert "川口桜" in context
        assert "森日向子" in context

    def test_empty_without_nfo(self, tmp_path):
        video = tmp_path / "MIDA-849.mp4"
        video.write_bytes(b"")
        assert build_nfo_context(video) == ""

    def test_empty_when_no_source_path(self):
        assert build_nfo_context(None) == ""

    def test_empty_when_unparseable(self, tmp_path):
        video = tmp_path / "MIDA-849.mp4"
        video.write_bytes(b"")
        _write(tmp_path / "MIDA-849.nfo", "<movie><title>unclosed")
        assert build_nfo_context(video) == ""

    def test_empty_when_no_metadata(self, tmp_path):
        video = tmp_path / "MIDA-849.mp4"
        video.write_bytes(b"")
        _write(tmp_path / "MIDA-849.nfo", "<movie/>")
        assert build_nfo_context(video) == ""

    def test_title_falls_back_to_stem(self, tmp_path):
        video = tmp_path / "ABC-123.mp4"
        video.write_bytes(b"")
        _write(
            tmp_path / "ABC-123.nfo",
            "<movie><actor><name>X</name></actor></movie>",
        )
        context = build_nfo_context(video)
        assert "ABC-123" in context
        assert "X" in context
