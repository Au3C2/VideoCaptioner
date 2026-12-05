"""Tests for batch scheduling helpers (skip-completed and retry policy)."""

from videocaptioner.core.entities import BatchTaskType
from videocaptioner.ui.thread.batch_process_thread import (
    BatchProcessThread,
    BatchTask,
)


class TestIsCompleted:
    def test_transcribe_completed(self, tmp_path, qapp):
        video = tmp_path / "a.mp4"
        video.write_bytes(b"")
        (tmp_path / "a.srt").write_text("", encoding="utf-8")
        task = BatchTask(str(video), BatchTaskType.TRANSCRIBE)
        assert BatchProcessThread()._is_completed(task)

    def test_transcribe_pending(self, tmp_path, qapp):
        video = tmp_path / "a.mp4"
        video.write_bytes(b"")
        task = BatchTask(str(video), BatchTaskType.TRANSCRIBE)
        assert not BatchProcessThread()._is_completed(task)

    def test_subtitle_completed(self, tmp_path, qapp):
        subtitle = tmp_path / "a.srt"
        subtitle.write_text("", encoding="utf-8")
        (tmp_path / "【字幕】a.srt").write_text("", encoding="utf-8")
        task = BatchTask(str(subtitle), BatchTaskType.SUBTITLE)
        assert BatchProcessThread()._is_completed(task)

    def test_trans_sub_completed(self, tmp_path, qapp):
        video = tmp_path / "a.mp4"
        video.write_bytes(b"")
        (tmp_path / "【样式字幕】a-test.ass").write_text("", encoding="utf-8")
        task = BatchTask(str(video), BatchTaskType.TRANS_SUB)
        assert BatchProcessThread()._is_completed(task)

    def test_full_process_completed(self, tmp_path, qapp):
        video = tmp_path / "a.mp4"
        video.write_bytes(b"")
        (tmp_path / "【卡卡】a.mp4").write_bytes(b"")
        task = BatchTask(str(video), BatchTaskType.FULL_PROCESS)
        assert BatchProcessThread()._is_completed(task)


class TestShouldRetry:
    def test_transient_errors_retryable(self):
        assert BatchProcessThread._should_retry("429 Too Many Requests")
        assert BatchProcessThread._should_retry("Connection reset by peer")
        assert BatchProcessThread._should_retry("Read timed out")

    def test_permanent_errors_not_retryable(self):
        assert not BatchProcessThread._should_retry("Invalid API key")
        assert not BatchProcessThread._should_retry("The model does not exist")
