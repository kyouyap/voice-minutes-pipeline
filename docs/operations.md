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
| summarized | 会話記録の生成完了、Notion待ち。旧形式は要約完了 |
| publishing | ページ作成・詳細の分割保存・読み返し中。成否不明の書き込みは照合を継続 |
| done | 新形式は全内容の読み返しまで完了。旧形式はページID・URL確定 |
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

## 文字起こしモデル

このMacではWhisper large-v3を選択しています。モデルの指定はApplication Support配下の `voice-minutes-pipeline/minutes-config.toml` の `[transcription].model`、重みの保存先は同じ節の `model_path` です。`healthcheck` の `speech_model_installed` は、選択中のモデルを確認します。

設定を変えても、完成済みの文字起こしやNotionページは自動では変わりません。再作成する場合は元音声から別領域で認識し直し、以前のASR部分キャッシュを混ぜず、新しい記録を検証してから既存ページへ反映します。2026-10-24の2件については [検証記録](verification.md) を参照してください。

## エラー別の対応

| error_codeなど | 対応 |
|---|---|
| command_unavailable | Minutes/Codex/ffmpegの実行パスをconfig.tomlで確認 |
| command_exit_* / command_timeout | モデル・認証・ネット・利用枠を確認。原因修正後retry |
| minutes_invalid_json | Minutesのバージョンと `transcribe --json --language ja` の契約を確認 |
| invalid_audio / empty_transcript | 原音が再生可能か、途中保存や無音かを確認 |
| codex_invalid_schema | 利用モデルとCLIを確認。再試行後も続く場合、原音と出力JSONをローカルで確認 |
| record_invalid_part / record_invalid_summary / record_invalid_contract / record_invalid_reconciliation | 詳細の欠落・重複・参照不正・推測された名前や期限などを受理しなかった。原文と検証済みのチェックポイントを保持して再試行する。不正な生成結果は再利用せず作り直す |
| record_source_mismatch | 新形式の記録が対象の文字起こしと一致しない。別の録音のJSONを流用せず、原文とキャッシュを確認する |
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

Codexログイン更新：

```sh
./scripts/vmp service stop
CODEX_HOME="$HOME/Library/Application Support/voice-minutes-pipeline/codex" codex login
./scripts/vmp service start
```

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

保存先は**新規フォルダ**を指定。原音・文字起こし・要約・SQLiteバックアップ・設定を保存します。モデルとCodex認証は含めません。トークンはKeychainからエクスポートしません。

移行時：コードを移す→installをno-startで実行→データとSQLiteを復元→config内の各パスを新Macに合わせる→Notion接続とCodexに再ログイン→モデルを再取得→healthcheck→service start。
SQLite内の音声参照は`audio/`内のファイル名なので、データディレクトリを移動しても引き継げます。

## ログ・保持

worker.logは5MB×最大5ファイル。外部コマンドの生ログや会話本文は記録しません。launchdの標準出力・エラーログは通常空で、起動失敗だけを確認します。
自動削除はありません。容量が増えた場合も原音を勝手に消しません。将来削除ポリシーを導入する際は、完了・バックアップ・privateの扱いを決めてから追加します。
# 人物・用語の記憶

録音の置き方は従来どおりです。`memory setup` が作るNotion「会話の記憶」の「確認待ち」で、抜粋と候補を読んで「回答」に名前・呼び名や正式表記を入力し、「反映する」をチェックします。通常は300秒以内に回答をローカルへ受け付け、音声処理の空き時間に声の採用と記録の更新を順に実行します。反映先の既定は「今回と今後」。声の見本として採用するのは、確認行に表示した発言だけです。

人物の名前を確認しても、職業・関係などの推測は別の候補のままです。「人物情報」の確認には「はい」か「いいえ」で回答します。声の品質が足りないと、人物の確認は残り、声の採用だけが品質待ちになります。「保留」「わからない」でも回答できます。回答を書き換えると以前の声や用語規則を取り消し、元の文字起こしから再処理します。元音声の再認識はしません。

新しい訂正は「確認待ち」に行を追加し、種類「訂正依頼」、対象の会話、回答を指定します。単語は `使用 → 仕様` の形式で、抜粋には対象の原文の発言を入れます。人物の表記変更は人物を選んで `名前：正しい名前`、声の取消は人物を選んで `声を取り消す`、辞書規則の取消は用語を選んで `用語を取り消す` と記入します。受信後に根拠を付けた新しい確認行を作るので、その内容を確認して回答します。人物表記の変更は同じ人物の名前の変更であり、別人への付け替えは発言の人物確認から行います。対象や意味を一意に決められない依頼は「再確認」となります。

