"""架空native成果物の表示と公開境界を検証する。"""

import copy
import json
from datetime import datetime

import pytest

from tests.voice_minutes.clients.test_minutes_client import native_minutes
from tests.voice_minutes.components.test_publishing import FakeNotion
from voice_minutes.models.minutes import ArtifactRef
from voice_minutes.models.recording import Recording
from voice_minutes.models.settings import ConfigValues


def publication(tmp_path, monkeypatch, value=None):
    """実Componentを架空のHTTP境界と一時成果物へ接続する。"""
    from voice_minutes.components.notion_publishing import NotionPublishing

    cfg = ConfigValues(
        tmp_path / "inbox", tmp_path / "data", tmp_path / "logs", data_source_id="ds"
    )
    cfg.data.mkdir(exist_ok=True)
    path = cfg.data / "native.json"
    path.write_text(json.dumps(value or display_minutes(), ensure_ascii=False))
    recording = Recording(
        "job",
        tmp_path / "audio.wav",
        datetime.fromisoformat("2026-10-24T18:00:00+09:00"),
    )
    component = NotionPublishing(cfg)
    fake = FakeNotion()
    component.client._token = "synthetic"
    component.client.opener = fake
    monkeypatch.setattr("voice_minutes.clients.notion.time.sleep", lambda _: None)
    return component, recording, ArtifactRef("job", path, "minutes"), fake


def display_minutes():
    """3段応答と後戻りを含むnative形式の架空入力。"""
    value = native_minutes()
    value["frontmatter"].update(
        attendees=["SPEAKER_0", "SPEAKER_1"],
        speaker_map=[
            {
                "speaker_label": "SPEAKER_0",
                "name": "佐藤",
                "confidence": "high",
                "source": "llm",
            }
        ],
    )
    value["body"] = """## Summary
架空の概要。
- 要点です。

## Decisions
- [x] 条件付きで進める。

## Action Items
- [ ] SPEAKER_0: 田中さんへ聞きます（明日）。

## Open Questions
- 金額は未決。

## Edited Transcript
### 予定
- SPEAKER_0: 田中さんへ聞きます。
  - SPEAKER_1: 10個なら可能です。
    - SPEAKER_0: 11個は不可です。
- 話者不明: ［聞き取り不明］
### 別の話題
- SPEAKER_1: 別の話題です。
### 予定へ戻る
- SPEAKER_0: 元の件は未決です。

## Uncertainties
- 金額は聞き取り不明。

## Transcript
[SPEAKER_0 00:00] 非公開の生の本文
[SPEAKER_1 00:01] 非公開の応答
"""
    return value


def test_native_preserves_order_body_hierarchy_and_summary(tmp_path, monkeypatch):
    """Given 3段と後戻り、When 公開、Then 本文順序・階層・各節と属性を保つ。"""
    component, recording, artifact, fake = publication(tmp_path, monkeypatch)
    result = component.publish(recording, artifact)
    assert result.status == "complete"
    texts = fake.text(result.page_id)
    assert (
        texts.index("佐藤: 田中さんへ聞きます。")
        < texts.index("話者1: 10個なら可能です。")
        < texts.index("佐藤: 11個は不可です。")
    )
    assert texts.index("話者1: 別の話題です。") < texts.index(
        "佐藤: 元の件は未決です。"
    )
    assert "話者不明: ［聞き取り不明］" in texts
    first = next(
        n
        for n in fake.blocks.values()
        if n[n["type"]]["rich_text"][0]["text"]["content"]
        == "佐藤: 田中さんへ聞きます。"
    )
    assert len(fake.children[first["id"]]) == 1
    assert len(fake.children[fake.children[first["id"]][0]]) == 1
    assert {"概要", "決定事項", "ToDo", "未決事項", "不確実な情報"}.issubset(texts)
    assert fake.pages[0]["properties"]["カテゴリ"] == {
        "multi_select": [{"name": "打ち合わせ"}]
    }
    assert "非公開" not in "\n".join(texts)


