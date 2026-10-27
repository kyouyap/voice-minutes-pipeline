# iPhone → Minutes議事録 → Notion 会話ログ

この版は **iPhone録音 → iCloud同期 → Macの変更版Minutesで議事録生成 → Notion保存・読み戻し** を実装しています。2026-10-27に新方式の常駐workerを起動し、実行先とheartbeatの継続を確認しました。新しい実録音からNotion保存までの一連の確認は未実施です。[検証記録](docs/work/verification.md)で実施範囲を確認できます。

## 導入と切替

本版には逐語録を保持する変更版Minutesが必要です。通常installerの公式stock binaryのままでは生成を開始できません。新規導入は[初回セットアップ](docs/operations/setup.md)、既存環境は[Minutes切替手順](docs/operations/minutes-cutover.md)に従い、ローカルarchive導入、`minutes_bin`の明示変更、認識・話者分離モデル、専用ChatGPT認証、Notion先を準備してから単一workerを起動してください。

日常操作はiPhoneのJust Press Recordで録音し、完成した議事録をNotionで読むことです。録音ごとの名前登録・確認回答・手動訂正は不要です。[iPhone設定](docs/operations/iphone.md)は入力の案内です。

## 処理と出力

1. JPRの同期とファイルの安定を確認し、ハッシュで重複を除いてローカル原音を確保します。
2. Minutesの`process`で文字起こし・話者分離・Codexによるまとめと逐語録を生成します。
3. `get --json`のnative成果物を保存し、対応表から話者の表示名を適用します。名前不明なら匿名ラベル、分離できなければ話者不明を使います。
4. 一録音をNotionの一ページへ分割保存し、階層・順序・全文を読み戻して一致後に完了します。

生の文字起こし、元の話者ラベルと名前の由来は内部へ保持します。本文・参加者・ToDo担当者に推定の注記を付けません。発言保持の要件は[業務フロー](docs/project/business_flow.md)、内部の責務は[アーキテクチャ](docs/project/architecture.md)を参照してください。合成試験は認識・話者推定の精度保証ではありません。

Macの停止・スリープ・オフライン中は待機します。生成済み成果物は再利用し、Notionへの成否不明の書込みは照合して再開します。旧v1/v2議事録、投稿manifest、完成済みページ、旧非公開意図は保持します。

## 保存先

基準は設定の`paths.data`（通常`~/Library/Application Support/voice-minutes-pipeline`）です。

| 場所 | 内容 |
| --- | --- |
| `audio/` | 内容ハッシュ名の原音 |
| `minutes_artifacts/` | `get --json`の保存済みsnapshot |
| `meetings/`、`minutes/` | native Markdown・private状態・実効設定。`minutes/models/`はモデル |
| `transcripts/`、`summaries/` | 旧成果物と互換読取り用データ。新旧の投稿manifestは`summaries/<id>.publish.json` |
| `state.sqlite3` | 進捗・再試行・公開先・取り込み履歴。旧表も保持 |
| `config.toml`、`minutes-config.toml` | 利用者設定と元native設定 |
| `codex/` | 専用ChatGPT認証と隔離work領域。必要templateだけをbackup対象とする |

`.venv`、`.runtime`、音声、SQLite、ログ、認証はGit対象外です。原音や既存成果物の自動削除はありません。

## プライバシーと運用

音声認識はMac内で行います。通常録音の文字起こしはMinutesから専用ChatGPT認証のCodexへ渡り、完成したまとめと逐語録をNotionへ送ります。iCloudには原音が同期されます。原音・生の文字起こし・内部由来情報を別途Notionへ公開せず、本文・認証を通常ログへ出しません。

`cloud_enabled=false`は処理の保留であり、文字起こしだけの正常完了ではありません。旧`local-only`・private意図を持つデータは自動公開しません。新しい録音ごとのローカル専用分岐は設けません。送信済み内容は設定変更だけでは取り消せません。

```sh
./scripts/vmp status
./scripts/vmp healthcheck
```

再試行・バックアップ・認証更新は[運用手順](docs/operations/README.md)、起動前の条件と戻し方は[切替手順](docs/operations/minutes-cutover.md)を参照してください。Notion先は既存のdatabase/data source設定を維持します。

## 開発・確認

保存済みの話者付き文字起こしから生成部分だけを試す場合は、[プロンプト実験の手順](docs/operations/minutes-preview.md)を参照してください。Whisper・話者分離を再実行せず、元成果物とNotionを保持して別の結果を保存します。

Python 3.11以上、uvを使います。依存と設定の正本は`pyproject.toml`と`uv.lock`です。

```sh
uv sync --locked
make check
make build
```

`make check`はRuff・mypy・pytest、Markdownのリンクと見出し参照、workflowとshellの構文を確認します。ローカルにはlycheeとactionlintも必要です。個別コマンド・検査対象・実機確認との境界は[検証戦略](docs/development/testing_strategy.md)を参照してください。

[GitHub Actions](.github/workflows/checks.yml)はUbuntu / Python 3.11で同じ検査とビルドを実行する定義です。実行結果はGitHub側で確認します。pytestは代替Minutes実プロセス・FakeNotion・架空音声を使う試験を含みます。実録音・実生成・実Notion書込み・サービス切替は別検証です。[文書一覧](docs/README.md)・[作業記録](docs/work/README.md)から対象の正本を選んでください。
