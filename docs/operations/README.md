# 運用・障害対応

以下は実際に実行しているリポジトリのディレクトリで実行します。新方式の導入・切替・rollbackは[Minutes切替手順](minutes-cutover.md)を先に確認してください。2026-10-27に主checkoutのmainで新workerを起動済みです。実録音の一連処理は未確認で、起動時の確認範囲は[検証記録](../work/verification.md)を参照してください。

2026-10-26の旧構成の実施記録では、常駐サービスは主チェックアウトの `~/00_Workspace/10_開発/プロジェクト/voice-minutes-pipeline/` を実行元としていました。現在の実行先は切替時に再確認します。LaunchAgentの`WorkingDirectory`と`ProgramArguments`が実際の実行元です。旧確認・訂正用worktreeからサービスを起動しないでください。

## 確認・訂正機能の廃止

2026-10-26の合意により、録音から議事録のNotion保存までを基本運用とします。旧Notion確認画面や試験用iPhoneショートカットへ入力しても、その回答・訂正は取り込みません。完成済みの議事録は訂正を理由に作り直しません。

旧`[memory]`設定と`memory_*`表が残っていても、この版は確認・訂正ワーカーを持たず、その処理を再開しません。旧表や未反映の依頼は履歴として保持します。原音・文字起こし・議事録・Notionの既存ページは削除しません。[復帰設計](../work/specs/2026-10-26-issue-unassigned-basic-pipeline-rollback-design.md)を参照してください。

## 状態確認

2026-10-28に[日本語タイトル修正の本番反映](../work/archives/2026-10-28-japanese-title-and-approved-record-cutover.md)と単一workerの再開を確認した。以前の待機3件は利用者の再開承認を受けている。現在の未完了件数と工程は以下の`status`および工程ログで確認し、過去の保留値を再設定しない。新しく同期される録音も通常運用の対象になる。

Minutes内部の進捗と処理時間は[工程記録](processing-metrics.md)で確認します。SQLiteの`stage`とは測定範囲が異なります。

```sh
./scripts/vmp status
./scripts/vmp healthcheck --remote
./scripts/vmp service status
```

| stage | 意味 |
|---|---|
| queued | ハッシュ検証済み、ローカル音声確保済み |
| transcribed | 旧ASR完了。保存済み議事録があれば再利用し、なければMinutes生成へ進む |
| summarized | 会話記録の生成完了、Notion待ち。旧形式は要約完了 |
| publishing | ページ作成・詳細の分割保存・読み返し中。成否不明の書き込みは照合を継続 |
| done | 保存済み公開結果を維持し、再生成・再投稿しない |
| local_done | 旧privateの完了状態。新しい生成・公開へ進めない |

`attempts`、`error_code`、`blocked`も確認できます。最大12回失敗すると、その録音を停止して他の録音を処理します。`publishing`は二重作成せず照合を継続します。

`waiting_sources`は観測した未取り込みsourceの件数で、同期中・安定待ち・入力の検証待ちなどを含みます。原音のファイル名や内容はstatus・通常ログへ出しません。JPR入力ではFinderで日付フォルダ内の単一の`.m4a`を確認します。旧marker入力だけは音声と`.ready.json`の組を確認します。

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

## 文字起こしモデル

このMacではWhisper large-v3を選択しています。モデルの指定はApplication Support配下の `voice-minutes-pipeline/minutes-config.toml` の `[transcription].model`、重みの保存先は同じ節の `model_path` です。`healthcheck` の `speech_model_installed` は、選択中のモデルを確認します。

設定を変えても、完成済みの文字起こしやNotionページは自動では変わりません。再作成する場合は元音声から別領域で認識し直し、以前のASR部分キャッシュを混ぜず、新しい記録を検証してから既存ページへ反映します。2026-10-24の2件については [検証記録](../work/verification.md) を参照してください。

## エラー別の対応

