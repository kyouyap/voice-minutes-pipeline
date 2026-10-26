"""Minutes CLIの専用実行環境と公開契約を検証する。"""

import json
import sys

import pytest


def prepare_client(
    tmp_path,
    monkeypatch,
    *,
    process_status="done",
    file_value=None,
    version_suffix="",
    version_prefix="minutes 0.30.10-vmp.",
):
    """架空CLIで引数・環境と生成済みファイルを再現する。"""
    from voice_minutes.clients.minutes import MinutesClient
    from voice_minutes.models.settings import ConfigValues

    executable = tmp_path / "minutes"
    output = tmp_path / "data" / "meetings" / "result.md"
    output.parent.mkdir(parents=True)
    output.write_text("synthetic meeting")
    calls = tmp_path / "calls.jsonl"
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps(native_minutes()))
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"with open({str(calls)!r}, 'a') as f:\n"
        " f.write(json.dumps({'args':sys.argv[1:],'env':dict(os.environ),'cwd':os.getcwd()})+'\\n')\n"
        f"if sys.argv[1] == '--version': print({version_prefix!r}+'a'*64+{version_suffix!r})\n"
        f"elif sys.argv[1] == 'process': print({json.dumps({'status': process_status, 'file': str(output) if file_value is None else file_value})!r})\n"
        f"elif sys.argv[1] == 'get': print(open({str(snapshot)!r}).read())\n"
    )
    executable.chmod(0o700)
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-do-not-inherit")
    monkeypatch.setenv("UNRELATED_SECRET", "synthetic-do-not-inherit")
    cfg = ConfigValues(
        tmp_path / "inbox",
        tmp_path / "data",
        tmp_path / "logs",
        minutes_bin=str(executable),
        resource_guard_enabled=False,
    )
    return MinutesClient(cfg), cfg, calls, output, snapshot


def native_minutes():
    """native getと同じ外形の架空会話を返す。"""
    return {
        "path": "/synthetic/result.md",
        "frontmatter": {
            "title": "架空の会議",
            "type": "meeting",
            "date": "2026-10-26T12:00:00+09:00",
            "duration": "1m",
            "source": "synthetic.wav",
            "status": "complete",
            "category": "打ち合わせ",
            "speaker_map": [],
        },
        "body": "## Summary\n\n架空の予定を相談。\n\n## Edited Transcript\n\n### 予定\n- SPEAKER_00: 明日相談します。\n\n## Transcript\n\n[SPEAKER_00 00:00] 明日相談します。\n",
        "raw_markdown": "synthetic native markdown",
        "overlay_applied": False,
        "overlay_source_sha256": None,
    }


def test_process_uses_stdout_path_and_isolated_environment(tmp_path, monkeypatch):
    """Given 架空CLI、When process/get、Then stdout保存先と専用環境を使う。"""
    client, cfg, calls, output, _ = prepare_client(tmp_path, monkeypatch)
    audio = tmp_path / "audio.wav"
    audio.touch()
    assert client.process(audio) == output
    assert client.get(output)["frontmatter"]["status"] == "complete"
    invocations = [json.loads(line) for line in calls.read_text().splitlines()]
    assert invocations[1]["args"] == [
        "process",
        str(audio),
        "--content-type",
        "meeting",
        "--language",
        "ja",
        "--template",
        "meeting-record",
    ]
    assert invocations[2]["args"] == ["get", str(output), "--json"]
    for invocation in invocations:
        assert "OPENAI_API_KEY" not in invocation["env"]
        assert "UNRELATED_SECRET" not in invocation["env"]
        assert invocation["env"]["CODEX_HOME"] == str(cfg.data / "codex")
        assert invocation["cwd"] == str(cfg.data / "codex/work")
    import tomllib

    config = tomllib.loads((cfg.data / "minutes/config.toml").read_text())
    assert config["summarization"]["engine"] == "agent"
    assert config["summarization"]["agent_timeout_secs"] == 1800
    assert config["diarization"]["engine"] == "pyannote-rs"
    assert (
        "MEETING_RECORD_V1"
        in (cfg.data / "codex/work/.minutes/templates/meeting-record.md").read_text()
    )


@pytest.mark.parametrize(
    "status,file", [("failed", None), ("done", ""), ("done", "/outside/result.md")]
)
def test_process_rejects_unsuccessful_or_unsafe_output(
    tmp_path, monkeypatch, status, file
):
    """Given 不成功または不正パス、When process、Then 公開用結果を返さない。"""
    from voice_minutes.models.job import Retryable

    client, *_ = prepare_client(
        tmp_path, monkeypatch, process_status=status, file_value=file
    )
    with pytest.raises(Retryable):
        client.process(tmp_path / "audio.wav")


