# iPhone → ローカル文字起こし → Notion 会話ログ

日常操作を「録音開始・停止」にするためのMac用パイプラインです。
**受信したiPhone音声5件で、ローカル文字起こし→Codex要約→Notion保存まで成功しました。** 各録音のNotionページは1件ずつでした。iCloud未ダウンロード状態での停止を修正し、再起動後の常駐ワーカーが未ダウンロードの5件目を自動取り込み・処理完了したことを確認しました。45件の自動テストはuv環境で通過。ただし、5件目は本人の申告約20秒に対して保存音声が6.269秒のため、画面ロック中の録音継続は未確認です。長時間録音、Mac再起動後の実復旧なども残っています。

最初に [初期設定](docs/setup.md)、次に [iPhone設定](docs/iphone.md) を実施してください。
現在の録音端末はJust Press Recordです。Macの実保存先へ切り替え済み、ready.json不要の取り込みを実装（全50テスト成功）。2026-10-24に約2時間の実録音をローカルASR・Codex要約・Notion保存まで処理し、Notion上も1件と確認しました。最初の短いJPRテスト1件は認証失敗時の再試行待ちが残っています。新規導入・移行時は通常ターミナルの`./scripts/vmp use-jpr`を使用します。
確認済み／未確認の区別は [検証記録](docs/verification.md) に記載しています。

## 会話記録の形式

新しく整理する録音は、カテゴリ別のまとめと、話題ごとの詳しい会話記録を作ります。打ち合わせ・家族・アイデア・雑談のすべてで、質問、応答、理由、反論、具体例、留保、未決の状態を残します。長文の詳細を再要約して削ることはしません。

本文は人が読み返すためのものです。時刻・ID・根拠番号は表示せず、内部の原文対応表に保持します。話者名が分からなければ「話者不明」とし、提案や希望から決定・ToDoを作りません。[出力例](docs/superpowers/specs/2026-10-24-detailed-conversation-records-output-examples.md) と [設計](docs/superpowers/specs/2026-10-24-detailed-conversation-records-design.md) を参照してください。

決定・ToDo・未決事項は、後の発言による取り消し・完了・解決も照合します。期限の変更は明示された表記で反映し、変更前の経緯は詳細記録に残します。

過去の保存済みページや旧形式で投稿待ちの記録を自動で作り直すことはありません。旧形式の完成JSONがある録音は、その内容で処理を続けます。

## 人物・用語を確認する

