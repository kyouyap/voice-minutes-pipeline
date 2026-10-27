"""録音の参照を各工程へ渡し、既存状態と再試行を進める。"""

from datetime import datetime
from pathlib import Path
import logging
import time

from ..components.recording_intake import RecordingIntake
from ..components.job_tracking import JobTracking
from ..components.minutes_processing import MinutesProcessing
from ..components.notion_publishing import NotionPublishing
from ..models.job import Job, Permanent, Retryable, Uncertain
from ..models.recording import Recording
from ..models.settings import ConfigValues


class RecordingPipeline:
    """保存済み成果物を優先して全体手順を接続する。"""

    def __init__(self, settings: ConfigValues):
        """確定済み設定で具体的なComponentを準備する。"""
        self.stopped = False
        self.settings = settings
        self.intake = RecordingIntake(settings)
        self.tracking = JobTracking(settings)
        self.processing = MinutesProcessing(settings)
        self.publishing = NotionPublishing(settings)

    def cancel(self) -> None:
        """生成Componentが所有する子プロセスを停止する。"""
        self.stopped = True
        self.processing.cancel()

    def run_once(self, now: float | None = None) -> None:
        """取り込み、登録、生成または公開、全体状態保存を行う。"""
        if self.stopped:
            return
        now = time.time() if now is None else now
        for recording in self.intake.scan(now):
            self.tracking.register(recording)
        self.tracking.heartbeat()
        for job in self.tracking.list_ready(now):
            if self.stopped:
                break
            if (
                job.stage in {"done", "local_done"}
                or job.blocked
                or job.next_attempt > now
            ):
                continue
            if not self.settings.cloud_enabled:
                continue
            self.intake.refresh_privacy()
            if self.tracking.is_private(job):
                continue
            started = time.monotonic()
            outcome, reason = "pending", "publish_deferred"
            logging.info("phase=attempt event=start id=%s", job.id[:12])
            try:
                audio = Path(job.audio)
                if not audio.is_absolute():
                    audio = self.settings.data / "audio" / audio
                recording = Recording(
                    job.id,
                    audio,
                    datetime.fromisoformat(job.recorded_at.replace("Z", "+00:00")),
                    job.recorded_at,
                )
                artifact = self.publishing.saved_artifact(
                    recording, resume=job.stage == "publishing"
                )
                if artifact is None:
                    if job.stage == "publishing":
                        raise Uncertain("notion_artifact_missing", 300)
                    artifact = self.processing.process(recording)
                else:
                    logging.info(
                        "phase=generation event=reuse outcome=cached id=%s", job.id[:12]
                    )
                resume = job.stage == "publishing"
                if not resume:
                    job.stage, job.error_code = "summarized", None
                    self.tracking.save(job)
                self.intake.refresh_privacy()
                if (
                    self.stopped
                    or self.tracking.is_private(job)
                    or self.tracking.cooldown() > now
                ):
                    continue
                job.stage = "publishing"
                self.tracking.save(job)
                published = time.monotonic()
                publish_outcome, publish_reason = "failed", "internal_error"
                logging.info("phase=publish event=start id=%s", job.id[:12])
                try:
                    result = self.publishing.publish(recording, artifact, resume=resume)
                    publish_outcome = (
                        "complete" if result.status == "complete" else "pending"
                    )
                    publish_reason = (
                        "none" if result.status == "complete" else "publish_pending"
                    )
                except Retryable:
                    publish_reason = "publish_pending"
                    raise
                finally:
                    logging.info(
                        "phase=publish event=end elapsed_seconds=%.3f outcome=%s reason=%s id=%s",
                        time.monotonic() - published,
                        publish_outcome,
                        publish_reason,
                        job.id[:12],
                    )
                job.notion_id = result.page_id or job.notion_id
                job.notion_url = result.page_url or job.notion_url
                if result.status == "complete":
                    job.stage, job.attempts, job.error_code = "done", 0, None
                    job.next_attempt, job.blocked = 0, 0
                    self.tracking.save(job)
                    outcome, reason = "complete", "none"
                else:
                    if result.status == "waiting" and not resume:
                        job.stage = "summarized"
                    error_type = (
                        Permanent
                        if result.status == "blocked"
                        else Uncertain
                        if result.status == "reconcile"
                        else Retryable
                    )
                    raise error_type(
                        result.error_code or "notion_pending",
                        result.retry_after_seconds,
                    )
            except Exception as error:
                outcome = "pending" if isinstance(error, Uncertain) else "retry"
                reason = (
                    "publish_pending"
                    if job.stage == "publishing" and isinstance(error, Retryable)
                    else "processing_pending"
                    if isinstance(error, Retryable)
                    else "internal_error"
                )
                self._wait(job, error, now)
            finally:
                logging.info(
                    "phase=attempt event=end elapsed_seconds=%.3f outcome=%s reason=%s id=%s",
                    time.monotonic() - started,
                    outcome,
                    reason,
                    job.id[:12],
                )

    def _wait(self, job: Job, error: Exception, now: float) -> None:
        """資源待ちと投稿照合を通常の失敗上限から区別する。"""
        code = (
            error.code
            if isinstance(error, Retryable)
            else "internal_" + type(error).__name__
        )
        delay = error.delay if isinstance(error, Retryable) else 0
        if code in {"resource_memory_pressure", "resource_memory_status_unavailable"}:
            job.next_attempt = time.time() + max(delay, 300)
            job.blocked = 0
        else:
            job.attempts += 1
            job.next_attempt = max(now, time.time()) + max(
                delay, min(3600, 30 * 2 ** min(job.attempts - 1, 7))
            )
            job.blocked = int(
                isinstance(error, Permanent)
                or (
                    job.attempts >= self.settings.max_attempts
                    and job.stage != "publishing"
                )
            )
        job.error_code = code
        self.tracking.save(job)
        if code == "notion_rate_limit":
            self.tracking.set_cooldown(job.next_attempt)
        logging.warning(
            "job_pending id=%s stage=%s reason=%s",
            job.id[:12],
            job.stage,
            "processing_pending" if isinstance(error, Retryable) else "internal_error",
        )
