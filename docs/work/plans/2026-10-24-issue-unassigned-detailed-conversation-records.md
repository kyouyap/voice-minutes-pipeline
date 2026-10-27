# Detailed Conversation Records Implementation Plan

状態: **生成方式・話者ルールは置き換え済み**。現行の[アーキテクチャ](../../project/architecture.md)と[業務フロー](../../project/business_flow.md)を優先する。旧成果物の読取り・公開再開に必要な契約は互換処理として保持する。以下は当時の作業記録。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 全カテゴリで詳細な会話を残し、人間が読みやすいまとめと会話本文をNotionへ安全に保存する。

**Architecture:** 既存の取り込み・ASRを維持し、新形式の詳細記録とカテゴリ別まとめを別契約で生成する。詳細はプログラムで原文順に連結し、原文参照は内部だけへ保持する。Notionは不変の発行マニフェストに基づいて段階的に保存・照合し、旧形式は従来の経路で扱う。

**Tech Stack:** Python 3.11+、jsonschema、unittest、既存Codex CLI/ChatGPT認証、Notion REST API、SQLite。

**Spec:** `docs/superpowers/specs/2026-10-24-detailed-conversation-records-design.md` と同 `2026-10-24-detailed-conversation-records-output-examples.md`。2026-10-24のユーザーの「OK、それで修正実装を行ってください」により承認済み。

## Global Constraints

- 全カテゴリで、質問・応答・理由・反論・具体例・留保・条件・数値・未決の状態を保持する。
- 人間が読む本文に時刻・ID・根拠番号・技術的な照合説明を表示しない。会話中の日時・期限・所要時間は保持する。
- 詳細本文を再要約しない。話者・決定・ToDo・絶対日付を推測しない。
- 原文ID・根拠参照・確認できた時刻は内部のみ。参照不正・欠落は完成扱いにしない。
- 完成済みの旧形式、旧形式で投稿待ち・成否不明のジョブ、過去のNotionページを自動変換しない。
- `local-only`、認証分離、ツール無効、Keychain、内容をログへ出さない境界を維持する。
- 書き込み開始済みで成否不明のNotion操作を盲目的に再送しない。
- 機密でない評価会話を実Codexで評価する。評価会話を実Notionへ投稿しない。

## Review Focus

- セグメント原文がASR全文と不一致、または時刻がない場合も、原文の欠落と時刻の推測がないこと（Task 1）。
- 大きな単一発言、途中の話題再訪、分割境界の否定・回答を欠落・重複させないこと（Task 2）。
- 読者向け本文へ原文参照や録音時刻が漏れず、発言中の「12日」「1時間」は残ること（Task 3）。
- 追記成功後の応答断、送信意図保存直後の停止、同一発言の繰り返し、Notionのページネーション（Task 4）。
- 新形式のページが存在しても詳細未保存ならdoneにせず、旧形式の投稿成否照合とprivateを維持すること（Task 5）。

## File Structure / Interfaces

- `voice_minutes/records.py`: 原文単位、参照検証、詳細生成とまとめの組み立て。`source_units(transcript: dict) -> list[dict]`、`validate_record(record: dict) -> None`、`RecordBuilder(cfg, generate).__call__(transcript: dict) -> dict`。
- `voice_minutes/prompts.py`: 詳細・まとめ・概要統合に使う日本語指示。実行時に参照元スキルを読む依存は作らない。
- `voice_minutes/record-part.schema.json`: 詳細生成の `sections[{topic,category,entries[{source_ids,speaker,text,reply_to}]}]` と `excluded[{source_ids,reason}]` の厳格契約。
- `voice_minutes/record-summary.schema.json`: `title,overview,overview_refs,category,participants,highlights[{kind,text,entry_ids}],decisions[{text,entry_ids}],todos[{task,assignee,due,entry_ids}],open_questions[{text,entry_ids}],uncertainties[{text,entry_ids}]` の厳格契約。
- 新形式の完成JSON: `{version:2,summary,sections,sources,excluded,provenance}`。詳細の発言IDは組み立て時に全録音内で採番する。入力の `reply_to` は前の原文IDを指し、完成JSONでは発言IDに解決する。
- `voice_minutes/rendering.py`: `record_blocks(record: dict) -> list[dict]`。カテゴリ別まとめと最大3段のNotionブロックを構築する。内部参照を表示しない。
- `voice_minutes/publishing.py`: `publish_record(client, job_id: str, recorded_at: str, record: dict, *, resume: bool) -> dict`。既存NotionClientの `request/find` と `cfg` を利用し、マニフェスト・段階的な送信・読み返しを所有する。
- `voice_minutes/integrations.py`: 既存ASR/CLI境界を保つ。`generate(data, *, prompt=None, schema=None)` で指定した生成契約を検証する。新形式の `page_payload` と `NotionClient.publish(..., resume=False)` を追加し、旧形式は維持。
- `voice_minutes/pipeline.py` / `cli.py`: 新形式の全量保存と旧形式の照合を分岐し、必要な未作成確認操作をマニフェストへ反映する。
- `scripts/evaluate_records.py`: 非機密の4カテゴリ＋混在会話の実Codex評価、ローカルMarkdown出力、構造と重要内容の照合。実Notion投稿は行わない。

