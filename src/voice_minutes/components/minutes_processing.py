"""Minutes生成依頼と保存済み成果物の再利用。"""

from __future__ import annotations


from ..clients.files import read_cached_json, save_json
from ..clients.minutes import MinutesClient
from ..clients.processes import cancel_active_child
from ..models.minutes_validation import validate_minutes as validate_minutes
from ..models.minutes import ArtifactRef
from ..models.recording import Recording
from ..models.settings import ConfigValues


class MinutesProcessing:
    """完成したnative JSONを保存し、その参照だけを公開工程へ返す。"""

    def __init__(self, settings: ConfigValues):
        """確定済み設定で操作に必要なClientを準備する。"""
        self.settings = settings
        self.client = MinutesClient(settings)

    def cancel(self) -> None:
        """所有する生成プロセスを終了する。"""
        cancel_active_child()

    def process(self, recording: Recording) -> ArtifactRef:
        """保存済み成果物を再利用し、未生成なら生成・完成確認・保存する。

        Args:
            recording: 原音参照と録音情報。

        Returns:
            atomic保存済みnative JSONの参照。

        Raises:
            GenerationPending: 必要な本文や処理状態が未完成の場合。
        """
        path = (
            self.settings.data
            / "minutes_artifacts"
            / f"{recording.job_id}.minutes.json"
        )
        value = read_cached_json(path)
        if value is None:
            meeting = self.client.process(recording.audio_path)
            value = self.client.get(meeting)
            validate_minutes(value)
            save_json(path, value)
        else:
            validate_minutes(value)
        return ArtifactRef(recording.job_id, path, "minutes")