def test_speaker_map_does_not_replace_names_inside_utterances(tmp_path, monkeypatch):
    """Given 名前対応、When 表示、Then 話者位置だけ変更し他者への言及を維持する。"""
    value = display_minutes()
    original = copy.deepcopy(value)
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    assert component.publish(recording, artifact).status == "complete"
    text = "\n".join(fake.text("page-1"))
    assert "佐藤: 田中さんへ聞きます。" in text
    assert "佐藤: 田中さんへ聞きます（明日）。" in text
    assert fake.pages[0]["properties"]["参加者"]["multi_select"] == [
        {"name": "佐藤"},
        {"name": "話者1"},
    ]
    assert all(
        hidden not in text
        for hidden in ("SPEAKER_", "confidence", "high", "00:00", "推定")
    )
    assert json.loads(artifact.path.read_text()) == original


def test_collapsed_diarization_disables_names_in_all_identity_positions(
    tmp_path, monkeypatch
):
    """Given 話者分離崩壊、When 公開、Then 本文・担当者・参加者を話者不明にする。"""
    value = display_minutes()
    value["frontmatter"]["processing_warnings"] = [
        {"step": "attribution", "reason": "diarization_collapsed"}
    ]
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    assert component.publish(recording, artifact).status == "complete"
    assert "話者不明: 田中さんへ聞きます。" in fake.text("page-1")
    assert "佐藤" not in "\n".join(fake.text("page-1"))
    assert fake.pages[0]["properties"]["参加者"]["multi_select"] == [
        {"name": "話者不明"}
    ]


@pytest.mark.parametrize(
    "extra",
    [
        "\n```\n本文\n```\n",
        "\n> 引用\n",
        "\n- ### 一覧内の見出し\n",
        "\n- SPEAKER_0: 一\n  - SPEAKER_0: 二\n    - SPEAKER_0: 三\n      - SPEAKER_0: 四\n",
    ],
)
def test_unsupported_or_deep_markdown_waits_before_any_remote_write(
    tmp_path, monkeypatch, extra
):
    """Given 保持できない構文、When 表示変換、Then 外部書込前に保留する。"""
    value = display_minutes()
    value["body"] = value["body"].replace("## Transcript", extra + "\n## Transcript")
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    assert component.publish(recording, artifact).status == "waiting"
    assert fake.requests == []


def test_native_large_japanese_and_hundreds_of_nested_blocks(tmp_path, monkeypatch):
    """Given 長文と100超階層block、When FakeNotion保存、Then 分割・全読戻しで保持する。"""
    value = display_minutes()
    items = "".join(
        f"- SPEAKER_0: 項目{i:03}。"
        + "あ" * 2100
        + "\n  - SPEAKER_1: 応答です。\n    - SPEAKER_0: 再応答です。\n"
        for i in range(110)
    )
    value["body"] = value["body"].replace("- SPEAKER_0: 田中さんへ聞きます。", items)
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    result = component.publish(recording, artifact)
    assert result.status == "complete"
    text = "\n".join(fake.text(result.page_id))
    assert text.count("項目000。") == text.count("項目109。") == 1
    assert text.count("あ") == 2100 * 110
    assert any(cursor > 0 for cursor in fake.read_cursors)
    assert len(fake.pages) == 1


def test_property_change_is_detected_without_overwrite(tmp_path, monkeypatch):
    """Given 保存後の属性編集、When 再開、Then 完了扱いも上書きもしない。"""
    component, recording, artifact, fake = publication(tmp_path, monkeypatch)
    assert component.publish(recording, artifact).status == "complete"
    fake.pages[0]["properties"]["カテゴリ"] = {"multi_select": [{"name": "家族"}]}
    assert component.publish(recording, artifact, resume=True).status == "blocked"
    assert fake.pages[0]["properties"]["カテゴリ"]["multi_select"][0]["name"] == "家族"


def test_missing_or_changed_native_artifact_never_recreates_page(tmp_path, monkeypatch):
    """Given 投稿開始済み成果物、When 欠落・変更、Then 再生成・別page作成をしない。"""
    component, recording, artifact, fake = publication(tmp_path, monkeypatch)
    fake.fail_after_append = True
    assert component.publish(recording, artifact).status == "reconcile"
    original = artifact.path.read_text()
    artifact.path.unlink()
    assert component.publish(recording, artifact, resume=True).status == "blocked"
    artifact.path.write_text(original.replace("架空の概要", "変更した概要"))
    assert (
        component.publish(recording, artifact, resume=True).error_code
        == "notion_manifest_changed"
    )
    assert len(fake.pages) == 1
    assert fake.append_count == 1