@pytest.mark.parametrize(
    "credentials", [{"auth_mode": "apikey"}, {"OPENAI_API_KEY": "synthetic"}]
)
def test_api_key_authentication_is_rejected(tmp_path, monkeypatch, credentials):
    """Given API認証、When process、Then 起動前に拒否する。"""
    from voice_minutes.models.job import Permanent

    client, cfg, calls, *_ = prepare_client(tmp_path, monkeypatch)
    (cfg.data / "codex").mkdir()
    (cfg.data / "codex/auth.json").write_text(json.dumps(credentials))
    with pytest.raises(Permanent, match="codex_chatgpt_login_required"):
        client.process(tmp_path / "audio.wav")
    assert not calls.exists()


def test_existing_native_model_selection_is_preserved(tmp_path, monkeypatch):
    """Given 既存モデルとvoice設定、When 専用設定準備、Then 選択を保持する。"""
    import tomllib

    client, cfg, *_ = prepare_client(tmp_path, monkeypatch)
    config_path = cfg.data / "minutes-config.toml"
    config_path.write_text(
        '[transcription]\nmodel="large-v3-turbo"\nmodel_path="/synthetic/models"\n[voice]\nenabled=false\n'
    )
    cfg.minutes_config_text = config_path.read_text()
    client.process(tmp_path / "audio.wav")
    config = tomllib.loads((cfg.data / "minutes/config.toml").read_text())
    assert config["transcription"]["model"] == "large-v3-turbo"
    assert config["transcription"]["model_path"] == "/synthetic/models"
    assert config["voice"]["enabled"] is False


def test_settings_loads_native_config_once_at_entry(tmp_path, monkeypatch):
    """Given 読込後にnative設定変更、When Client準備、Then 確定済みの値を使う。"""
    import tomllib
    from voice_minutes.config.settings import Config

    client, cfg, *_ = prepare_client(tmp_path, monkeypatch)
    native = cfg.data / "minutes-config.toml"
    native.write_text(
        '[transcription]\nmodel="selected-model"\nmodel_path="/synthetic/selected"\n'
    )
    config = tmp_path / "config.toml"
    config.write_text(
        f"[paths]\ninbox={json.dumps(str(cfg.inbox))}\ndata={json.dumps(str(cfg.data))}\nlogs={json.dumps(str(cfg.logs))}\n[processing]\nminutes_bin={json.dumps(cfg.minutes_bin)}\nresource_guard_enabled=false\n"
    )
    settings = Config.load(config)
    native.write_text('[transcription]\nmodel="changed-after-entry"\n')
    from voice_minutes.clients.minutes import MinutesClient

    MinutesClient(settings).process(tmp_path / "audio.wav")
    assert (
        tomllib.loads((cfg.data / "minutes/config.toml").read_text())["transcription"][
            "model"
        ]
        == "selected-model"
    )


@pytest.mark.parametrize("invalid", [0, -1, float("inf"), float("nan")])
def test_settings_rejects_unbounded_timeouts(tmp_path, invalid):
    """Given 無効な時間上限、When 設定値確定、Then 実行前に拒否する。"""
    from voice_minutes.models.settings import ConfigValues

    with pytest.raises(ValueError, match="invalid_minutes_timeout"):
        ConfigValues(tmp_path, tmp_path, tmp_path, minutes_timeout_seconds=invalid)


def test_api_authentication_is_rechecked_for_reused_client(tmp_path, monkeypatch):
    """Given 途中でAPI認証へ変更、When 同Clientで再実行、Then 拒否する。"""
    from voice_minutes.models.job import Permanent

    client, cfg, *_ = prepare_client(tmp_path, monkeypatch)
    client.process(tmp_path / "audio.wav")
    (cfg.data / "codex/auth.json").write_text(json.dumps({"auth_mode": "api_key"}))
    with pytest.raises(Permanent):
        client.process(tmp_path / "audio.wav")


def test_native_version_can_include_release_url(tmp_path, monkeypatch):
    """Given identity後にrelease URL、When version確認、Then 最初の行で判定する。"""
    client, _, _, output, _ = prepare_client(
        tmp_path,
        monkeypatch,
        version_suffix="\nhttps://github.com/silverstein/minutes/releases/tag/v0.30.10",
    )
    assert client.process(tmp_path / "audio.wav") == output


@pytest.mark.parametrize(
    "prefix",
    ["minutes 0.30.10", "minutes 0.30.11-vmp.", "unexpected\nminutes 0.30.10-vmp."],
)
def test_native_version_rejects_wrong_first_line(tmp_path, monkeypatch, prefix):
    """Given 不正な先頭行、When identity確認、Then 実行を拒否する。"""
    from voice_minutes.models.job import Permanent

    client, *_ = prepare_client(tmp_path, monkeypatch, version_prefix=prefix)
    with pytest.raises(Permanent, match="minutes_patched_binary_required"):
        client.process(tmp_path / "audio.wav")