[会話の記憶](https://app.notion.com/p/404d2916bbfe818d8031eeae47a58381) の入口は「確認する」「人物」「用語」の三つです。「確認する」には質問を一件ずつ表示し、回答の横のチェックを入れると常駐ワーカーが受け付け、次へ進みます。Macの起動・ネット接続中に動作します。

「別の人です」を開くと、登録済みの名前を選べます。一覧にいない場合だけ「新しい人を追加」を開き、名前の入力欄を書き換えて「追加して回答する」をチェックします。迷ったら「あとで確認する」を選び、後から「履歴」の保留項目を開いて回答できます。選ぶ回答は一つにしてください。

人物と用語はカードで表示します。プロフィール・根拠・名前の訂正は「詳しく見る」にまとめています。人物の確認と声の採用は別々の状態です。名前や表記の訂正では音声認識をやり直しません。

既存のNotion構成からの切り替えは `./scripts/vmp memory ui` で行います。既存ページと履歴を保持し、途中で通信が切れた場合も同じコマンドで再開できます。初回は既存項目が多いと数分かかります。

## 動作

1. iPhoneの「会話を記録」ショートカットを開始し、会話終了時に停止。
2. 音声とSHA256付き完了マーカーをiCloud Driveへ自動保存。
3. Macがダウンロード完了をハッシュで検証し、変更されないローカル音声を確保。
4. Minutesの `transcribe --json --language ja` がWhisper mediumで文字起こし。
5. 既存ChatGPT認証のCodexが、ツールを使わずJSON Schemaに沿って詳細な会話とまとめを作成。
6. Notionの「会話ログ」に、録音日・カテゴリ・確認できる参加者と、まとめ・詳細記録を分割保存。全内容の読み返しが済んでから処理完了にする。

Macがスリープ／オフライン中は待機し、起動・復帰後に処理します。ログイン前や電源OFF中には処理できません。iCloud同期は即時性を保証しません。

## 技術の選択

| 項目 | 採用 | 理由 |
|---|---|---|
| 音声認識 | Minutes CLI / Whisper明示指定 / 日本語 | 既存OSSのローカル認識を再利用 |
| 初期モデル | medium | M4・24GBで精度と負荷の妥当な出発点。実音声比較は未実施 |
| 管理 | Python 3.13・uv・SQLite WAL・単一ワーカー | `.venv`と`uv.lock`で環境を分離し、サーバーなしで再起動・重複・再試行を管理 |
| 要約 | Codex CLIのChatGPT認証 | APIキーを使わず既存利用枠を優先。利用上限・再ログインはあり得る |
| Notion | REST API `2026-03-11` / Data Source | データベースとデータソースを区別 |
| 起動 | launchd LaunchAgent | ログイン後に自動起動、異常終了時再起動 |
| 機密 | macOS Keychain・専用Codex認証領域 | リポジトリへトークンを書かない |

Minutes内蔵要約は無効です。公式watcherと独自ワーカーは併用しません。音声認識はMinutesに任せ、独自部分は受信キュー・要約契約・Notion投稿に限定しています。Minutesの `service install` は週間・日次ジョブも作るため使用しません。

## ファイル配置

| 場所 | 内容と理由 |
|---|---|
| このリポジトリ | `voice_minutes/`、`scripts/`、`tests/`、設定雛形、運用文書。既存の `~/00_Workspace/10_開発/プロジェクト/` を優先 |
| `~/Library/Mobile Documents/com~apple~CloudDocs/minutes-inbox/` | iPhoneからの受信。音声と `音声名.ready.json` のみ |
| 上記の `local-only/` | クラウド要約・Notion投稿を禁止する録音の受信 |
| `~/Library/Application Support/voice-minutes-pipeline/audio/` | 内容ハッシュ名の原音。クラウド同期ファイルを変更せず処理 |
| 同 `transcripts/` | 文字起こしJSON・時刻付きセグメント。長音声の部分チェックポイント |
| 同 `summaries/` | 新形式の詳細記録JSON・版付きの生成チェックポイント・投稿マニフェスト。旧形式の要約JSONも保持 |
| 同 `state.sqlite3` | 処理段階、再試行、投稿先URL、取り込み履歴 |
| 同 `config.toml`・`minutes-config.toml` | 移行可能なローカル設定。既存Minutes設定とは独立 |
| 同 `minutes/models/` | Minutesモデル。移行時に再ダウンロード可能 |
| 同 `tools/minutes/0.30.10/` | SHA256を確認した公式ビルド済みCLIと同梱ライブラリ。ソースビルドを避ける |
| 同 `codex/` | 専用Codex認証。通常設定・MCP・ユーザーフックを引き継がない |
| `~/Library/Logs/voice-minutes-pipeline/` | コードと処理IDだけの回転ログ。本文・外部コマンド出力は記録しない |
| `~/Library/LaunchAgents/local.voice-minutes-pipeline.plist` | 自動起動定義 |
| macOS Keychain | サービス名 `voice-minutes-pipeline.notion` にNotionトークン |

Minutesの `transcribe` は会議Markdownを別途作らないため、全文の二重保存を避けています。ただし長音声は復旧用に部分JSONも保持します。元のiCloud音声とローカル音声の2コピーは意図的です。削除処理はありません。

`pyproject.toml`、`uv.lock`、`.python-version`はGit管理します。`.venv`、一時検証用`.runtime`、音声、SQLite、ログ、認証ファイルはGit対象外です。Gitの初期化は [初期設定](docs/setup.md) の最後に一度行います。

## プライバシー

- 音声認識APIには音声を送信しません。iCloudを使うので原音はAppleのクラウドには保存されます。
- 通常録音の**文字起こし全文をCodexへ分割して送り**、完成したまとめと整文した詳細記録をNotionへ送ります。生の文字起こし全文・音声・内部の原文参照を別途Notionへ投稿しません。
- 「ローカル記録」ショートカットは最初から `local-only/` に保存します。ASRまでで止まり、CodexにもNotionにも送りません。同じハッシュの通常コピーがあっても公開へ自動昇格しません。
- 後からprivateへ移しても、送信済み内容を取り消せません。クラウドへ送りたくない会話は録音開始時に専用ショートカットを選びます。
- `cloud_enabled` は初期状態でfalseです。ChatGPTの学習オプトアウトを確認してから有効化します。
- 録音相手の同意を得て使用します。話者の氏名や不明な決定事項を推測で補いません。

## 運用

```sh
./scripts/vmp status
./scripts/vmp healthcheck --remote
./scripts/vmp retry <処理IDの先頭12文字以上>
./scripts/vmp service restart
```

詳しい障害復旧・バックアップ・認証更新は [運用手順](docs/operations.md) を参照。

Notion保存先：[会話ログ](https://app.notion.com/p/52a662cf0f7b45adba74db89c5ce66a4)

## 開発・確認

```sh
uv sync --locked
uv run --locked python -m unittest discover -s tests -v
uv run --locked python scripts/install.py --render-only /tmp/vmp-preview
uv run --locked python scripts/build_shortcuts.py --sign
```

テストのASR・Codex・Notionは明示した代替実装を使います。実サービスの認識精度やiPhone動作の証明ではありません。

実際のCodexで、架空の4カテゴリと混在会話、作業の取り消し・完了・期限変更を評価する場合は次を実行します。結果はローカルの `.runtime/evaluations/` へ保存し、Notionへは投稿しません。

```sh
./.venv/bin/python scripts/evaluate_records.py
```

設計と代替案は [docs/design.md](docs/design.md)、一次資料とモデル比較は [docs/research.md](docs/research.md) を参照。