| error_codeなど | 対応 |
|---|---|
| command_unavailable | Minutes/Codex/ffmpegの実行パスをconfig.tomlで確認 |
| command_exit_* / command_timeout | モデル・認証・ネット・利用枠を確認。原因修正後retry |
| resource_memory_pressure / resource_memory_status_unavailable | 空きメモリ不足、OSの圧迫、または状態取得失敗のためASRを待機。通常の失敗回数を増やさず300秒以上待ち、自動再試行する。既存設定の保護を無効にして強行しない |
| minutes_invalid_json | 設定済みの変更版Minutesによる`process`の出力と`get <meeting.md> --json`の契約を確認 |
| invalid_audio / empty_transcript | 原音が再生可能か、途中保存や無音かを確認 |
| record_invalid_part / record_invalid_contract | 旧v2成果物を公開する互換経路で契約の不整合を検出。旧JSONを勝手に編集・再生成せず、バックアップと公開状態を確認する |
| record_source_mismatch | 旧v2成果物の再公開時に、保存済み文字起こしと由来情報のハッシュが一致しない。別録音のJSONを流用せず、バックアップと公開状態を確認する |
| notion_append_unconfirmed | 詳細追記の成否不明。未確認の追記を再送せず、Notionの内容とマニフェストの照合を継続する |
| notion_content_mismatch / notion_manifest_changed / notion_manifest_invalid | 投稿先の内容や凍結した投稿計画が変わっている。自動上書き・削除・二重追記はしない。ローカルのマニフェストとNotionページを確認する |
| notion_manifest_missing | 新形式の保存途中なのにマニフェストがない。既存ページを自動で引き継がず、バックアップを確認する |
| codex_chatgpt_login_required | 専用認証がAPIキー方式になっているため停止。下記手順でChatGPT認証へ変更 |
| notion_http_401 | set-tokenで接続トークンを更新 |
| notion_http_403 / 404 | 会話ログへの接続許可、Data Source ID、Notionのブロック上限等を確認 |
| notion_http_400 | プロパティ名・型が変わっていないかを確認 |
| notion_rate_limit | Retry-Afterを守って自動再試行。該当接続全体のキューを待機 |
| notion_write_unconfirmed / publishing | 下記の成否不明対応へ |
| worker_busy_stop_service_first | 先にservice stopを実行 |
| ingest_pending type=OSError errno=11 | iCloudの未ダウンロードファイルをプロセスが読み出せない可能性。現行ワーカーは起動時にプロセス限定の材料化ポリシーをONにする。更新後は通常ターミナルでservice restartし、worker.logのicloud_materialization new=2を確認。Finderのminutes-inboxに「ダウンロード済みを保持」を設定することも推奨 |

## Codex認証の更新

稼働中の認証を更新する場合は、先に`./scripts/vmp service stop`で停止する。初回セットアップでは停止・起動を行わず、次のログインだけを実行する。

```sh
CODEX_HOME="$HOME/Library/Application Support/voice-minutes-pipeline/codex" codex login
```

稼働中の認証更新を終えたら`./scripts/vmp service start`で再開する。初回の起動は[セットアップの最終段階](setup.md#5-jpr入力へ切り替えて起動を確認する)まで待つ。

トークンや認証JSON、実会話の全文をチャットやIssueへ貼り付けないでください。

## Notion保存の成否が不明な場合

新形式は `summaries/<処理ID>.publish.json` に、保存予定の内容、送信単位、確認済みのブロックと進捗を保持します。このファイルを削除して最初から投稿し直すことはしないでください。正常な再開は既存の `retry` とサービス再起動で行います。

ページが見つかっても詳細が保存途中なら `publishing` のままです。確認できた部分を重ねて送らず、未送信の続きを保存します。送信を開始した部分が見つからない場合も未保存と即断せず、確認待ちになります。Notionを手動編集して内容が一致しなくなった場合は、自動で修復しません。

作成中のページには「記録を整理中」と表示します。全内容の読み返しが終わるとその表示を外します。本文には発言ID・原文ID・録音位置を出しません。内部の原文対応は、同じ処理IDのローカルJSONに保持します。

作成開始前にSQLiteへ `publishing` を保存します。その直後のクラッシュ、タイムアウト、5xxは、Notion側で成功している可能性があります。
以後、処理IDでページを検索します。旧形式は見つかればdone、新形式はさらに内容を照合します。見つからない間は新規作成しません。

Notionには処理IDへの一意制約や、この実装で検証済みの作成用冪等キーがありません。したがって**絶対に二重投稿しないことと、すべての成否不明状態から無人で再作成することを同時には保証しません**。書き込み直前にクラッシュしただけの場合も確認待ちに残り得ます。

十分な時間を置いてNotion上で処理IDのページがないことを確認し、本当に親ページが未作成なら次を実行します。新形式でも、親ページが存在せず詳細追記を開始していない場合だけ作成を再許可します。既存ページへの成否不明の追記には使用できません。コマンド側でも再検索しますが、遅れて反映される書き込みとの競合リスクは残ります。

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

保存先は**dataの外にある新規フォルダ**を指定します。原音・新旧成果物・投稿manifest、nativeのprivate状態、整合したSQLite、元/実効設定、必要template、使用binary・library・build sidecarとSHA-256一覧を保存します。modelsとCodex認証は含めません。Keychainもexportしません。LaunchAgentは切替時に別途退避します。

復元確認・実パスの変更・モデル再取得・未完了ジョブの引継ぎは[切替手順](minutes-cutover.md)に従います。native snapshotやDB内の絶対参照は自動で書き換えません。切替後の公開状態を保持し、過去DBへ上書きして戻さないでください。

## ログ・保持

worker.logは5MB×最大5ファイル。外部コマンドの生ログや会話本文は記録しません。launchdの標準出力・エラーログは通常空で、起動失敗だけを確認します。
自動削除はありません。容量が増えた場合も原音を勝手に消しません。将来削除ポリシーを導入する際は、完了・バックアップ・privateの扱いを決めてから追加します。