def test_codex_and_native_state_directories_are_private(tmp_path, monkeypatch):
    """Given 専用領域未作成、When 実行準備、Then 親も所有者限定にする。"""
    client, cfg, *_ = prepare_client(tmp_path, monkeypatch)
    client.process(tmp_path / "audio.wav")
    for directory in (
        cfg.data,
        cfg.data / "codex",
        cfg.data / "codex/work",
        cfg.data / "meetings",
        cfg.data / "minutes",
    ):
        assert directory.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize(
    "native_config",
    [
        '[transcription]\n  model = "selected-model"\n  model_path = "/synthetic/models"\n',
        '  ["transcription"] # quoted table\n  "model" = "selected-model"\n  \'model_path\' = "/synthetic/models"\n',
        'transcription.model = "selected-model"\ntranscription.model_path = "/synthetic/models"\n',
        'transcription = {model = "selected-model", model_path = "/synthetic/models"}\n',
        '[transcription]\nmodel = """selected-model"""\nmodel_path = \'/synthetic/models\'\n',
    ],
)
def test_legal_native_toml_preserves_selected_model(
    tmp_path, monkeypatch, native_config
):
    """Given 合法なTOML表記、When 必須設定更新、Then モデル値と構文を保持する。"""
    import tomllib

    client, cfg, *_ = prepare_client(tmp_path, monkeypatch)
    cfg.minutes_config_text = native_config + "\n[voice]\nenabled=false\n"
    client.process(tmp_path / "audio.wav")
    result = tomllib.loads((cfg.data / "minutes/config.toml").read_text())
    assert result["transcription"]["model"] == "selected-model"
    assert result["transcription"]["model_path"] == "/synthetic/models"
    assert result["summarization"]["engine"] == "agent"
    assert result["voice"]["enabled"] is False


def test_native_source_configuration_is_not_overwritten(tmp_path, monkeypatch):
    """Given 利用者のnative設定、When 生成用設定を準備、Then 元ファイルを保持する。"""
    client, cfg, calls, *_ = prepare_client(tmp_path, monkeypatch)
    source = cfg.data / "minutes-config.toml"
    original = (
        '[transcription]\n  model="selected-model"\n  model_path="/synthetic/models"\n'
    )
    source.write_text(original)
    cfg.minutes_config_text = original
    client.process(tmp_path / "audio.wav")
    assert source.read_text() == original
    for invocation in map(json.loads, calls.read_text().splitlines()):
        assert invocation["env"]["MINUTES_CONFIG_PATH"] == str(
            cfg.data / "minutes/config.toml"
        )


def test_environment_is_captured_once_at_entry_for_process_and_healthcheck(
    tmp_path, monkeypatch
):
    """Given 読込後に環境変更 / When Minutesと導入確認 / Then 起動時の安全値だけを使う。"""
    import subprocess
    from unittest.mock import patch
    from voice_minutes.config.settings import Config
    from voice_minutes.clients.minutes import MinutesClient
    from voice_minutes.clients.maintenance import check

    _, cfg, calls, *_ = prepare_client(tmp_path, monkeypatch)
    original_home = str(tmp_path / "captured-home")
    monkeypatch.setenv("HOME", original_home)
    monkeypatch.setenv("PATH", "/captured/bin")
    monkeypatch.setenv("LANG", "ja_JP.UTF-8")
    config = tmp_path / "config.toml"
    config.write_text(
        f"[paths]\ninbox={json.dumps(str(cfg.inbox))}\ndata={json.dumps(str(cfg.data))}\nlogs={json.dumps(str(cfg.logs))}\n[processing]\nminutes_bin={json.dumps(cfg.minutes_bin)}\nresource_guard_enabled=false\n"
    )
    settings = Config.load(config)
    monkeypatch.setenv("HOME", str(tmp_path / "changed-home"))
    monkeypatch.setenv("PATH", "/changed/bin")
    monkeypatch.setenv("LANG", "C")
    MinutesClient(settings).process(tmp_path / "audio.wav")
    invocations = [json.loads(line) for line in calls.read_text().splitlines()]
    for invocation in invocations:
        assert invocation["env"]["HOME"] == original_home
        assert invocation["env"]["PATH"] == "/captured/bin"
        assert invocation["env"]["LANG"] == "ja_JP.UTF-8"
        assert "OPENAI_API_KEY" not in invocation["env"]
        assert "UNRELATED_SECRET" not in invocation["env"]
    with (
        patch(
            "voice_minutes.clients.maintenance.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, "ChatGPT", ""),
        ) as run,
        patch(
            "voice_minutes.clients.maintenance.NotionClient.token",
            return_value="synthetic",
        ),
        patch(
            "voice_minutes.clients.maintenance.shutil.which", return_value="binary"
        ) as which,
    ):
        check(settings)
    environment = run.call_args.kwargs["env"]
    assert environment["HOME"] == original_home
    assert environment["PATH"] == "/captured/bin"
    assert environment["LANG"] == "ja_JP.UTF-8"
    assert "OPENAI_API_KEY" not in environment
    assert "UNRELATED_SECRET" not in environment
    assert all(call.kwargs["path"] == "/captured/bin" for call in which.call_args_list)
