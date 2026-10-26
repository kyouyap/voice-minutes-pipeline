"""工程間で共有する公開例外。"""


class Retryable(Exception):
    """秘密を含まない理由コードと再試行待ち時間。"""

    def __init__(self, code: str, delay: float = 0):
        """理由コードと最短待ち時間を保持する。"""
        super().__init__(code)
        self.code, self.delay = code, delay


class Uncertain(Retryable):
    """外部保存の成否が不明で、照合を要する。"""


class Permanent(Retryable):
    """設定などの修正まで処理を止める。"""


class GenerationPending(Retryable):
    """議事録が完成しておらず、公開を保留する。"""
