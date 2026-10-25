from __future__ import annotations

import argparse
from contextlib import closing
import fcntl
import getpass
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import plistlib
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import tomllib
from datetime import datetime

from .integrations import CodexSummarizer, LocalASR, NotionClient, cancel_active_child
from .pipeline import Config, Pipeline, State, atomic_json

DEFAULT_CONFIG = (
    Path.home() / "Library/Application Support/voice-minutes-pipeline/config.toml"
)
LABEL = "local.voice-minutes-pipeline"


class WorkerLock:
    def __init__(self, data):
        self.path = data / "worker.lock"

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.file = self.path.open("a+")
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.file.close()
            raise RuntimeError("worker_busy_stop_service_first") from None
        return self

    def __exit__(self, *args):
        self.file.close()


def check(cfg, remote=False):
    result = {
        "config": True,
        "cloud_enabled": cfg.cloud_enabled,
        "inbox_exists": cfg.inbox.is_dir(),
    }
    for name in ["minutes", "codex", "ffmpeg", "ffprobe"]:
        result[name + "_available"] = bool(shutil.which(getattr(cfg, name + "_bin")))
    try:
        speech = tomllib.loads((cfg.data / "minutes-config.toml").read_text())[
            "transcription"
        ]
        name = speech["model"]
        minimum = {
            "tiny": 70_000_000,
            "base": 130_000_000,
            "small": 400_000_000,
            "medium": 1_400_000_000,
            "large-v3": 3_000_000_000,
        }[name]
        folder = Path(
            speech.get("model_path", cfg.data / "minutes/models")
        ).expanduser()
        model = folder / f"ggml-{name}.bin"
        result["speech_model_installed"] = (
            model.is_file() and model.stat().st_size > minimum
        )
    except (OSError, ValueError, KeyError, TypeError):
        result["speech_model_installed"] = False
    result["isolated_codex_auth"] = bool((cfg.data / "codex/auth.json").is_file())
    try:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"OPENAI_API_KEY", "OPENAI_BASE_URL"}
        }
        r = subprocess.run(
            [cfg.codex_bin, "login", "status"],
            env={**env, "CODEX_HOME": str(cfg.data / "codex")},
            capture_output=True,
            text=True,
            timeout=30,
        )
        result["codex_logged_in"] = r.returncode == 0 and "ChatGPT" in (
            r.stdout + r.stderr
        )
    except (OSError, subprocess.TimeoutExpired):
        result["codex_logged_in"] = False
    try:
        token = NotionClient(cfg).token()
        result["notion_keychain_token"] = bool(token)
        if remote:
            source = NotionClient(cfg, token).request(
                "GET", "data_sources/" + cfg.data_source_id
            )
            expected = {
                "タイトル": "title",
                "録音日時": "date",
                "カテゴリ": "multi_select",
                "参加者": "multi_select",
                "ToDo有無": "checkbox",
                "処理ID": "rich_text",
            }
            result["notion_schema"] = all(
                source.get("properties", {}).get(k, {}).get("type") == v
                for k, v in expected.items()
            )
    except Exception:
        result["notion_keychain_token"] = False
    return result


def _launchctl(*args):
    return subprocess.run(
        ["/bin/launchctl", *args], capture_output=True, text=True, timeout=10
    )


