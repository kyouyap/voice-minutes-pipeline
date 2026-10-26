"""録音全体の状態を保存・取得する。"""

from dataclasses import asdict
from contextlib import closing
import os
import time

from ..clients.sqlite import State
from ..models.job import Job
from ..models.recording import Recording
from ..models.settings import ConfigValues


class JobTracking:
    """SQLite接続を各操作内へ閉じ込める。"""

    def __init__(self, settings: ConfigValues):
        """状態ファイルの位置だけを保持する。"""
        self.path = settings.data / "state.sqlite3"

    def register(self, recording: Recording) -> None:
        """既存IDとその保存値を変更せず登録する。"""
        with closing(State(self.path)) as state:
            state.register(
                recording.job_id,
                recording.audio_path.name,
                recording.recorded_at_text or recording.recorded_at.isoformat(),
            )

    def list_ready(self, now: float) -> list[Job]:
        """終了・停止・予定前を除いた既存ジョブを取得する。"""
        with closing(State(self.path)) as state:
            return [
                Job(**row)
                for row in state.rows()
                if row["stage"] not in {"done", "local_done"}
                and not row["blocked"]
                and row["next_attempt"] <= now
            ]

    def save(self, job: Job) -> None:
        """ジョブの既存列だけを更新する。"""
        values = asdict(job)
        for key in ("id", "audio", "recorded_at"):
            values.pop(key)
        with closing(State(self.path)) as state:
            state.update(job.id, **values)

    def is_private(self, job: Job) -> bool:
        """旧非公開意図は投稿途中でも送信を止める。"""
        with closing(State(self.path)) as state:
            return job.visibility == "local" or state.has_private_intent(job.id)

    def cooldown(self) -> float:
        """Notion全体の待機予定を取得する。"""
        with closing(State(self.path)) as state:
            value = state.meta("notion_cooldown")
            return float(value) if value else 0

    def set_cooldown(self, until: float) -> None:
        """429の待機予定を共有する。"""
        with closing(State(self.path)) as state:
            state.save_meta({"notion_cooldown": str(until)})

    def heartbeat(self) -> None:
        """workerの生存時刻を保存する。"""
        with closing(State(self.path)) as state:
            state.save_meta(
                {"heartbeat": str(time.time()), "worker_pid": str(os.getpid())}
            )

    def get_unfinished(self, prefix: str) -> Job:
        """一意な未完了ジョブを取得し、曖昧な指定を拒否する。"""
        with closing(State(self.path)) as state:
            matches = [row for row in state.rows() if row["id"].startswith(prefix)]
        if len(matches) != 1:
            raise ValueError("id_missing_or_ambiguous")
        job = Job(**matches[0])
        if job.stage in {"done", "local_done"}:
            raise ValueError("job_already_finished")
        return job