def test_todo_assignee_suffix_uses_same_display_name(tmp_path, monkeypatch):
    """Given nativeの担当者suffix、When 表示、Then 発言本文中の言及を保ち担当だけ対応する。"""
    value = display_minutes()
    value["body"] = value["body"].replace(
        "SPEAKER_0: 田中さんへ聞きます（明日）。",
        "田中さんへSPEAKER_0の案を聞く（担当: SPEAKER_0 / 明日）",
    )
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    assert component.publish(recording, artifact).status == "complete"
    assert "田中さんへSPEAKER_0の案を聞く（担当: 佐藤 / 明日）" in fake.text("page-1")


def test_rate_limit_delay_is_returned_to_service(tmp_path, monkeypatch):
    """Given HTTP429、When 公開結果へ変換、Then 既存Retry-Afterを保つ。"""
    component, recording, artifact, fake = publication(tmp_path, monkeypatch)
    fake.rate_limit = True
    result = component.publish(recording, artifact)
    assert result.status == "waiting"
    assert result.retry_after_seconds == 12


def test_deleted_remote_recording_date_returns_blocked_result(tmp_path, monkeypatch):
    """Given Notion日時がnull、When 再開照合、Then 例外でなく不一致を返す。"""
    component, recording, artifact, fake = publication(tmp_path, monkeypatch)
    assert component.publish(recording, artifact).status == "complete"
    fake.pages[0]["properties"]["録音日時"] = {"date": None}
    writes_before = sum(
        method in {"POST", "PATCH"} and not path.endswith("/query")
        for method, path, _ in fake.requests
    )
    result = component.publish(recording, artifact, resume=True)
    assert result.status == "blocked"
    assert result.error_code == "notion_properties_mismatch"
    assert fake.pages[0]["properties"]["録音日時"] == {"date": None}
    assert (
        sum(
            method in {"POST", "PATCH"} and not path.endswith("/query")
            for method, path, _ in fake.requests
        )
        == writes_before
    )


def test_raw_transcript_h2_never_restarts_publication(tmp_path, monkeypatch):
    """Given raw本文にh2、When 公開、Then raw開始から末尾まで送信しない。"""
    value = display_minutes()
    value["body"] += (
        "\n## Internal Metadata\nconfidence: synthetic-private\n### Hidden Detail\nraw-private-tail\n"
    )
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    original = artifact.path.read_text()
    result = component.publish(recording, artifact)
    assert result.status == "complete"
    visible = "\n".join(fake.text(result.page_id))
    assert "佐藤: 元の件は未決です。" in visible
    assert "金額は聞き取り不明。" in visible
    for hidden in (
        "非公開の生の本文",
        "Internal Metadata",
        "synthetic-private",
        "Hidden Detail",
        "raw-private-tail",
    ):
        assert hidden not in visible
        assert hidden not in json.dumps(fake.requests, ensure_ascii=False)
    assert artifact.path.read_text() == original


@pytest.mark.parametrize(
    "footer",
    [
        "> Agent input coverage: complete. 2/2 source chunks; 16001 transcript bytes and 0 user-note bytes. All source chunks were processed in 3 model calls. Delivery coverage does not guarantee factual completeness; verify important claims against the transcript.",
        "> Agent input coverage: complete. 2/2 source chunks;\n> 16001 transcript bytes and 0 user-note bytes.\n> All source chunks were processed in 3 model calls. Delivery coverage does not guarantee factual completeness; verify important claims against the transcript.",
    ],
)
@pytest.mark.parametrize("uncertainties", [True, False])
def test_native_coverage_footer_is_internal_metadata(
    tmp_path, monkeypatch, footer, uncertainties
):
    """Given source省略と標準coverage末尾 / When 公開 / Then 注記だけを内部保持し本文を保存する。"""
    value = display_minutes()
    assert "source" not in value["frontmatter"]
    if not uncertainties:
        value["body"] = value["body"].replace(
            "## Uncertainties\n- 金額は聞き取り不明。\n", ""
        )
    value["body"] = value["body"].replace("## Transcript", footer + "\n\n## Transcript")
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    before = artifact.path.read_bytes()
    result = component.publish(recording, artifact)
    assert result.status == "complete"
    text = "\n".join(fake.text(result.page_id))
    assert "佐藤: 元の件は未決です。" in text
    assert "Agent input coverage" not in text
    assert artifact.path.read_bytes() == before


