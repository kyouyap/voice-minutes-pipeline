"""Minutes生成依頼と保存済み成果物の再利用。"""

from __future__ import annotations

import logging
import math
import time

from ..clients.files import read_cached_json, save_json
from ..clients.minutes import MinutesClient
from ..clients.recordings import probe
from ..models.job import Retryable
from ..clients.processes import cancel_active_child
from ..models.minutes_validation import validate_minutes as validate_minutes
from ..models.minutes import ArtifactRef
from ..models.recording import Recording
from ..models.settings import ConfigValues


class MinutesProcessing:
    """完成したnative JSONを保存し、その参照だけを公開工程へ返す。"""

    def __init__(self, settings: ConfigValues):
        """確定済み設定で操作に必要なClientを準備する。"""
        self.stopped = False
        self.settings = settings
        self.client = MinutesClient(settings)

    def cancel(self) -> None:
        """以後のCLI起動を止め、所有する生成プロセスを終了する。"""
        self.stopped = True
        cancel_active_child()

    def process(self, recording: Recording) -> ArtifactRef:
        """保存済み成果物を再利用し、未生成なら生成・完成確認・保存する。

        Args:
            recording: 原音参照と録音情報。

        Returns:
            atomic保存済みnative JSONの参照。

        Raises:
            GenerationPending: 必要な本文や処理状態が未完成の場合。
            Retryable: 停止要求済み、または生成CLIに再試行可能な失敗がある場合。
        """
        path = (
            self.settings.data
            / "minutes_artifacts"
            / f"{recording.job_id}.minutes.json"
        )
        value = read_cached_json(path)
        if value is None:
            started = time.monotonic()
            logging.info("phase=generation event=start id=%s", recording.job_id[:12])
            outcome, reason = "failed", "internal_error"
            seconds = None
            try:
                self._check_cancelled()
                seconds = self._log_audio(recording)
                self._check_cancelled()
                meeting = self.client.process(recording.audio_path)
                self._check_cancelled()
                value = self.client.get(meeting)
                validate_minutes(value)
                save_json(path, value)
                outcome, reason = "complete", "none"
            except Retryable:
                if self.stopped:
                    outcome, reason = "cancelled", "generation_cancelled"
                else:
                    reason = "generation_pending"
                raise
            finally:
                elapsed = time.monotonic() - started
                logging.info(
                    "phase=generation event=end elapsed_seconds=%.3f outcome=%s reason=%s id=%s rtf=%s",
                    elapsed,
                    outcome,
                    reason,
                    recording.job_id[:12],
                    f"{elapsed / seconds:.3f}" if seconds else "unknown",
                )
        else:
            validate_minutes(value)
            logging.info(
                "phase=generation event=reuse outcome=cached id=%s",
                recording.job_id[:12],
            )
        return ArtifactRef(recording.job_id, path, "minutes")

    def _check_cancelled(self) -> None:
        """停止要求後に次のCLIを起動しない。"""
        if self.stopped:
            raise Retryable("generation_cancelled")

    def _log_audio(self, recording: Recording) -> float | None:
        """任意の音声時間とサイズを記録し、取得失敗は生成へ影響させない。"""
        seconds = None
        size = None
        try:
            size = recording.audio_path.stat().st_size
            duration = probe(self.settings, recording.audio_path)
            if math.isfinite(duration) and duration > 0:
                seconds = duration
        except Exception:
            pass
        logging.info(
            "minutes_audio id=%s bytes=%s audio_seconds=%s",
            recording.job_id[:12],
            size if size is not None else "unknown",
            seconds if seconds is not None else "unknown",
        )
        return seconds
