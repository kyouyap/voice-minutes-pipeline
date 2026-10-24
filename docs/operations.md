# 運用・障害対応

以下はリポジトリのディレクトリで実行します。

## 状態確認

```sh
./scripts/vmp status
./scripts/vmp healthcheck --remote
./scripts/vmp service status
```

| stage | 意味 |
|---|---|
| queued | ハッシュ検証済み、ローカル音声確保済み |
| transcribed | ASR完了。クラウド無効ならここで待機 |
| summarized | Codex要約完了、Notion待ち |
| publishing | 書き込みを開始済み。成功応答が不明なら検索だけを継続 |
| done | NotionのページID・URL確定 |
| local_done | private指定。文字起こしのみ保存 |

`attempts`、`error_code`、`blocked`も確認できます。最大12回失敗すると、その録音を停止して他の録音を処理します。`publishing`は二重作成せず照合を継続します。

`waiting_sources`は同期中・マーカー不足等の件数です。取り込み失敗時に原音のファイル名や内容をログに出さないため、どのファイルかはFinderで2ファイルの対応を確認します。

## 再試行・再起動

```sh
./scripts/vmp service stop
./scripts/vmp retry <処理IDの先頭12文字以上>
./scripts/vmp service start
```

再試行・バックアップはワーカーと同時に状態を変更しないため、先に停止します。ASRや要約が完了している部分はそのまま再利用します。

設定変更後や不調時：

```sh
./scripts/vmp service restart
```

`restart`は登録済みのサービスへSIGTERMを送り、子プロセスを終了させてからKeepAliveで再開します。通常30秒以内に再起動します。登録解除は行いません。停止済みなら再登録し、直前の登録解除による一時的なエラー5に対して最大20秒待って再試行します。`start`も登録済みのサービスに繰り返し実行できます。

起動が失敗すると、plistの検証結果とこのサービスだけに絞ったlaunchdの詳細ログを表示します。後から診断だけを実行する場合：

```sh
./scripts/vmp service diagnose
```

サービス登録や詳細ログ取得が制限された開発セッションではなく、Macの通常のターミナルで実行してください。エラー5だけでは原因を断定できません。管理者権限や既存データの削除は初期対応として不要です。

次回ログイン時はlaunchdが自動起動します。OS再起動後はユーザーログインが必要です。スリープ中・電源断中の即時処理はできません。

## エラー別の対応

| error_codeなど | 対応 |
|---|---|
| command_unavailable | Minutes/Codex/ffmpegの実行パスをconfig.tomlで確認 |
| command_exit_* / command_timeout | モデル・認証・ネット・利用枠を確認。原因修正後retry |
| minutes_invalid_json | Minutesのバージョンと `transcribe --json --language ja` の契約を確認 |
| invalid_audio / empty_transcript | 原音が再生可能か、途中保存や無音かを確認 |
| codex_invalid_schema | 利用モデルとCLIを確認。再試行後も続く場合、原音と出力JSONをローカルで確認 |
| codex_chatgpt_login_required | 専用認証がAPIキー方式になっているため停止。下記手順でChatGPT認証へ変更 |
| notion_http_401 | set-tokenで接続トークンを更新 |
| notion_http_403 / 404 | 会話ログへの接続許可、Data Source ID、Notionのブロック上限等を確認 |
| notion_http_400 | プロパティ名・型が変わっていないかを確認 |
| notion_rate_limit | Retry-Afterを守って自動再試行。該当接続全体のキューを待機 |
| notion_write_unconfirmed / publishing | 下記の成否不明対応へ |
| worker_busy_stop_service_first | 先にservice stopを実行 |
| ingest_pending type=OSError errno=11 | iCloudの未ダウンロードファイルをプロセスが読み出せない可能性。現行ワーカーは起動時にプロセス限定の材料化ポリシーをONにする。更新後は通常ターミナルでservice restartし、worker.logのicloud_materialization new=2を確認。Finderのminutes-inboxに「ダウンロード済みを保持」を設定することも推奨 |

Codexログイン更新：

```sh
./scripts/vmp service stop
CODEX_HOME="$HOME/Library/Application Support/voice-minutes-pipeline/codex" codex login
./scripts/vmp service start
```

トークンや認証JSON、実会話の全文をチャットやIssueへ貼り付けないでください。

## Notion作成の成否が不明な場合

作成開始前にSQLiteへ `publishing` を保存します。その直後のクラッシュ、タイムアウト、5xxは、Notion側で成功している可能性があります。
以後、処理IDでページを検索し、見つかればdoneになります。見つからない間は新規作成しません。

Notionには処理IDへの一意制約や、この実装で検証済みの作成用冪等キーがありません。したがって**絶対に二重投稿しないことと、すべての成否不明状態から無人で再作成することを同時には保証しません**。書き込み直前にクラッシュしただけの場合も確認待ちに残り得ます。

十分な時間を置いてNotion上で処理IDのページがないことを確認し、本当に未作成なら次を実行します。コマンド側でも再検索しますが、遅れて反映される書き込みとの競合リスクは残ります。

```sh
./scripts/vmp service stop
./scripts/vmp resolve-missing <処理ID> --confirmed-no-page
./scripts/vmp service start
```

## バックアップ・移行

Time MachineでApplication Support以下とリポジトリをバックアップするのが基本です。iCloudは同期であり、削除や破損も同期されるため、それだけをバックアップにしません。

手動の整合性あるスナップショット：

```sh
./scripts/vmp service stop
./scripts/vmp backup '/Volumes/Backup/voice-minutes-20261023'
./scripts/vmp service start
```

保存先は**新規フォルダ**を指定。原音・文字起こし・要約・SQLiteバックアップ・設定を保存します。モデルとCodex認証は含めません。トークンはKeychainからエクスポートしません。

移行時：コードを移す→installをno-startで実行→データとSQLiteを復元→config内の各パスを新Macに合わせる→Notion接続とCodexに再ログイン→モデルを再取得→healthcheck→service start。
SQLite内の音声参照は`audio/`内のファイル名なので、データディレクトリを移動しても引き継げます。

## ログ・保持

worker.logは5MB×最大5ファイル。外部コマンドの生ログや会話本文は記録しません。launchdの標準出力・エラーログは通常空で、起動失敗だけを確認します。
自動削除はありません。容量が増えた場合も原音を勝手に消しません。将来削除ポリシーを導入する際は、完了・バックアップ・privateの扱いを決めてから追加します。