@pytest.mark.parametrize(
    "quote",
    [
        "> Agent input coverage: complete.",
        "> Agent input coverage: complete. 2/2 source chunks; 16001 transcript bytes and 0 user-note bytes. 発言の本文です。",
        "> 一般の引用です。",
    ],
)
def test_coverage_phrase_does_not_hide_substantive_quotes(tmp_path, monkeypatch, quote):
    """Given 標準footerでない引用 / When 公開 / Then 発言を黙って削除せず保留する。"""
    value = display_minutes()
    value["body"] = value["body"].replace("## Transcript", quote + "\n\n## Transcript")
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    assert component.publish(recording, artifact).status == "waiting"
    assert not fake.requests


def test_coverage_quote_outside_trailing_position_is_not_hidden(tmp_path, monkeypatch):
    """Given 標準形でも途中の引用 / When 公開 / Then 発言の可能性を残して保留する。"""
    footer = "> Agent input coverage: complete. 2/2 source chunks; 16001 transcript bytes and 0 user-note bytes. All source chunks were processed in 3 model calls. Delivery coverage does not guarantee factual completeness; verify important claims against the transcript."
    value = display_minutes()
    value["body"] = value["body"].replace("## Decisions", footer + "\n\n## Decisions")
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    assert component.publish(recording, artifact).status == "waiting"
    assert not fake.requests


def test_spoken_coverage_phrase_remains_in_transcript(tmp_path, monkeypatch):
    """Given 発言中のcoverage語句 / When 公開 / Then 技術注記と混同せず発言を残す。"""
    value = display_minutes()
    value["body"] = value["body"].replace(
        "元の件は未決です。", "Agent input coverage: complete. と表示されました。"
    )
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    assert component.publish(recording, artifact).status == "complete"
    assert "佐藤: Agent input coverage: complete. と表示されました。" in fake.text(
        "page-1"
    )


def test_whole_named_publication_keeps_names_bold_order_and_private_snapshot(
    tmp_path, monkeypatch
):
    """Given 新形式と矛盾する旧対応 / When 公開と再開 / Then 名前・階層・同一ページを保つ。"""
    from tests.voice_minutes.components.test_minutes_processing import (
        whole_named_minutes,
    )

    value = whole_named_minutes()
    value["frontmatter"].update(
        attendees=["旧確認名"],
        speaker_map=[{"speaker_label": "架空担当", "name": "別の旧確認名"}],
        processing_warnings=[
            {"step": "attribution", "reason": "diarization_collapsed"}
        ],
        status="degraded",
    )
    original = copy.deepcopy(value)
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    fake.fail_after_append = True
    assert component.publish(recording, artifact).status == "reconcile"
    assert component.publish(recording, artifact, resume=True).status == "complete"
    assert len(fake.pages) == 1
    text = fake.text("page-1")
    assert text == [
        "決定事項",
        "延期する。",
        "TODO",
        "架空担当: 試験する（期限: 未定）",
        "議事メモ",
        "公開日",
        "架空担当: 延期しましょう。",
        "同僚: 了解です。",
        "架空担当: 試験します。",
    ]
    assert fake.pages[0]["properties"]["参加者"]["multi_select"] == [
        {"name": "架空担当"},
        {"name": "同僚"},
    ]
    utterances = [
        n
        for n in fake.blocks.values()
        if n[n["type"]]["rich_text"]
        and n[n["type"]]["rich_text"][0]["text"]["content"] in {"架空担当", "同僚"}
    ]
    assert len(utterances) == 3
    assert all(n[n["type"]]["rich_text"][0]["annotations"]["bold"] for n in utterances)
    first = utterances[0]
    assert len(fake.children[first["id"]]) == 1
    assert len(fake.children[fake.children[first["id"]][0]]) == 1
    assert json.loads(artifact.path.read_text()) == original