### Task 1: 原文単位と新形式の検証

**Files:** Create `voice_minutes/records.py`, `voice_minutes/record-part.schema.json`, `voice_minutes/record-summary.schema.json`, `tests/test_records.py`。

**Interfaces:** `source_units(transcript)` は安定した `id,text,start,end,time_start,time_end` を返す。`validate_record(record)` は旧形式とは独立に新形式の構造と内部参照を検証する。

- [x] Write failing tests: 原文がそのまま再結合できる、巨大な単位が分割できる、一致しないセグメントへ時刻を付けない、不正な原文参照と欠落・重複を拒否する、話者名を創作しない。
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_records.py -v`; Expected: 新機能未実装によるFAIL。
- [x] Implement 原文を文字範囲付きで区切る処理と厳格な生成・完成データ検証。入力単位の上限は800文字、モデルへ渡す文字量は詳細で6,000文字を目安とする。
- [x] Run the same command; Expected: PASS。
- [x] Commit the task files.

### Task 2: 詳細の分割生成とカテゴリ別まとめ

**Files:** Modify `voice_minutes/records.py`, `voice_minutes/integrations.py`, `pyproject.toml`, `tests/test_integrations.py`, `tests/test_process_flow.py`; Create `voice_minutes/prompts.py`。

**Interfaces:** `RecordBuilder(cfg, generate)` consumes Task 1 units/schema. `generate(data, *, prompt, schema)` is the existing isolated CLI boundary. Returns complete v2 JSON with provenance and source map.

- [x] Write failing tests: 途中で同じ話題へ戻る長文を原文順に連結し、詳細を再要約しない。版付きチェックポイントを再利用し、旧キャッシュを使わない。部分境界の前後を参照しても出力を重複させない。構造違反は小さい部分へ分けて再試行し、単一の失敗を黙って除外しない。
- [x] Run targeted tests; Expected: FAIL。
- [x] Implement direct detailed generation with the part schema. Assign global entry IDs and resolve reply relations. Generate summaries from resulting entries in bounded batches; merge extracted items without discarding details, and reduce only overview metadata when needed.
- [x] Preserve command isolation and validate the schema requested for each call. Package both new JSON schemas.
- [x] Update CLI-process fakes to provide v2 phase-specific responses; keep old-summary pipeline fixtures for compatibility coverage.
- [x] Run `.venv/bin/python -m unittest discover -s tests -q`; Expected: PASS。
- [x] Commit the task files.

### Task 3: 人が読むNotion本文

**Files:** Create `voice_minutes/rendering.py`, `tests/test_rendering.py`; Modify `voice_minutes/integrations.py`。

**Interfaces:** `record_blocks(record)` consumes completed v2 JSON and returns semantic Notion blocks with real nested replies. `page_payload` dispatches old/v2 records; v2 creation starts with a short temporary 整理中 block, not the full tree.

- [x] Write failing tests: 4カテゴリの見出しと発言順、最大3段、話者不明、空の決定/ToDo、時刻・ID・根拠表示なし、会話中の期限・所要時間保持、混在カテゴリのまとめ、話題再訪。
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_rendering.py -v`; Expected: FAIL。
- [x] Implement pure block rendering; show only the recording date as normal page metadata. Keep the existing processing-ID property for deduplication without copying it into the reading body.
- [x] Run targeted tests; Expected: PASS。
- [x] Commit the task files.

