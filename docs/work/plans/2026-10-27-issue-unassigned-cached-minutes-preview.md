# 保存済み文字起こしを使う生成実験の実装計画

> **For agentic workers:** 実装は `superpowers:executing-plans` または `superpowers:subagent-driven-development` の手順に従う。今回は一つの補助入口をimplementerが担当し、親が指示文・統合・最終検証を担当する。

**Goal:** Whisper・話者分離を再実行せず、保存済みの話者付き文字起こしと変更したプロンプトでMinutesの生成部分だけを試せるようにする。

**Architecture:** 既存の `minutes resummarize --json` のpreview経路を薄い補助CLIで呼ぶ。入力・テンプレート・実験用設定を私有領域へ固定し、元ファイルへ書き戻さず、生成結果を別ファイルへ保存する。本番の録音・公開Pipelineへ新しい生成工程を追加しない。

**Tech Stack:** Python 3.11+、既存のConfig/run_private、tomllib/tomli-w、MarkdownIt、pytest、導入済みの変更版Minutes。

**Spec:** 2026-10-27の本会話で利用者が入力固定・既存再生成・別ファイル比較を承認。記載ルールの土台は[実験用テンプレート](../../../src/voice_minutes/templates/minutes/meeting-record-experiment.md)。テンプレート末尾の内部返答形式は、既存native parserに接続する実装上の調整であり、Notionの完成レイアウトを変更する承認とは区別する。

## 共通条件

- 実音声、文字起こし、生成本文、話者の由来、認証をGit・通常ログ・stdout/stderr・fixtureへ出さない。
- 実験出力はGit管理外かつ本番dataの外にある新規ディレクトリへ保存する。既存ファイルを上書きしない。
- `process`、`--apply`、`--ingest`、Notion API、workerの停止・起動、本番設定の変更を行わない。
- キャッシュがなければ入力不足で終了する。音声処理へ自動で戻らない。
- 専用CODEX_HOMEの既存認証を参照する。credentialを複製せず、モデルは既存設定を引き継ぐ。
- 変更版Minutesの導入・モデル変更・新しい検証フレームワークは対象外。
- 本番の生成、検査、Notion表示への反映と、プロンプトの確定は後続工程。

## レビューで重点的に確認すること

1. 入力欠損・不正なTranscript・改変に対し、nativeやWhisperへのfallbackが起きない。
2. 実験出力先・cwd・native設定・ログが本番dataやGit管理下へ向かない。
3. `--apply`を付けず、元のMarkdown・JSON・DB・投稿manifestを保持する。
4. 任意の失敗出力やJSONに本文が含まれても、CLIの標準出力・標準エラーへ漏れない。
5. 生成失敗や中断時も、保存済み入力と指示文を保持し、同じ出力先の二重実行を拒否する。

## Task 1: 入力固定と既存previewの呼出し入口

**Files:**
- Create: `scripts/preview_minutes.py` と必要なsnapshot補助module。
- Test: `tests/scripts/test_minutes_preview.py` と責務に応じた境界試験。
- Modify: `src/voice_minutes/clients/processes.py`。preview検証で見つかった、別group子の残留と無期限pipe待機を共通の終了処理で修正する。
- Test: `tests/voice_minutes/clients/test_processes.py`。時間切れ・取消・割込、所有外の子、一覧取得失敗、親を失った子のpipe保持を合成processで確認する。

**Interfaces:**
- `prepare --config <VMP設定> --source <native Markdown> --template <template.md> --destination <新規私有領域>` はモデルを呼ばずsnapshotを作る。
- `run <prepared-directory>` はsnapshot検証後に既存Minutesの `resummarize <input.md> --template <slug> --json` だけを呼び、native JSONと `new_ai_body` を保存する。
- CLIの出力は固定の状態・失敗コードとし、会話本文を表示しない。

- [x] 架空のnative Markdownと代替Minutesで、入力固定・隔離env/cwd・previewのみの呼出し・結果保存を確認する失敗テストを書く。
- [x] 入力欠損、空または重複Transcript、snapshot改変、既存出力先、不正応答、失敗時の本文非漏洩をテストする。
- [x] 既存Configとrun_privateを再利用して実装し、対象pytestとRuffを実行する。

## Task 2: 承認済み指示文と実入力の固定

**Files:**
- Create: `src/voice_minutes/templates/minutes/meeting-record-experiment.md`。
- Create: `docs/operations/minutes-preview.md`。
- Modify: READMEと文書索引に入口の案内を追加する。
- Private: Application Supportの本番data外にinputとhash一覧を作る。

**Interfaces:**
- templateのslugとfilename stemを一致させ、固定したcwd配下の `.minutes/templates/` から既存Minutesに読ませる。
- 承認済みの記載ルールと、native内部で解析する英語の返答形式を明確に区別する。

- [x] 元スキルの手順・判断基準・整文例・最終確認を保ち、合意した人物推定と文脈補完を反映する。
- [x] 対象の保存済みMarkdownとnative JSONを私有領域にコピーし、hash一致と元ファイルの保全を確認する。
- [x] 実入力でprepareのみ実行し、生成呼出し0・本番データ不変を確認する。
- [x] 架空入力と代替agentを使って、導入済みMinutesのpreviewから新しい指示文の内部形式を取得できるか確認する。

## Task 3: 最終検証と引継ぎ

- [x] whole-branch reviewerが開始baseからの差分と安全条件を読み取り専用で確認する。
- [x] Ruff、mypy、pytest、文書リンク、shell/workflowを含む `make check` を最終コードへ1回実行する。
- [x] 本番設定・plist・対象キャッシュ・元成果物・既存ジョブの保持を照合する。
- [x] 準備済み実験先と実行方法を用意し、合成確認と実生成の区別を記録する。

## 実施結果

2026-10-27、Darwin/Python 3.13で `make check build` を1回実行し、259 tests passed、Ruff、mypyの48 source files、509件の文書リンク、actionlint、shell構文検査、wheel/sdist buildが成功した。独立レビューで指摘された版・認証・別group子の停止を修正し、再レビューのCritical / Importantは0件。コード検証後の本実施記録の更新には、文書リンク検査を再実行する。

導入済み変更版Minutesと架空agentでpreviewの取得・保存に成功した。実会話の入力は読み取り専用のコピーへ固定し、prepareだけを実行した。実モデルによる生成はまだ実行していない。元の382ファイル、metaを除くSQLite18表、12ジョブ、本番設定とplist、対象キャッシュの不変を照合した。ジョブは完了9件・保留3件を維持している。

## 確認できる範囲

この段階の完成条件は、保存済み入力を固定し、音声処理とNotion書込みを伴わずに既存の生成部分を呼べること。実会話の読みやすさ、人物推定、最終的な日本語レイアウトの品質を保証したとは扱わない。

既存meeting-record経路は長い入力を分割し、各部分の議事メモを連結する。テンプレートへの追記だけで録音全体の文脈が各部分へ共有されるわけではない。この条件を残した最初の出力を見てから、追加調整の要否を決める。
