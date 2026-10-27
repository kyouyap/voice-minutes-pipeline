# 長時間音声の工程記録 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 話者分離の失敗理由と工程時間を、会話内容を通常ログに出さずに把握できるようにする。

**Architecture:** Minutesの既存構造化ログと警告処理を使い、VMPは生成・公開・試行の境界を記録する。SQLiteの状態、生成内容、モデル、公開の再開方式は変えない。

**Tech Stack:** Python 3.11+、uv、Ruff、mypy、pytest、固定版MinutesのRust patchとCargo test。

**Spec:** [設計](../specs/2026-10-27-issue-unassigned-long-audio-observability-design.md)。2026-10-27の利用者依頼により、調査・小規模修正・合成検証を自律実施する。

## Global Constraints

- 原音・既存成果物・SQLite・Notionを削除、初期化、再生成しない。既に開始済みの隔離計測を止めない。
- モデル変更、追加の実録音再処理、本番worker起動・切替、Notion書込みは事前確認を要する。
- 通常ログへ音声本文、タイトル、人物名、話者の由来、stdout/stderr、任意の例外本文を出さない。
- テストは架空データ、一時領域、代替CLI、FakeNotionを使う。精度採点は実施しない。
- 既存の話者失敗時の匿名表示・公開可能という契約を維持する。
- 日本語の説明、既存依存、型・検査範囲、src/AGENTS.mdの責務・依存規則を維持する。

## Review Focus

- タイムアウトやBusyでも理由を保持し、任意のエンジンエラー本文を通常ログへ出さない。
- 音声時間が不明・ゼロ・非有限でも計測のために正常生成を失敗させない。
- cache hitや投稿再開を新規生成として記録せず、再生成・重複投稿を増やさない。
- 分離を無効化した設定と実際の失敗・スキップを区別する。
- 125分の音声上限と900秒の実行上限、部分生成と音声分離を混同しない。

### Task 1: Minutesの工程記録と失敗理由の保持

**Files:** `patches/minutes/0003-long-audio-observability.patch`、`patches/minutes/upstream.json`。patch内の変更は主に`crates/core/src/pipeline.rs`、必要な既存補助とそのRustテスト。固定元・既存patchを変更しない。

**Interfaces:** 既存`DiarizationOutcome`、`DiarizationUnavailable::reason_code`、`logging::log_step`、`detect_diarization_warning`を使う。native JSONの既存契約を保つ。

- [x] 架空のoutcomeで、Timeout/Busy/Skipped/Resultの安全な終了記録と警告を確認する失敗テストを書く。2時間直前・直後、125分ちょうど・超過のframe境界も確認する。
- [x] 対象Rustテストを実行して失敗を確認する。モデルや実音声を要求しない。
- [x] 通常processで理由を保持して既存警告へ渡し、必要な工程の開始・終了・時間を既存ログに追加する。900秒期限やモデル・並列度を推測で変更しない。
- [x] 対象Rustテストとrustfmt、patch適用・digest検査を実行し、合成検証結果を記録する。
- [x] patchとmanifestをコミットする。本番binaryを置き換えない。

### Task 2: VMPの生成・公開・試行時間

**Files:** `src/voice_minutes/components/minutes_processing.py`、`src/voice_minutes/services/recording_pipeline.py`、対応する`tests/test_minutes_processing.py`と`tests/test_process_flow.py`。実際の共用が必要な場合だけ小さな既存Clientの変更を加える。

**Interfaces:** 既存`Recording`、`ArtifactRef`、例外の固定理由コードとPython loggingを使う。計測は`time.monotonic()`。音声時間は既存の`probe`をComponentから利用できるが、取得不能を生成失敗へ変えない。ServiceへファイルI/Oを持ち込まない。

- [x] `caplog`で、成功・失敗時の時間、取得不能な音声時間、cache再利用、偽の会話本文/stdout/stderr/例外本文の非露出を確認する失敗テストを書く。
- [x] 対象pytestで失敗を確認する。
- [x] 既存loggerへ開始・終了・経過秒数・固定された結果を追加する。Notion公開と録音一回の処理試行はServiceの既存境界で記録する。
- [x] 対象pytest、Ruff、mypy、全体pytestとアーキテクチャ検査を実行する。投稿再開でprocess/page作成が増えないことを確認する。
- [x] Python変更をコミットする。worker起動・実録音の再実行・Notion投稿は行わない。

### 調査・最終検証

- [x] 既に開始済みの隔離計測の状態を観測する。処理を停止・再起動しない。
- [x] CPU/GPU/ANEの利用条件と実測の範囲を区別し、既存モデル維持、並列度調整、別モデル/エンジン、音声分割を比較する。
- [x] 根拠のある小規模な性能変更が必要なら、具体的な変更と検証を計画へ追記してから実装する。未測定の高速化を完了扱いにしない。
- [ ] 全差分の独立レビューと文書検査を行い、利用者指定の8項目で報告する。
