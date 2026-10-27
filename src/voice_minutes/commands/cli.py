"""引数・設定を一度確定しServiceを実行する。"""

from __future__ import annotations
import argparse
import getpass
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import sys
import time
from types import FrameType
from ..config.settings import Config
from ..services.recording_pipeline import RecordingPipeline
from ..services.maintenance import Maintenance

DEFAULT_CONFIG = (
    Path.home() / "Library/Application Support/voice-minutes-pipeline/config.toml"
)


def main(argv: list[str] | None = None) -> int:
    """コマンドを解釈し結果を表示する。"""
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Minutes → Notion")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run")
    sub.add_parser("once")
    sub.add_parser("status")
    sub.add_parser("set-token")
    sub.add_parser("use-jpr")
    h = sub.add_parser("healthcheck")
    h.add_argument("--remote", action="store_true")
    r = sub.add_parser("retry")
    r.add_argument(
        "id", help="full hash or unique prefix; publishing jobs only reconcile"
    )
    b = sub.add_parser("backup")
    b.add_argument("destination", type=Path)
    s = sub.add_parser("service")
    s.add_argument("action", choices=["start", "stop", "restart", "status", "diagnose"])
    e = sub.add_parser("enable-cloud")
    e.add_argument("--optout-confirmed", action="store_true", required=True)
    m = sub.add_parser("resolve-missing")
    m.add_argument("id")
    m.add_argument("--confirmed-no-page", action="store_true", required=True)
    a = sub.add_parser("enqueue")
    a.add_argument("audio", type=Path)
    args = parser.parse_args(argv)
    if args.command == "set-token":
        Maintenance.token(getpass.getpass("Notion integration token（非表示）: "))
        print("Keychainへ保存しました。")
        return 0
    if args.command == "service":
        return Maintenance.service(args.action)
    cfg = Config.load(args.config)
    maintenance = Maintenance(cfg)
    if args.command == "use-jpr":
        maintenance.configure_jpr(args.config)
        return maintenance.service("restart")
    if args.command == "enable-cloud":
        maintenance.enable_cloud(args.config)
        print("Minutes生成・Notion保存を有効にしました。")
        return 0
    if args.command in {"status", "healthcheck"}:
        result = (
            maintenance.status()
            if args.command == "status"
            else maintenance.check(args.remote)
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return (
            0
            if args.command == "status"
            or all(
                value for key, value in result.items() if key != "isolated_codex_auth"
            )
            else 1
        )
    if args.command == "enqueue":
        print(maintenance.enqueue(args.audio))
        return 0
    with maintenance.lock():
        if args.command == "backup":
            print(maintenance.backup(args.destination, args.config))
            return 0
        if args.command in {"retry", "resolve-missing"}:
            maintenance.retry(args.id, args.command == "resolve-missing")
            print("再試行を予約しました。")
            return 0
        cfg.logs.mkdir(parents=True, exist_ok=True, mode=0o700)
        handler = RotatingFileHandler(
            cfg.logs / "worker.log", maxBytes=5_000_000, backupCount=4
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
        maintenance.prepare_worker()
        pipeline = RecordingPipeline(cfg)
        running = True

        def stop(signum: int, frame: FrameType | None) -> None:
            """workerと所有子プロセスの停止を依頼する。"""
            nonlocal running
            running = False
            pipeline.cancel()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        try:
            while running:
                pipeline.run_once()
                if args.command == "once":
                    break
                for _ in range(max(1, int(cfg.poll_seconds))):
                    if not running:
                        break
                    time.sleep(1)
        finally:
            pipeline.cancel()
    return 0


def entry() -> int:
    """入力やcredentialを含まない終了理由だけを表示する。"""
    try:
        return main()
    except Exception as error:
        print(
            "operation_failed:"
            + type(error).__name__
            + " — docs/operations/README.mdを確認してください。",
            file=sys.stderr,
        )
        return 1
