# 調査結果・選定根拠（2026-10-23）

状態: **2026-10-23の調査記録**。現行の選定・境界は[アーキテクチャ](../../project/architecture.md)を優先する。製品仕様や導入状況の最新確認ではない。

## Mac環境

macOS 26.6.2（25G83）、Apple M4、24GB、arm64。Homebrew、Python 3.13.0、Node 24、uv、ffmpeg 6.0を確認。
Codex CLI 0.162.1、`codex login status` はChatGPT認証。APIキーの有無だけを安全に調べ、既存auth.jsonにAPIキーがないことを確認。値は出力していません。
`~/Projects`と`~/Developer`は存在せず、既存の開発ディレクトリにあるこの作業フォルダを採用。
iCloud Driveの実ディレクトリは存在。ただし同一Apple Account・同期完了・iPhone到着は未検証です。

## Minutes

一次資料：[README](https://github.com/silverstein/minutes)、[設定](https://github.com/silverstein/minutes/blob/main/docs/configuration.md)、[phone pipeline](https://github.com/silverstein/minutes/blob/main/docs/phone-voice-memo-pipeline.md)、[CLI実装](https://github.com/silverstein/minutes/blob/main/crates/cli/src/main.rs)、[監視実装](https://github.com/silverstein/minutes/blob/main/crates/core/src/watch.rs)、[pipeline](https://github.com/silverstein/minutes/blob/main/crates/core/src/pipeline.rs)。

調査時のCargo workspace versionは **0.30.10**。確認したファイルのGit blob SHA：

| ファイル | blob SHA |
|---|---|
| `crates/cli/src/main.rs` | `2af1a977dc58a470c346165331e63a0cb2859523` |
| `crates/core/src/config.rs` | `1004e536b73decc808599d056ca3b7853dcff860` |
| `crates/core/src/watch.rs` | `0facc0efdd9eed01b75e25cbe8568d4f11997500` |
| `docs/configuration.md` | `7750c881f2282a0c04793773abd529d17d129d8b` |

`transcribe`は音声からJSONを出す連携向けコマンドで、別の会議Markdownや要約を作りません。JSONは`data.text`、`data.segments`、`data.duration_ms`、`data.language`。エンジンはWhisperと日本語を明示します。`MINUTES_CONFIG_PATH`と`MINUTES_DATA_DIR`で既存設定・データと分離可能なことをソースで確認しました。

公式watcherは`.icloud`、symlink、同期途中、起動時スキャン、定期再走査に対応しています。一方、phoneの説明はボイスメモから毎回共有する手順で、今回の2操作要件をそのまま満たしません。
`post_record`は非同期シェルフックです。確認したwatch→pipelineの経路からフック実行を確認できず、実機での適用確認もまだできていません。この実装はフックに依存せず、公式`transcribe`の出力契約を使います。

`minutes service install`はwatcherに加えて週次・日次ジョブも導入するため実行しません。

## モデル比較

| モデル | 公式CLI記載のサイズ | 選択理由・評価状態 |
|---|---|---|
| small | 約466MB | 低負荷を優先する比較対象。日本語会話精度の実測なし |
| medium | 約1.5GB | 初期指定。M4・24GBでの実用評価の出発点 |
| large-v3 | 約3.1GB | 精度優先時の比較対象。処理時間増加の可能性。実測なし |

サイズは品質・実速度を保証しません。**「mediumがこのMacで最適」という実測結果はまだありません。** 異なる話者・雑音・固有名詞を含む同一の短い日本語録音で比較します。

```sh
uv run --locked python -m scripts.benchmark /tmp/japanese-sample.m4a --reference /tmp/reference.txt --download-models
```

速度と文字誤り率（CER）を表示します。句読点と空白を除外した簡易評価で、意味の正しさは別途確認します。原音と正解文はリポジトリへ置きません。

長音声は30分ごとに一時WAVへ分割し、Minutesで順次処理。セグメント時刻にオフセットを加え、部分JSONを再利用します。2026-10-24の新形式では、文字起こしを原文単位へ分け、約6,000文字を目安に詳細記録を生成します。詳細は原文順に連結し、再要約しません。まとめのみ別契約で生成・統合し、プロンプトとSchemaの版に対応するチェックポイントを再利用します。旧形式の完成JSONはそのまま扱います。

話者識別は初期無効。Minutesの`transcribe --diarize`は存在しますが、追加モデルの取得・このMacでの精度確認を行っていないため採用していません。氏名は会話に明示されない限り推測しません。

## Codex

ローカルCLIの `exec --help`、`features list`、専用領域の厳格設定起動を確認しました。
read-onlyだけでは読取ツールが残るため、shell/unified_execに加え、画像・アプリ・ブラウザ・computer use・MCPにつながるアプリ/プラグイン・メモリ・フック・スキル探索を明示無効化します。
専用CODEX_HOMEと空の作業ディレクトリを使い、通常の設定やMCPをロードしません。APIキーを環境から引き継ぎません。入力はJSONとして標準入力に渡し、会話文字列をシェルで評価しません。

`--strict-config`で構成エラーなく外部接続の段階まで進むことを確認しました。ただしDNS制限で通信に失敗したため、実サービス側の最終ツール一覧・モデル応答・構造化出力の受理は未検証です。CLI更新時もこの制約の検証が必要です。

[ChatGPT Data Controls](https://help.openai.com/en/articles/7730893-data-controls-in-chatgpt)では、個人ChatGPTプランの学習オプトアウトはCodexタスクにも適用されるとされています。現在のアカウントのスイッチ状態はこのセッションから確認していません。

## Notion

[Versioning](https://developers.notion.com/reference/versioning) で最新API `2026-03-11` を確認。
[Data Source query](https://developers.notion.com/reference/query-a-data-source) と [Request limits](https://developers.notion.com/reference/request-limits) に合わせています。

- DBはコンテナ、Data Sourceがスキーマとレコードを持つ。queryは `/data_sources/{id}/query`、page親は`data_source_id`。
- リクエスト間隔を0.4秒以上にし、429/529のRetry-Afterを保存して待機。
- rich_textを1900文字以下に分割。要約Schemaの配列数・文字数を制限し、1回のページ作成で100ブロック以下に収める。
- 書き込みのタイムアウト・5xxでは、処理ID検索による照合を優先。見つからないまま作り直さない。

「自分のメモ帳」の構造を読み、新しい「会話ログ」DBを配下へ追加。既存ページや既存DBを変更せず、テストページを作成して再取得できることを確認しました。この接続確認はローカルREST認証やE2Eの代わりではありません。

## iPhone

[Apple Shortcutsガイド](https://support.apple.com/guide/shortcuts/welcome/ios)、[Apple Voice Memos録音](https://support.apple.com/guide/iphone/make-a-recording-iph4d2a39a3b/ios)、[Voice Memos書き出し](https://support.apple.com/guide/iphone/iph831c37815/ios) を確認。
Voice Memosは他アプリ使用中も録音可能ですが、そのアプリが音声を再生すると録音が停止します。これをShortcuts録音のロック中動作保証に読み替えていません。

雛形のアクションキーは、公開された[ScPL Record Audio](https://docs.scpl.dev/actions/recordaudio)、[Generate Hash](https://docs.scpl.dev/actions/generatehash)、[Format Date](https://docs.scpl.dev/actions/formatdate)と、インストール済みWorkflowKitの一部アクション定義を確認しています。署名・取り込み・実機実行の成功はまだ確認できていません。
