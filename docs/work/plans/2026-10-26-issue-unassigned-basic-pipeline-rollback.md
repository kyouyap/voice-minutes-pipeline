# 基本パイプラインへの復帰 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. 親が計画・統合・本番切替を担当し、implementerがTask 1、read-only reviewerが検証する。Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 音声の取り込みからNotion議事録の出力までを維持し、追加した確認・訂正・学習・再生成処理を廃止する。

**Architecture:** `main`の基本コードを実行元にし、現行本番から通常ASRにも有効なメモリ保護だけを保持する。旧訂正データを保管したまま、その処理コードを実行経路から外す。

**Tech Stack:** Python >=3.11、uv、unittest/pytest、SQLite、Minutes、Codex CLI、Notion API、launchd。

**Spec:** `docs/work/specs/2026-10-26-issue-unassigned-basic-pipeline-rollback-design.md`

## Global Constraints

- 原音、文字起こし、作成済み議事録、Notionページ、既存SQLiteの全表、未反映の訂正依頼を保持する。
- 既存の入力先・保存先・認証・Notion出力先を保持する。
- 名前・単語の候補作成、Notionの回答取り込み、声・名前・用語の登録と学習、訂正下書きの取り込み、一括反映、訂正による再生成を実行しない。
- 新たな確認サイト、外部保存先、専用iPhoneアプリ、MacのWebサーバーは追加しない。
- 既存のCodex/Notionへの送信、local-only境界、重複防止、再試行、保存内容照合を維持する。
- 実データ・本文・認証情報をGit、テストfixture、標準出力へ出さない。テストは合成データのみを使う。
- ユーザーが承認した復帰作業として継続実行する。追加の方式選択や同じ承認を求めない。

## Review Focus

1. 旧[memory]設定と旧DB表が残っていても修正ワーカーを起動せず、表内容を変更しない。
2. メモリ圧迫が起きたASRは再試行回数を消費せず待ち、復帰後に一度だけ完了する。
3. local-only音声はCodex/Notionへ送信されない。
4. 投稿途中の再開と同一音声の再発見でNotionページを重複作成しない。
5. 実行パス変更後も同じ設定・状態DBを使い、旧workerと二重稼働しない。

## Task 1: 基本コードと既存ASR保護を組み合わせる

**Files:**
- Modify: `voice_minutes/pipeline.py`, `voice_minutes/integrations.py`, `config.example.toml`
- Create: `voice_minutes/resource_policy.py`, `tests/test_resource_policy.py`, `tests/test_basic_pipeline_rollback.py`
- Modify as needed: `tests/test_process_flow.py`, `tests/test_pipeline.py`

**Interfaces:**
- Consumes: main `2831907` の `Config`, `Pipeline`, `run_private`, `LocalASR`。現行本番`16c5c43`のASRメモリ保護を参照。
- Produces: `MemoryPolicy.for_config(cfg)`、`run_private(..., memory_policy=None)`。既存基本CLI・DB・Notion契約は維持する。

- [x] 合成テストを追加する。旧[memory]がenabled/collect_enabled=trueでも基本処理のみ完了し、memory_outbox/revisions/questionsの合成行がバイト単位相当の値比較で変化しないこと。初期化後にmemory workerをロードしていないことも確認する。
- [x] ASRで`Retryable('resource_memory_pressure', delay=300)`または`resource_memory_status_unavailable`を返すテストを追加し、attempts/blockedが増えず、next_attemptが300秒以上先になることを確認する。現行mainでこのテストが失敗することを記録する。
- [x] `16c5c43`からresource_policyとそのテスト、Configのresource_*四項目、run_privateの開始前/実行中チェック・終了処理、LocalASRのpolicy受け渡し、Pipelineのresource例外待機を保持する。memory系・enrichment系・revision系の機能は移植しない。
- [x] 移植したテストに通常ASRの挙動を確認させる。旧MinutesBridge専用のテストやfixtureは持ち込まない。
- [x] `PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin .venv/bin/python -m unittest discover -s tests -v` を実行する。Ruff・mypy・pytestも実行し、既存の設定不足やbaseline問題と新規差分を区別する。広いignoreや無関係な型修正は追加しない。
- [x] `git diff --check` とself-review後、Task 1をcommitする。

## Task 2: 現行文書と本番を基本構成へ切り替える（親が統合）

**Files:**
- Modify: `README.md`, `docs/operations.md`, `docs/verification.md`
- Modify: 旧確認・訂正関連の `docs/superpowers/specs/` と `plans/` の先頭ステータス
- Create: `docs/work/README.md`
- Runtime only: 既存LaunchAgent、既存設定の廃止[memory]節、Git外バックアップ。既存SQLite表・原音・文字起こし・議事録は保持。

- [x] 現行サービスを停止し、設定・LaunchAgent・SQLiteをGit外に保管する。
- [x] 現行文書を基本構成に揃え、旧確認・訂正の計画/仕様を廃止済みとして本書へリンクする。
- [x] Task 1の独立レビューと全体レビューを受け、必要な修正を完了する。
- [x] 全体レビュー後に主チェックアウトのmainへローカルfast-forwardし、固定依存を同期する。その実行元をLaunchAgentへ設定し、旧[memory]節はバックアップ後に設定から除く。基本入力・保存先・Notion先が不変であることを値比較する。
- [x] サービスを再起動し、実行パス・PID・単一worker・DB整合性・基本ジョブと旧修正表の不変を確認する。運用ファイルのハッシュ/件数を前後で照合する。
- [x] 実データ本文を出さず既存Notion保存ページのreadbackを確認する。新規録音E2E未実施の場合はその点を明記する。
- [x] 実施結果を検証記録に残し、完了/未検証の境界を報告する。

## 実施結果

2026-10-26に主チェックアウトへ反映し、既存サービスを再開した。最終pytest108件・23subtests、Ruff、mypy成功。単一workerとheartbeat更新、既存400ファイル・旧15表の不変、12件done、Notion接続と既存ページ再取得を確認した。新たなiPhone実録音からのE2Eは未実施。[検証記録](../../verification.md)を参照。