def test_whole_named_empty_decisions_and_todos_have_absence_text(tmp_path, monkeypatch):
    """Given 該当事項なし / When 表示 / Then 各欄の不在とTODOなしを表示する。"""
    from tests.voice_minutes.components.test_minutes_processing import (
        whole_named_minutes,
    )

    value = whole_named_minutes()
    value["body"] = (
        value["body"]
        .replace("## Decisions\n- 延期する。\n", "")
        .replace("## Action Items\n- [ ] 架空担当: 試験する（期限: 未定）\n", "")
    )
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    assert component.publish(recording, artifact).status == "complete"
    assert fake.text("page-1").count("文字起こし上、明示された事項なし") == 2
    assert not fake.pages[0]["properties"]["ToDo有無"]["checkbox"]


def test_whole_named_native_coverage_footer_stays_private(tmp_path, monkeypatch):
    """Given nativeの全文一括coverage末尾 / When 保存と表示 / Then 議事メモを受け入れ注記は公開しない。"""
    from tests.voice_minutes.components.test_minutes_processing import (
        whole_named_minutes,
    )

    value = whole_named_minutes()
    footer = "> Agent input coverage: complete. 1/1 source chunks; 1024 transcript bytes and 0 user-note bytes. Whole input delivered in one model call; factual completeness is not guaranteed."
    value["body"] = value["body"].replace("## Transcript", footer + "\n\n## Transcript")
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    original = artifact.path.read_bytes()
    assert component.publish(recording, artifact).status == "complete"
    assert "Agent input coverage" not in "\n".join(fake.text("page-1"))
    assert artifact.path.read_bytes() == original


def test_whole_named_native_decisions_are_bullets_and_todos_are_checkboxes(
    tmp_path, monkeypatch
):
    """Given nativeの決定チェック表記 / When 公開 / Then 決定は箇条書きでTODOだけチェックにする。"""
    from tests.voice_minutes.components.test_minutes_processing import (
        whole_named_minutes,
    )

    value = whole_named_minutes()
    value["body"] = value["body"].replace("- 延期する。", "- [x] 延期する。")
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    assert component.publish(recording, artifact).status == "complete"
    decision = next(
        n
        for n in fake.blocks.values()
        if "".join(span["text"]["content"] for span in n[n["type"]]["rich_text"])
        == "延期する。"
    )
    assert decision["type"] == "bulleted_list_item"
    assert "checked" not in decision["bulleted_list_item"]
    todos = [n for n in fake.blocks.values() if n["type"] == "to_do"]
    assert len(todos) == 1
    assert not todos[0]["to_do"]["checked"]


@pytest.mark.parametrize(
    "task,expected",
    [
        ("試験する", "架空担当: 試験する（期限: 未定）"),
        ("試験する（期限: 11月2日）", "架空担当: 試験する（期限: 11月2日）"),
        ("試験する（期限: 未定）", "架空担当: 試験する（期限: 未定）"),
    ],
)
def test_whole_named_todo_deadline_is_explicit_without_inventing_date(
    tmp_path, monkeypatch, task, expected
):
    """Given nativeが許容するTODO / When 公開 / Then 期限欠落だけ未定とし明示期限を保持する。"""
    from tests.voice_minutes.components.test_minutes_processing import (
        whole_named_minutes,
    )

    value = whole_named_minutes()
    value["body"] = value["body"].replace("試験する（期限: 未定）", task)
    component, recording, artifact, fake = publication(tmp_path, monkeypatch, value)
    original = artifact.path.read_bytes()
    assert component.publish(recording, artifact).status == "complete"
    todos = [n for n in fake.blocks.values() if n["type"] == "to_do"]
    assert len(todos) == 1
    assert (
        "".join(span["text"]["content"] for span in todos[0]["to_do"]["rich_text"])
        == expected
    )
    assert artifact.path.read_bytes() == original
