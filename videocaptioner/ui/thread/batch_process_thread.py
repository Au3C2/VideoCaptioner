import queue
import threading
import time
from functools import partial
from pathlib import Path
from typing import Dict, Optional

from PyQt5.QtCore import QThread, pyqtSignal

from videocaptioner.core.entities import (
    BatchTaskStatus,
    BatchTaskType,
    TranscribeOutputFormatEnum,
    TranscribeTask,
)
from videocaptioner.core.utils.logger import setup_logger
from videocaptioner.ui.common.config import cfg
from videocaptioner.ui.task_factory import TaskFactory
from videocaptioner.ui.thread.subtitle_thread import SubtitleThread
from videocaptioner.ui.thread.transcript_thread import TranscriptThread
from videocaptioner.ui.thread.video_synthesis_thread import VideoSynthesisThread

logger = setup_logger("batch_process_thread")

# Concurrent tasks naturally sit in different pipeline stages (extract ->
# transcribe -> translate). ASR is serialized by a semaphore in
# transcript_thread, so this mainly overlaps the I/O-bound stages.
MAX_CONCURRENT_TASKS = 3
MAX_RETRIES = 2
RETRY_DELAY_SECONDS = 30


class BatchTask:
    def __init__(self, file_path: str, task_type: BatchTaskType):
        self.file_path = file_path
        self.task_type = task_type
        self.status = BatchTaskStatus.WAITING
        self.progress = 0
        self.error_message = ""
        self.current_thread: Optional[QThread] = None
        self.retry_count = 0


