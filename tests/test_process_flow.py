"""worker停止が生成部品の寿命へ届くことを検証する。"""

from unittest.mock import Mock
from voice_minutes.models.settings import ConfigValues
from voice_minutes.services.recording_pipeline import RecordingPipeline


def test_worker_stop_delegates_to_owned_minutes_component(tmp_path):
    """Given 準備済みworker / When 停止 / Then 所有部品が後始末する。"""
    pipeline = RecordingPipeline(ConfigValues(tmp_path, tmp_path, tmp_path))
    pipeline.processing = Mock()
    pipeline.cancel()
    pipeline.processing.cancel.assert_called_once_with()