過去の会話も対象にする場合は、確認行に対象と条件を固定できたものだけを更新します。任意の全履歴への一括適用はしません。更新は元のNotionページとURLを保ち、保存済み本文と一致する機械生成部分だけを置き換えます。手入力や競合を検出した場合は更新を止め、元本文を残します。

## 導入・状態確認

```sh
uv run --locked python -m voice_minutes memory setup
# 親ページの接続を広げず、作成済みの専用ページだけを接続する場合
uv run --locked python -m voice_minutes memory setup --root-page-id PAGE_UUID
uv run --locked python -m voice_minutes memory status
uv run --locked python -m voice_minutes memory seed RECORDING_ID RECORDING_ID
```

`seed` は既存ASRの再利用を予約します。完了は `memory status` の `seed_jobs` で確認します。既存の会話本文や声の登録を、人の回答なしに変えません。重い処理は常駐ワーカーの既存ロック内で一つずつ実行します。`memory setup` は専用ページと3つの表を作成・検証するだけで、モデルのダウンロードや自動名付けの有効化はしません。

設定の `[memory] collect_enabled=true` は新しい録音から候補を蓄積します。`enabled=true` は、測定済みの `voice_policy_path` があるときだけ声の自動照合を使います。両方とも既定はfalseです。初期の候補収集は前者だけを有効にして始められます。`bridge_bin` は `scripts/build_minutes_bridge.py` がインストールした実行ファイルへ設定します。Whisperのモデル選択は既存の `minutes-config.toml` を保ち、話者処理の追加でlarge-v3を常駐させません。

複数の確認行へ「兄」など同じ呼び名を回答した時、すでに同名の人物が登録されていれば新しい確認行を作ります。候補の「登録済みの兄」か「別の人として『兄』を登録」に相当する表示をそのまま回答してください。名前だけで別人を自動統合したり、確認済みの同名人物を黙って増やしたりしません。確認対象と声の範囲は、その行に表示した発言のままです。

回答を元の表記へ戻した場合も新しい訂正として処理し、人物の名前変更では確認済みの人物対応を保って表示名を更新します。完了済みの行は定期取得で受付中へ戻りません。非公開になった会話や停止した訂正は、他の会話の訂正を止めません。声の登録直後にプロセスが止まった場合は、native側の永続的な登録キーで副作用を照合し、非公開・失効済みの回答に由来する見本を、次の通常照合前に取り消します。この復旧には元音声やモデルの再読み込みを使いません。

macOSではWhisperと話者モデルの開始前に端末全体のメモリを確認します。既定は空き20%以上かつ通常のメモリ圧力で開始し、処理中は5秒ごとに確認、空き15%未満または圧力上昇なら自身の子プロセス群を停止します。状態を取得できない場合も開始を見送ります。`[processing] resource_*` で調整できますが、他アプリによる急な使用増加やOS障害まで防げる保証ではありません。Dockerなど他アプリを自動停止する処理はありません。

`resource_memory_pressure` / `resource_memory_status_unavailable` は少なくとも5分待機し、通常の再試行回数を消費しません。完了済みASRや30分単位のチェックポイントは保持します。常駐サービスを再開する前に `memory_pressure -Q` と `sysctl kern.memorystatus_vm_pressure_level` を確認し、端末が逼迫している間に繰り返し推論を起動しないでください。

## 声の評価と復旧

人が確認した正解ラベルをGit外へ保存し、見本・閾値調整・評価を録音単位で分けます。評価用JSONは `{"human_verified":true,"labels":[{"recording_id":"…","source_id":"…","person_id":"…またはnull","partition":"tuningまたはevaluation"}]}`。nullは登録済み人物ではない話者です。source_idは運用者がローカル評価で使うもので、普段読むNotion本文には出しません。

```sh
uv run --locked python -m voice_minutes service stop
uv run --locked python -m voice_minutes memory evaluate /private/labels.json --output /private/report.json
uv run --locked python -m voice_minutes service start
```

見本の録音は実際の有効な人手確認から取得します。調整・評価それぞれに2録音以上、既知人物と未登録人物の発言を5件以上ずつ必要とします。調整と独立した評価で誤名付けがある、または正しい識別がない場合は有効化できません。小さい評価の観測値であり精度保証にはなりません。評価コマンドは設定を自動変更せず、不足時には `insufficient_data` と理由を残します。

導入前はSQLiteのbackup APIで状態を退避し、設定とLaunchAgentのplistも保存します。音声・ASR・原文、`memory/`、`revisions/`、`publish/`、`summaries/` を削除しないでください。旧版は `[memory] enabled=false, collect_enabled=false` にして退避したplistへ戻せます。作成済みのNotionページやローカル履歴はそのまま保持できます。local-onlyへ変更した録音は以降のAI・Notion送信から除外され、その録音を根拠にした声も次の解析前に失効します。過去に送信済みの内容を外部から自動消去する機能ではありません。
