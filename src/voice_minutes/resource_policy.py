"""旧メモリ監視importの互換入口。"""
import sys
from .clients import resource_policy
sys.modules[__name__] = resource_policy