def service_diagnostics():
    """Read only this agent's configuration and launchd messages, never audio/token data."""
    target = f"gui/{os.getuid()}/{LABEL}"
    plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    result = {
        "target": target,
        "registered": _launchctl("print", target).returncode == 0,
    }
    try:
        info = plist.stat()
        definition = plistlib.loads(plist.read_bytes())
        program = Path(definition["ProgramArguments"][0])
        result.update(
            plist_valid=definition.get("Label") == LABEL,
            plist_owner=info.st_uid,
            plist_mode=oct(info.st_mode & 0o777),
            program_executable=os.access(program, os.X_OK),
            working_directory_exists=Path(definition["WorkingDirectory"]).is_dir(),
        )
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        plistlib.InvalidFileException,
    ) as e:
        result["plist_error"] = type(e).__name__
    print(json.dumps(result, ensure_ascii=False, indent=2))
    try:
        logs = subprocess.run(
            [
                "/usr/bin/log",
                "show",
                "--last",
                "3m",
                "--style",
                "compact",
                "--predicate",
                f'process == "launchd" AND eventMessage CONTAINS "{LABEL}"',
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if logs.returncode == 0:
            print(logs.stdout[-6000:])
        else:
            print(
                "launchd詳細ログを取得できません。このコマンドは通常のターミナルで実行してください。"
            )
    except (OSError, subprocess.TimeoutExpired):
        print("launchd詳細ログの取得がタイムアウトまたは失敗しました。")
    return 0


def service(action):
    target = f"gui/{os.getuid()}/{LABEL}"
    if action == "diagnose":
        return service_diagnostics()
    if action in {"status", "stop"}:
        command = "print" if action == "status" else "bootout"
        return subprocess.run(["/bin/launchctl", command, target]).returncode
    loaded = _launchctl("print", target).returncode == 0
    if loaded:
        if action == "restart":
            # Keep the registration: bootout/bootstrap races can strand the job.
            # SIGTERM also lets the worker cancel its separate child process group.
            result = _launchctl("kill", "SIGTERM", target)
            if result.returncode == 0:
                print("再起動を要求しました。KeepAliveにより通常30秒以内に再開します。")
                return 0
            if result.returncode != 3:  # ESRCH: registered but not running
                print(result.stderr.strip(), file=sys.stderr)
                return result.returncode
        result = _launchctl("kickstart", target)
    else:
        plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
        if not plist.is_file():
            print(
                "LaunchAgentのplistがありません。docs/setup.mdの導入手順を確認してください。",
                file=sys.stderr,
            )
            return 1
        # A previous bootout can leave the label draining after it returns.
        # Retry EIO only, for at most 20 seconds; never unload another live worker.
        for delay in [0, 1, 2, 3, 4, 5, 5]:
            if delay:
                time.sleep(delay)
            result = _launchctl("bootstrap", f"gui/{os.getuid()}", str(plist))
            if result.returncode != 5:
                break
    if result.returncode:
        print(
            result.stderr.splitlines()[0]
            if result.stderr.strip()
            else f"launchctl failed: {result.returncode}",
            file=sys.stderr,
        )
        service_diagnostics()
    else:
        print("サービスの起動を要求しました。")
    return result.returncode


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        description="Local Minutes → subscription Codex → Notion"
    )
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
    a.add_argument("--local-only", action="store_true")
    memory = sub.add_parser("memory")
    commands = memory.add_subparsers(dest="memory_command", required=True)
    setup = commands.add_parser("setup")
    setup.add_argument("--root-page-id")
    commands.add_parser("status")
    commands.add_parser("ui")
    seed = commands.add_parser("seed")
    seed.add_argument("ids", nargs="+")
    evaluation = commands.add_parser("evaluate")
    evaluation.add_argument("fixture", type=Path)
    evaluation.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.command == "set-token":
        from .keychain import store_token

        store_token(getpass.getpass("Notion integration token（非表示）: "))
        print("Keychainへ保存しました。")
        return 0
    if args.command == "service":
        return service(args.action)
    cfg = Config.load(args.config)
    if args.command == "memory":
        return memory_command(cfg, args)
    if args.command == "use-jpr":
        from .jpr import configure

        configure(args.config, cfg)
        return service("restart")
    if args.command == "healthcheck":
        result = check(cfg, args.remote)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        required = [k for k in result if k != "isolated_codex_auth"]
        return 0 if all(result[k] for k in required) else 1
    if args.command == "enable-cloud":
        # Only the named boolean is changed; never silently enable on install/update.
        original = args.config.read_text()
        import re

        updated, n = re.subn(
            r"(?m)^cloud_enabled\s*=\s*false\s*$", "cloud_enabled = true", original
        )
        if not n and not cfg.cloud_enabled:
            raise RuntimeError("cloud_setting_not_found")
        tmp = args.config.with_suffix(".partial")
        tmp.write_text(updated)
        os.replace(tmp, args.config)
        print(
            "クラウド要約・Notion投稿を有効にしました。常駐中ならservice restartを実行してください。"
        )
        return 0
    if args.command == "status":
        path = cfg.data / "state.sqlite3"
        output = {
            "cloud_enabled": cfg.cloud_enabled,
            "state_exists": path.is_file(),
            "jobs": [],
            "waiting_sources": 0,
            "heartbeat": {},
        }
        # Observing a worker must not migrate its database or chmod its files.
        if path.is_file():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN")
                output["jobs"] = [
                    dict(row)
                    for row in db.execute(
                        "SELECT id,stage,visibility,attempts,error_code,blocked,notion_url "
                        "FROM jobs ORDER BY recorded_at,id"
                    )
                ]
                output["waiting_sources"] = db.execute(
                    "SELECT COUNT(*) FROM sources WHERE hash IS NULL"
                ).fetchone()[0]
                output["heartbeat"] = dict(
                    db.execute(
                        "SELECT key,value FROM meta WHERE key IN ('heartbeat','worker_pid')"
                    ).fetchall()
                )
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    if args.command == "enqueue":
        source = args.audio.resolve(strict=True)
        folder = cfg.inbox / "local-only" if args.local_only else cfg.inbox
        folder.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with source.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                digest.update(chunk)
        dest = folder / (digest.hexdigest() + source.suffix.lower())
        temp = folder / (".enqueue-" + str(os.getpid()))
        shutil.copyfile(source, temp)
        os.replace(temp, dest)
        atomic_json(
            dest.with_suffix(dest.suffix + ".ready.json"),
            {
                "sha256": digest.hexdigest(),
                "recorded_at": datetime.fromtimestamp(source.stat().st_mtime)
                .astimezone()
                .isoformat(),
            },
        )
        print(digest.hexdigest())
        return 0
    with WorkerLock(cfg.data):
        if args.command == "backup":
            dest = args.destination.expanduser().resolve()
            if dest == cfg.data.resolve() or cfg.data.resolve() in dest.parents:
                raise ValueError("backup_must_be_outside_data")
            dest.mkdir(parents=True, exist_ok=False, mode=0o700)
            state = State(cfg.data / "state.sqlite3")
            with closing(sqlite3.connect(dest / "state.sqlite3")) as target, target:
                state.db.backup(target)
            state.close()
            for name in ["audio", "transcripts", "summaries"]:
                shutil.copytree(cfg.data / name, dest / name)
            shutil.copy2(args.config, dest / "config.toml")
            print(str(dest))
            return 0
        if args.command in {"retry", "resolve-missing"}:
            state = State(cfg.data / "state.sqlite3")
            matches = [r for r in state.rows() if r["id"].startswith(args.id)]
            if len(matches) != 1:
                raise ValueError("id_missing_or_ambiguous")
            row = matches[0]
            if row["stage"] in {"done", "local_done"}:
                raise ValueError("job_already_finished")
            if args.command == "resolve-missing":
                if row["stage"] != "publishing":
                    raise ValueError("not_an_uncertain_write")
                notion = NotionClient(cfg)
                if notion.find(row["id"]):
                    raise ValueError("page_exists_use_retry_to_reconcile")
                notion.reset_missing(row["id"])
                state.update(row["id"], stage="summarized")
            state.update(
                row["id"], attempts=0, next_attempt=0, error_code=None, blocked=0
            )
            state.close()
            print("再試行を予約しました。")
            return 0
        cfg.logs.mkdir(parents=True, exist_ok=True, mode=0o700)
        handler = RotatingFileHandler(
            cfg.logs / "worker.log", maxBytes=5_000_000, backupCount=4
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
        from .macos import enable_icloud_downloads

        try:
            before, after = enable_icloud_downloads()
        except OSError as e:
            logging.error("icloud_download_policy_failed errno=%s", e.errno)
            raise
        if after is not None:
            logging.info("icloud_materialization old=%s new=%s", before, after)
        p = Pipeline(cfg, LocalASR(cfg), CodexSummarizer(cfg), NotionClient(cfg))
        running = True

        def stop(*_):
            nonlocal running
            running = False
            cancel_active_child()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        if p.memory and args.command == "run":
            p.memory.start_feedback_poller()
        try:
            while running:
                with p.state.db:
                    p.state.db.execute(
                        "INSERT OR REPLACE INTO meta VALUES('heartbeat',?)",
                        (str(time.time()),),
                    )
                    p.state.db.execute(
                        "INSERT OR REPLACE INTO meta VALUES('worker_pid',?)",
                        (str(os.getpid()),),
                    )
                p.scan()
                p.tick()
                if args.command == "once":
                    break
                # Interruptible; restart scans recover missed sleep/FileProvider events.
                for _ in range(max(1, int(cfg.poll_seconds))):
                    if not running:
                        break
                    time.sleep(1)
        finally:
            if p.memory:
                p.memory.stop_feedback_poller()
            p.state.close()
    return 0


def memory_command(cfg, args):
    from .memory_store import MemoryStore
    from .minutes_bridge import MinutesBridge
    from .memory_worker import MemoryWorker
    from .notion_memory import NotionMemory

    if args.memory_command == "status" and not (cfg.data / "state.sqlite3").exists():
        print(
            json.dumps(
                {
                    "state_exists": False,
                    "automatic_memory_enabled": cfg.memory_enabled,
                    "collection_enabled": cfg.memory_collect_enabled,
                }
            )
        )
        return 0
    state = State(cfg.data / "state.sqlite3")
    try:
        store = MemoryStore(state.db, scope="normal")
        client = NotionClient(cfg)
        notion = NotionMemory(client, store)
        worker = MemoryWorker(
            cfg, state, MinutesBridge(cfg), CodexSummarizer(cfg), notion
        )
        if args.memory_command == "setup":
            if not cfg.cloud_enabled:
                raise ValueError("memory_setup_requires_cloud_authorization")
            if args.root_page_id:
                existing = store.mapping("bootstrap", "root")
                if existing and existing.get("id", "").replace(
                    "-", ""
                ) != args.root_page_id.replace("-", ""):
                    raise ValueError("memory_root_already_configured")
                root = client.request("GET", "pages/" + args.root_page_id)
                if root.get("in_trash") or root.get("archived"):
                    raise ValueError("memory_root_archived")
                store.map(
                    "bootstrap", "root", {"id": root["id"], "url": root.get("url")}
                )
            result = notion.bootstrap(cfg.memory_parent_page_id)
        elif args.memory_command == "ui":
            if not cfg.cloud_enabled:
                raise ValueError("memory_ui_requires_cloud_authorization")
            result = notion.install_ui()
        elif args.memory_command == "seed":
            selected = []
            for prefix in args.ids:
                matches = [
                    r
                    for r in state.rows()
                    if r["id"].startswith(prefix)
                    and r["stage"] == "done"
                    and r["visibility"] == "normal"
                ]
                if len(matches) != 1:
                    raise ValueError("seed_recording_missing_or_ambiguous")
                rid = matches[0]["id"]
                if not (cfg.data / "transcripts" / (rid + ".json")).is_file():
                    raise ValueError("seed_asr_missing")
                selected.append(rid)
            for rid in dict.fromkeys(selected):
                if (store.mapping("seed", rid) or {}).get("state") != "done":
                    store.map("seed", rid, {"state": "queued"})
            result = {
                "queued": len(set(selected)),
                "note": "常駐ワーカーが既存ASRを再利用して順番に処理します。",
            }
        elif args.memory_command == "evaluate":
            from .memory_evaluation import evaluate

            with WorkerLock(cfg.data):
                result = evaluate(cfg, store, worker.bridge, args.fixture)
            destination = args.output or cfg.data / "memory/evaluations" / (
                str(int(time.time())) + ".json"
            )
            atomic_json(destination, result)
            result = {**result, "report_path": str(destination), "activated": False}
        else:
            result = worker.status()
            result["setup"] = {
                k: (store.mapping("bootstrap", k) or {}).get("url")
                for k in ("root", "pending", "people", "terms")
            }
            result["ui"] = store.mapping("ui", "enabled")
            result["seed_jobs"] = [
                {"recording_id": r["local_key"], **json.loads(r["data"])}
                for r in state.db.execute(
                    "SELECT local_key,data FROM memory_mappings WHERE scope='normal' AND kind='seed'"
                )
            ]
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    finally:
        state.close()


def entry():
    try:
        return main()
    except Exception as e:
        # Error class only; raw exception text may contain input or credentials.
        print(
            "operation_failed:"
            + type(e).__name__
            + " — docs/operations.mdを確認してください。",
            file=sys.stderr,
        )
        return 1