### Task 4: Notionの段階的な保存と成否照合

**Files:** Create `voice_minutes/publishing.py`, `tests/test_publishing.py`; Modify `voice_minutes/integrations.py`。

**Interfaces:** `publish_record(client,...,resume)` consumes Task 3 blocks and existing HTTP client. The manifest lives under `summaries/<job_id>.publish.json` and freezes the content fingerprint and ordered operations.

- [x] Write failing tests using a stateful HTTP fake: 100ブロック超・深い返信・バイト上限・ページネーションでも全内容を保存する。追記成功直後に応答が失われても二重追記しない。送信開始後に保存が見つからない場合は待機し、新規・未送信の次の操作だけ続行する。内容不一致は自動修復しない。
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_publishing.py -v`; Expected: FAIL。
- [x] Implement flat sibling batches, with nested children sent after their parent IDs are confirmed. Limit arrays to100, JSON payload below450,000 UTF-8 bytes; retain existing1,900-character rich-text chunks.
- [x] Persist intent before create/append. Confirm by ordered block structure/content and stable positions, not visible machine markers. Respect429/529 delay; preserve uncertain writes. Verify the entire tree before removing the temporary 整理中 block.
- [x] Run targeted tests; Expected: PASS。
- [x] Commit the task files.

### Task 5: キュー・互換性・運用への接続

**Files:** Modify `voice_minutes/pipeline.py`, `voice_minutes/cli.py`, `tests/test_pipeline.py`, `tests/test_cli.py`, `tests/test_process_flow.py`。

**Interfaces:** v2 jobs call `NotionClient.publish(...,resume=stage=="publishing")`; old jobs retain existing find/create reconciliation. `validate_summary` dispatches by `version` without rewriting cached completed output.

- [x] Write failing tests: v2の親ページ発見だけではdoneにしない、完全保存を確認してdone、再起動後の追記再開、旧形式キャッシュの継続、private時の新しいpublishも禁止、未作成確認でroot createのみを再許可する。
- [x] Run targeted tests; Expected: FAIL。
- [x] Implement branching and CLI reset of a confirmed-missing v2 root manifest. No automatic rewrite of old complete jobs/pages.
- [x] Run `.venv/bin/python -m unittest discover -s tests -q`; Expected: PASS。
- [x] Commit the task files.

### Task 6: 実Codex評価、全体レビュー、反映

**Files:** Create `scripts/evaluate_records.py`; Modify `README.md`, `docs/operations.md`, `docs/verification.md` and approved-spec status。

- [x] Run non-secret synthetic recordings covering four categories, mixed topics, questions/reasons/negation/numbers and ambiguous names through the real Codex boundary. Save evaluation JSON/Markdown outside Git under ignored scratch data; do not publish to Notion.
- [x] Inspect readable output and assert critical facts/uncertainties and internal coverage. Record that semantic coverage is evaluated, not guaranteed solely by source-ID coverage.
- [x] Run complete unit suite and ruff; Expected: PASS。Baseline ResourceWarningは既存のため新規の警告増加を区別する。
- [x] Request one fresh whole-change review using plan/spec and task ledger. Address important findings with RED→GREEN regression coverage.
- [x] Bring only changed source files back to the original checkout after verifying its original file hashes; preserve unrelated untracked files. Restart the existing service if permitted and verify the new process separately from any new recording's publication.
- [x] Commit implementation/docs, update the plan checkboxes, and report verified results plus remaining live-only checks.

## Self-review / execution

Specの各節はTask1〜5のインターフェイスとTask6の評価・互換性確認へ割り当て済み。人が読む表示と内部データ、旧形式と新形式、完了と成否不明を混同しない。ユーザーは実装実行を明示したため、追加の計画承認待ちは挟まず、このセッションで順に実行する。