class BatchProcessThread(QThread):
    # 信号定义
    task_progress = pyqtSignal(str, int, str)  # file_path, progress, status
    task_error = pyqtSignal(str, str)  # file_path, error_message
    task_completed = pyqtSignal(str)  # file_path

    def __init__(self):
        super().__init__()
        self.task_queue = queue.Queue()
        self.current_tasks: Dict[str, BatchTask] = {}
        self.max_concurrent_tasks = MAX_CONCURRENT_TASKS
        self.is_running = False
        self.factory = TaskFactory()
        self.threads = []  # 保存所有创建的线程

    def add_task(self, task: BatchTask):
        self.task_queue.put(task)
        self.current_tasks[task.file_path] = task
        if not self.isRunning():
            self.is_running = True
            self.start()

    def run(self):
        while self.is_running:
            # 检查是否有正在运行的任务数量是否达到上限
            running_tasks = sum(
                1
                for task in self.current_tasks.values()
                if task.status == BatchTaskStatus.RUNNING
            )

            if running_tasks < self.max_concurrent_tasks:
                try:
                    # 非阻塞方式获取任务
                    task = self.task_queue.get_nowait()
                    self._process_task(task)
                except queue.Empty:
                    time.sleep(0.1)  # 避免CPU过度使用
            else:
                time.sleep(0.1)

    def _process_task(self, batch_task: BatchTask):
        # Mark RUNNING before any check so a failure in _is_completed still
        # routes through the normal error/retry path instead of being dropped.
        batch_task.status = BatchTaskStatus.RUNNING
        running = sum(
            1
            for t in self.current_tasks.values()
            if t.status == BatchTaskStatus.RUNNING
        )
        logger.info(
            "Batch task started: %s (running %d/%d)",
            batch_task.file_path,
            running,
            self.max_concurrent_tasks,
        )
        try:
            # Read the setting per task so a toggle during a batch takes effect
            # immediately, including for retries that are queued again.
            if cfg.skip_completed.value and self._is_completed(batch_task):
                logger.info("Skipping completed task: %s", batch_task.file_path)
                batch_task.status = BatchTaskStatus.COMPLETED
                batch_task.progress = 100
                self.task_progress.emit(
                    batch_task.file_path, 100, str(BatchTaskStatus.COMPLETED)
                )
                self.task_completed.emit(batch_task.file_path)
                return

            self.task_progress.emit(
                batch_task.file_path, 0, str(BatchTaskStatus.RUNNING)
            )

            if batch_task.task_type == BatchTaskType.TRANSCRIBE:
                self._handle_transcribe_task(batch_task)
            elif batch_task.task_type == BatchTaskType.SUBTITLE:
                self._handle_subtitle_task(batch_task)
            elif batch_task.task_type == BatchTaskType.TRANS_SUB:
                self._handle_trans_sub_task(batch_task)
            elif batch_task.task_type == BatchTaskType.FULL_PROCESS:
                self._handle_full_process_task(batch_task)

        except Exception as e:
            logger.exception(f"处理任务失败: {str(e)}")
            self._on_error_wrapper(batch_task, str(e))

    def _on_progress_wrapper(self, batch_task: BatchTask, progress: int, message: str):
        """进度信号包装器"""
        self.task_progress.emit(batch_task.file_path, progress, message)

    def _on_error_wrapper(self, batch_task: BatchTask, error: str):
        """Reschedule retryable failures, otherwise mark the task failed."""
        if batch_task.status != BatchTaskStatus.RUNNING:
            return
        if self._should_retry(error) and batch_task.retry_count < MAX_RETRIES:
            batch_task.retry_count += 1
            batch_task.status = BatchTaskStatus.WAITING
            logger.warning(
                "Task failed, retrying in %ds (%d/%d): %s",
                RETRY_DELAY_SECONDS,
                batch_task.retry_count,
                MAX_RETRIES,
                error,
            )
            def _requeue() -> None:
                # A stopped batch must not pick up stale retries later.
                if self.is_running and batch_task.status == BatchTaskStatus.WAITING:
                    self.task_queue.put(batch_task)

            timer = threading.Timer(RETRY_DELAY_SECONDS, _requeue)
            timer.daemon = True
            timer.start()
            return
        batch_task.status = BatchTaskStatus.FAILED
        batch_task.error_message = error
        self.task_error.emit(batch_task.file_path, error)

    def _is_completed(self, batch_task: BatchTask) -> bool:
        """Return True when the task's final output already exists.

        Output locations are delegated to TaskFactory so this stays in sync
        with the real layout (work_dir subtrees for chained tasks), and exact
        filenames are used instead of glob patterns to avoid prefix collisions.
        """
        file_path = batch_task.file_path
        try:
            if batch_task.task_type == BatchTaskType.TRANSCRIBE:
                task = self.factory.create_transcribe_task(file_path)
                output = Path(task.output_path)
                fmt = cfg.transcribe_output_format.value
                if fmt == TranscribeOutputFormatEnum.ALL:
                    return all(
                        output.with_suffix(f".{member.value.lower()}").exists()
                        for member in TranscribeOutputFormatEnum
                        if member != TranscribeOutputFormatEnum.ALL
                    )
                return output.with_suffix(f".{fmt.value.lower()}").exists()

            if batch_task.task_type == BatchTaskType.SUBTITLE:
                task = self.factory.create_subtitle_task(file_path)
                return Path(task.output_path).exists()

            if batch_task.task_type == BatchTaskType.TRANS_SUB:
                trans = self.factory.create_transcribe_task(
                    file_path, need_next_task=True
                )
                subtitle = self.factory.create_subtitle_task(
                    trans.output_path, file_path, need_next_task=True
                )
                return Path(subtitle.output_path).exists()

            if batch_task.task_type == BatchTaskType.FULL_PROCESS:
                trans = self.factory.create_transcribe_task(
                    file_path, need_next_task=True
                )
                subtitle = self.factory.create_subtitle_task(
                    trans.output_path, file_path, need_next_task=True
                )
                synthesis = self.factory.create_synthesis_task(
                    file_path, subtitle.output_path, need_next_task=True
                )
                if cfg.need_video.value:
                    return Path(synthesis.output_path).exists()
                return Path(subtitle.output_path).exists()
        except (OSError, TypeError, ValueError):
            return False
        return False

    @staticmethod
    def _should_retry(error: str) -> bool:
        """Only transient failures (rate limits, network) are worth retrying."""
        text = (error or "").lower()
        if any(
            marker in text
            for marker in ("rate limit", "429", "timeout", "timed out", "try again")
        ):
            return True
        return any(
            marker in text
            for marker in (
                "connectionreset",
                "connection reset",
                "connectionrefused",
                "connection refused",
                "connectionaborted",
                "connection aborted",
            )
        )

    def _on_finished_wrapper(self, batch_task: BatchTask, task=None):
        """完成信号包装器"""
        if batch_task.status == BatchTaskStatus.CANCELLED:
            return
        logger.info("Batch task finished: %s", batch_task.file_path)
        batch_task.status = BatchTaskStatus.COMPLETED
        batch_task.progress = 100
        self.task_completed.emit(batch_task.file_path)
        if batch_task.current_thread in self.threads:
            self.threads.remove(batch_task.current_thread)

    def _handle_transcribe_task(self, batch_task: BatchTask):
        # self.max_concurrent_tasks = 3
        task = self.factory.create_transcribe_task(batch_task.file_path)
        thread = TranscriptThread(task)
        batch_task.current_thread = thread

        # 保存线程引用
        self.threads.append(thread)

        thread.progress.connect(  # type: ignore
            partial(self._on_progress_wrapper, batch_task)  # type: ignore
        )
        thread.error.connect(  # type: ignore
            partial(self._on_error_wrapper, batch_task)  # type: ignore
        )
        thread.finished.connect(  # type: ignore
            partial(self._on_finished_wrapper, batch_task)  # type: ignore
        )

        thread.start()

    def _handle_subtitle_task(self, batch_task: BatchTask):
        logger.info(f"开始处理字幕任务: {batch_task.file_path}")

        task = self.factory.create_subtitle_task(batch_task.file_path)
        thread = SubtitleThread(task)
        batch_task.current_thread = thread

        # 保存线程引用
        self.threads.append(thread)

        thread.progress.connect(  # type: ignore
            partial(self._on_progress_wrapper, batch_task)  # type: ignore
        )
        thread.error.connect(  # type: ignore
            partial(self._on_error_wrapper, batch_task)  # type: ignore
        )
        thread.finished.connect(  # type: ignore
            partial(self._on_finished_wrapper, batch_task)  # type: ignore
        )

        thread.start()

    def _handle_trans_sub_task(self, batch_task: BatchTask):
        trans_task = self.factory.create_transcribe_task(
            batch_task.file_path, need_next_task=True
        )
        thread = TranscriptThread(trans_task)
        batch_task.current_thread = thread
        self.current_tasks[batch_task.file_path] = batch_task

        # 保存线程引用
        self.threads.append(thread)

        thread.progress.connect(
            partial(self._on_trans_sub_progress_wrapper, batch_task)
        )
        thread.error.connect(partial(self._on_error_wrapper, batch_task))
        thread.finished.connect(
            partial(self._on_trans_sub_finished_wrapper, batch_task)
        )

        thread.start()

    def _on_trans_sub_progress_wrapper(
        self, batch_task: BatchTask, progress: int, message: str
    ):
        """转录+字幕任务进度包装器"""
        progress = progress // 2  # 转录占50%进度
        self.task_progress.emit(batch_task.file_path, progress, message)

    def _on_trans_sub_finished_wrapper(
        self, batch_task: BatchTask, task: TranscribeTask
    ):
        """转录+字幕任务转录完成包装器"""
        if batch_task.current_thread in self.threads:
            self.threads.remove(batch_task.current_thread)

        # 创建字幕任务
        if not task.output_path:
            raise ValueError("Task output_path is None")
        subtitle_task = self.factory.create_subtitle_task(
            task.output_path, batch_task.file_path, need_next_task=True
        )
        # Reuse the in-memory transcript instead of re-parsing the saved SRT.
        subtitle_task.asr_data = task.asr_data
        thread = SubtitleThread(subtitle_task)
        batch_task.current_thread = thread
        self.current_tasks[batch_task.file_path] = batch_task

        # 保存线程引用
        self.threads.append(thread)

        thread.progress.connect(
            partial(self._on_trans_sub_subtitle_progress_wrapper, batch_task)
        )
        thread.error.connect(partial(self._on_error_wrapper, batch_task))
        thread.finished.connect(partial(self._on_finished_wrapper, batch_task))

        thread.start()

    def _on_trans_sub_subtitle_progress_wrapper(
        self, batch_task: BatchTask, progress: int, message: str
    ):
        """转录+字幕任务字幕进度包装器"""
        progress = 50 + progress // 2  # 字幕处理占后50%进度
        self.task_progress.emit(batch_task.file_path, progress, message)

    def _handle_full_process_task(self, batch_task: BatchTask):
        # 首先创建转录任务
        trans_task = self.factory.create_transcribe_task(
            batch_task.file_path, need_next_task=True
        )
        thread = TranscriptThread(trans_task)
        batch_task.current_thread = thread

        # 保存线程引用
        self.threads.append(thread)

        thread.progress.connect(partial(self.on_full_process_progress, batch_task))
        thread.error.connect(partial(self._on_error_wrapper, batch_task))
        thread.finished.connect(partial(self.on_full_process_finished, batch_task))

        thread.start()

    def on_full_process_progress(
        self, batch_task: BatchTask, progress: int, message: str
    ):
        """处理全流程任务的转录进度"""
        if batch_task.status == BatchTaskStatus.RUNNING:
            progress_value = progress // 3  # 转录占33%进度
            self.task_progress.emit(batch_task.file_path, progress_value, message)

    def on_full_process_finished(self, batch_task: BatchTask, task: TranscribeTask):
        """处理转录完成后开始字幕任务"""
        if batch_task.current_thread in self.threads:
            self.threads.remove(batch_task.current_thread)

        # 转录完成后创建字幕任务
        if not task.output_path:
            raise ValueError("Task output_path is None")
        subtitle_task = self.factory.create_subtitle_task(
            task.output_path,
            batch_task.file_path,
            need_next_task=True,
        )
        # Reuse the in-memory transcript instead of re-parsing the saved SRT.
        subtitle_task.asr_data = task.asr_data
        thread = SubtitleThread(subtitle_task)
        batch_task.current_thread = thread

        # 保存线程引用
        self.threads.append(thread)

        thread.progress.connect(
            partial(self.on_full_process_subtitle_progress, batch_task)
        )
        thread.error.connect(partial(self._on_error_wrapper, batch_task))
        thread.finished.connect(
            partial(self.on_full_process_subtitle_finished, batch_task)
        )

        thread.start()

    def on_full_process_subtitle_progress(
        self, batch_task: BatchTask, progress: int, message: str
    ):
        """处理全流程任务中字幕部分的进度"""
        if batch_task.status == BatchTaskStatus.RUNNING:
            progress_value = 33 + progress // 3  # 字幕处理占中间33%进度
            self.task_progress.emit(batch_task.file_path, progress_value, message)

    def on_full_process_subtitle_finished(
        self, batch_task: BatchTask, video_path: str, subtitle_path: str
    ):
        """处理字幕完成后开始视频合成任务"""
        if batch_task.current_thread in self.threads:
            self.threads.remove(batch_task.current_thread)

        # 字幕完成后创建视频合成任务
        synthesis_task = self.factory.create_synthesis_task(video_path, subtitle_path)
        thread = VideoSynthesisThread(synthesis_task)
        batch_task.current_thread = thread

        # 保存线程引用
        self.threads.append(thread)

        thread.progress.connect(
            partial(self.on_full_process_synthesis_progress, batch_task)
        )
        thread.error.connect(partial(self._on_error_wrapper, batch_task))
        thread.finished.connect(partial(self._on_finished_wrapper, batch_task))

        thread.start()

    def on_full_process_synthesis_progress(
        self, batch_task: BatchTask, progress: int, message: str
    ):
        """处理全流程任务中视频合成部分的进度"""
        if batch_task.status == BatchTaskStatus.RUNNING:
            progress_value = 66 + progress // 3  # 视频合成占最后34%进度
            self.task_progress.emit(batch_task.file_path, progress_value, message)

    def stop_task(self, file_path: str):
        if file_path in self.current_tasks:
            task = self.current_tasks[file_path]
            # Mark cancelled so a pending retry timer cannot re-queue it.
            task.status = BatchTaskStatus.CANCELLED
            if task.current_thread:
                if hasattr(task.current_thread, "stop"):
                    task.current_thread.stop()  # type: ignore
            del self.current_tasks[file_path]
            # 从队列中移除任务
            with self.task_queue.mutex:
                self.task_queue.queue.clear()

    def stop_all(self):
        self.is_running = False
        # 停止所有线程
        for thread in self.threads:
            if hasattr(thread, "stop"):
                thread.stop()  # type: ignore
            thread.wait()  # 等待线程结束
        self.threads.clear()
        self.current_tasks.clear()
        # 清空任务队列
        with self.task_queue.mutex:
            self.task_queue.queue.clear()
