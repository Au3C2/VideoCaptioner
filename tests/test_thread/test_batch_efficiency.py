"""Tests for batch scheduling helpers (skip-completed and retry policy)."""

from pathlib import Path

from videocaptioner.core.entities import BatchTaskStatus, BatchTaskType
from videocaptioner.ui.common.config import cfg
from videocaptioner.ui.thread.batch_process_thread import (
    BatchProcessThread,
    BatchTask,
)


class TestIsCompleted:
    def test_transcribe_completed(self, tmp_path, qapp):
        video = tmp_path / "a.mp4"
        video.write_bytes(b"")
        thread = BatchProcessThread()
        task = BatchTask(str(video), BatchTaskType.TRANSCRIBE)
        expected = Path(thread.factory.create_transcribe_task(str(video)).output_path)
        expected.write_text("", encoding="utf-8")
        assert thread._is_completed(task)

    def test_transcribe_pending(self, tmp_path, qapp):
        video = tmp_path / "a.mp4"
        video.write_bytes(b"")
        task = BatchTask(str(video), BatchTaskType.TRANSCRIBE)
        assert not BatchProcessThread()._is_completed(task)

    def test_subtitle_completed(self, tmp_path, qapp):
        source = tmp_path / "a.srt"
        source.write_text("", encoding="utf-8")
        thread = BatchProcessThread()
        task = BatchTask(str(source), BatchTaskType.SUBTITLE)
        expected = Path(thread.factory.create_subtitle_task(str(source)).output_path)
        expected.write_text("", encoding="utf-8")
        assert thread._is_completed(task)

    def test_trans_sub_completed(self, tmp_path, qapp):
        video = tmp_path / "a.mp4"
        video.write_bytes(b"")
        thread = BatchProcessThread()
        task = BatchTask(str(video), BatchTaskType.TRANS_SUB)
        trans = thread.factory.create_transcribe_task(
            str(video), need_next_task=True
        )
        subtitle = thread.factory.create_subtitle_task(
            trans.output_path, str(video), need_next_task=True
        )
        expected = Path(subtitle.output_path)
        expected.parent.mkdir(parents=True, exist_ok=True)
        expected.write_text("", encoding="utf-8")
        assert thread._is_completed(task)

    def test_full_process_completed(self, tmp_path, qapp):
        video = tmp_path / "a.mp4"
        video.write_bytes(b"")
        thread = BatchProcessThread()
        task = BatchTask(str(video), BatchTaskType.FULL_PROCESS)
        trans = thread.factory.create_transcribe_task(
            str(video), need_next_task=True
        )
        subtitle = thread.factory.create_subtitle_task(
            trans.output_path, str(video), need_next_task=True
        )
        synthesis = thread.factory.create_synthesis_task(
            str(video), subtitle.output_path, need_next_task=True
        )
        expected = (
            Path(synthesis.output_path)
            if cfg.need_video.value
            else Path(subtitle.output_path)
        )
        expected.parent.mkdir(parents=True, exist_ok=True)
        expected.write_bytes(b"")
        assert thread._is_completed(task)


class TestSkipCompleted:
    def test_default_enabled(self):
        assert cfg.skip_completed.defaultValue is True

    def test_skip_when_enabled_and_output_exists(self, tmp_path, qapp, monkeypatch):
        monkeypatch.setattr(cfg.skip_completed, "value", True)
        video = tmp_path / "a.mp4"
        video.write_bytes(b"")
        thread = BatchProcessThread()
        task = BatchTask(str(video), BatchTaskType.TRANSCRIBE)
        expected = Path(thread.factory.create_transcribe_task(str(video)).output_path)
        expected.write_text("", encoding="utf-8")

        progress_events: list[tuple[str, int]] = []

        def on_progress(path: str, value: int, message: str) -> None:
            progress_events.append((path, value))

        thread.task_progress.connect(on_progress)
        thread._process_task(task)

        assert task.status == BatchTaskStatus.COMPLETED
        assert task.progress == 100
        assert progress_events == [(str(video), 100)]

    def test_no_skip_when_disabled(self, tmp_path, qapp, monkeypatch):
        monkeypatch.setattr(cfg.skip_completed, "value", False)
        video = tmp_path / "b.mp4"
        video.write_bytes(b"")
        thread = BatchProcessThread()
        task = BatchTask(str(video), BatchTaskType.TRANSCRIBE)
        expected = Path(thread.factory.create_transcribe_task(str(video)).output_path)
        expected.write_text("", encoding="utf-8")

        def broken(*args, **kwargs):
            raise AssertionError("_is_completed must not be called when disabled")

        handled = []
        thread._is_completed = broken
        thread._handle_transcribe_task = lambda t: handled.append(t)
        thread._process_task(task)

        assert handled == [task]
        assert task.status == BatchTaskStatus.RUNNING


class TestTaskLifecycle:
    def test_error_in_completion_check_is_failed_not_dropped(self, tmp_path, qapp):
        """An exception before RUNNING must still route through error handling."""
        video = tmp_path / "a.mp4"
        video.write_bytes(b"")
        thread = BatchProcessThread()
        task = BatchTask(str(video), BatchTaskType.TRANSCRIBE)

        def broken(*args, **kwargs):
            raise KeyError("broken config")

        thread._is_completed = broken
        thread._on_error_wrapper = lambda t, e: None  # capture, no retry timer
        thread._process_task(task)
        # Error handler was reached (status left RUNNING), not silently dropped.
        assert task.status == BatchTaskStatus.RUNNING

    def test_finished_after_cancel_does_not_mark_complete(self, tmp_path, qapp):
        thread = BatchProcessThread()
        task = BatchTask(str(tmp_path / "a.mp4"), BatchTaskType.TRANSCRIBE)
        task.status = BatchTaskStatus.CANCELLED
        thread._on_finished_wrapper(task)
        assert task.status == BatchTaskStatus.CANCELLED


class TestShouldRetry:
    def test_transient_errors_retryable(self):
        assert BatchProcessThread._should_retry("429 Too Many Requests")
        assert BatchProcessThread._should_retry("Connection reset by peer")
        assert BatchProcessThread._should_retry("Read timed out")

    def test_permanent_errors_not_retryable(self):
        assert not BatchProcessThread._should_retry("Invalid API key")
        assert not BatchProcessThread._should_retry("The model does not exist")
        assert not BatchProcessThread._should_retry("Invalid connection string")
