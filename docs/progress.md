# 作業引き継ぎ

## 最新：JPRの約2時間録音がNotionまで完了

本人がhealthcheckを実行後、処理ID先頭3d64811702d1がdone、attempts=0、error_codeなし。Notionを処理IDで照会しページ1件を確認：https://app.notion.com/p/403d2916bbfe8163a38ec7bb511e8cc4 。ローカル原音のffprobeで7254.229333秒（2時間00分54秒）。JPRからの受信・ローカルASR・構造化要約・Notion投稿まで長音声の実経路が成功した。本文・全文は記録しない。worker.logでは17:13:10 JSTに投稿成功、17:13:18にワーカー再起動・材料化1→2。現在のheartbeatも更新中、取り込み待ち0。

最初のJPRテスト83e4afc074fbはsummarized、command_timeoutの既往でattempts=9、blocked=0。次回自動再試行は2026-10-24 17:32:04 JST。Notion検索ではまだ0件。投稿済みと誤案内しない。認証が通る状態になったので、次回照会時にこの1件の完了も確認する。毎日の手動転送は不要な経路になったが、ロック前後の明示テスト、MacのOS再起動・オフライン復旧、Git等の残項目は引き続き区別する。

## 最新：JPR設定反映・ASR/要約成功、Keychain読取待ち

本人がuse-jprを実行。実configのinboxがJPRのDocuments、input_mode=jpr、jpr_since=2026-10-24T14:03:18+09:00、cloud_enabled=trueになったことを確認。14:25:10 JSTに新PID13835で起動し材料化1→2。60秒安定化後14:26:26に実録音83e4afc074fbを自動取り込み。ASR・Codex要約は完了しstage=summarized。取り込み待ち0。

14:27:09にcommand_timeoutで再試行待ち。summarized段階でrun_privateを呼ぶのはNotionClient.tokenのsecurity find-generic-password（timeout30秒）なので、Keychain読取の応答待ちと切り分け。トークン自体や会話本文は出力していない。Notionで処理ID検索は現時点0件。本人の通常ターミナルで./scripts/vmp healthcheck --remoteを実行し、Keychainダイアログが出たらsecurityの該当トークン読取を「常に許可」してもらう。手動でページを作って重複させない。許可後は既存要約を再利用して自動再試行できる。

## 最新：JPR保存先を確認、対応実装済み、本人の設定切り替え待ち

前回の確認後、MacにiCloud~com~openplanetsoftware~just-press-record/Documentsが出現し、2026-10-24/14-03-18.m4a（131798 bytes）を確認。本人は既に録音・iCloud保存済みであり、追加の録音や同じ設定確認を依頼しない。

voice_minutes/jpr.pyを追加。日付フォルダの読取専用走査、開始日時以降の選択、最短60秒安定化、完全なMP4コンテナ＋末尾JPR2＋ffprobe検証、コピー前後一致、SHA256による既存キュー接続。同じ処理済みパスの編集は新規投稿しない。input_modeの既定は旧markerのまま。JPR2は観測形式でありアプリ公開の完了保証ではないため、長時間録音中の実機確認が必要。

./scripts/vmp use-jprを実装。実パスへinboxを変更し、input_mode=jprと最新録音の開始日時を設定、元configを退避してservice restart。再実行時は開始日時を保持し、認証・cloud_enabledなどは変更しない。ローカル実音声を一時データ領域へ取り込む検証で1ジョブqueued、ffprobe 8.597333秒。ASR・クラウド送信はこの検証では行わず一時コピーは破棄。全50テスト・ruff check/format check成功。

開発環境からuse-jprを試したがホームのconfig書込がPermissionErrorで拒否され、実設定は旧inboxのまま。本人の通常ターミナルで./scripts/vmp use-jprを一度実行してもらう必要がある。切り替え後、今回の実録音からNotionまでを確認する。Git初期化等の従前の未完了も残る。

## 最新操作：Just Press Recordで録音済み、同期先の出現待ち

本人がJust Press Recordで保存し、監視先の切り替えを依頼。追加購入の相談は不要。MacのMobile Documentsコンテナ一覧、CloudDocs直下、CloudStorageを調査したが、Just Press Record/Open Planetに対応する保存先はまだ見えていない。現行configのinboxはminutes-inboxのまま維持し、存在未確認のパスへ切り替えていない。公式FAQはアプリ内Settings→Storage Location→iCloud Drive、およびFiles内iCloud Drive/Just Press Recordの確認を案内している。本人のiPhone側でこの初回設定・保存先確認が必要。

JPRのファイルには現行のready.jsonがないため、同期先が見えたらファイル構造と完了判定を確認し、専用入力アダプタと設定切り替えを実装する。パスだけ変更して動作すると案内しない。通常の録音は自動同期、新規テストだけを取り込み、過去音声を一括送信しない。

## 最新方針：専用録音アプリへの切り替え調査

本人がロック前後のテストを行ったが、新規音声はiPhoneのminutes-inboxにも存在しないと報告。現在のShortcuts録音・保存経路はロックUX要件を満たしていない。recording-ux-research.mdに公式仕様・このMacの調査・未検証事項を整理した。

仕様の根拠が最も明確な候補はJust Press Record（調査時買い切り1,100円、現製品に月額なし）。ロック後の録音継続・iCloud Drive自動同期を開発元が明記。内蔵文字起こしはApple側処理の可能性があるため使わず、認識権限を許可しない録音専用運用を実機検証する。購入は未承認・未実施。無料候補は純正ボイスメモ→Mac同期。このMacには読取可能なアプリ内部録音フォルダとDBが存在するが、非公開形式・同期/完了判定に依存するため未実装。過去の録音を自動送信しないこと。

## 最新状態：iCloud自動取り込み修正の実動作確認、ロック録音の全長に疑問

2026-10-24 11:42〜11:43 JST。本人がservice restartを再実行。worker.logにicloud_materialization old=1 new=2、続いてingested id=621c75704d85を確認。開発プロセスで音声・マーカーの本文を事前読取せず、常駐ワーカーが未ダウンロード状態から自動取り込み、ASR・要約・Notionまで完了。新PID97373。5ジョブともdone、追加分attempts=0/error_codeなし。Notionの処理ID検索は1件。

今回ページ：https://app.notion.com/p/403d2916bbfe81f09edaf0059d2825ca 。本文が要約のみであることをコネクタで確認。実会話の内容はこの文書へ転記しない。

重要：受信音声のffprobe結果はAAC/44100Hz/2ch/270frames、streamとformatとも6.269388秒。文字起こし31文字・1セグメント。本人申告の約20秒とは差があるため、画面ロック中に最後まで録音できたとは扱わない。ロックで停止したのか、申告が概算だったのか等は未確定。次の確認は「ロック前です」→画面ロックしたまま20秒待って「ロック後です」→解除して停止という、前後を判別できるテスト。

## 修正反映前の記録

2026-10-24 JST。本人が画面ロック中に約20秒話したと報告。新しい音声（処理ID先頭621c75704d85、142223 bytes）と119 bytesのready.jsonが到着。6分以上取り込み待ち、両方のst_flags=0x40000060でSF_DATALESS。今回は検証前に内容を読んでダウンロードを促すことはしていない。過去4件の成功だけで新規ファイルの無人取り込みが確認できたとは扱わない。

macOSの公開setiopolicy_np/getiopolicy_npとローカルman・sys/resource.hを確認。材料化OFFの子プロセスで実マーカーの1 byte読取がerrno=11で失敗し、SF_DATALESSが残ることを再現。voice_minutes/macos.pyにプロセス限定のIOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES=ONを追加し、CLIのワーカー起動時に適用。OS/TCC/sandboxのアクセス権を広げず、ファイルやグローバル設定も変更しない。取り込み失敗ログには本文・ファイル名を含まず例外型とerrnoだけを追加。

実Darwin子プロセスのポリシーOFF→ONを検証する回帰テストを追加。修正前失敗→修正後成功。全45テスト、ruff check/format check成功。既存テストのSQLite未close ResourceWarningは残っている。

開発環境からのservice restartはmacOSにNot privileged to signal service.で拒否された。代替のkillやUI経由の実行はしない。本人の通常ターミナルで./scripts/vmp service restartが必要。録音し直し不要。反映後、worker.logのicloud_materialization old/new、新規音声の自動取り込み・実録音時間・要約・Notion1ページを確認する。今回の音声はまだASR/要約未完了。

## 前回状態：短いiPhone実録音4件のE2E成功

再確認でlaunchdがrunning、全4ジョブがdone、取り込み待ち0・エラー0。最初の録音のNotionページはhttps://app.notion.com/p/402d2916bbfe812d9e93ce07293c0e95 。コネクタから取得し、会話ログ配下の完成要約のみであることを確認。4つの処理IDでNotionを集計し、各1ページを確認。常駐のCodex要約とKeychain→Notion RESTも実動作を確認できた。

確認開始時の追加3録音は取り込み待ちだったが、音声・マーカーは存在し形式とハッシュは正常。調査中に全件取り込まれ、要約・Notion保存まで完了。開発プロセスによる読取がiCloudのダウンロードを促した可能性はあるが、待機原因は断定しない。初回設定としてminutes-inboxの「ダウンロード済みを保持」を案内する。

次の本人操作はiPhoneで上記ページを開いて内容確認。その後、画面をロックした状態を含む30〜60秒の録音を行い、録音継続と自動保存を確認する。長時間・Mac再起動・オフライン・モデル比較・private版・Gitは引き続き未完了。

## サービス修正時の記録（復旧前）

本人が`enable-cloud --optout-confirmed`を実行済み。cloud_enabled=trueを確認。学習オプトアウトを再確認させる必要はない。Notionトークンの常駐からの読取・REST疎通はまだ未確認。制限付き開発セッションのKeychain読取失敗だけで未保存と断定しない。

続く旧`service restart`のbootstrapがエラー5で失敗し、サービス登録が消えている。plist構文・所有者・実行パスは正常。旧bootout→即bootstrapを登録維持のSIGTERM＋KeepAliveへ修正。未登録時のbootstrapには上限20秒のEIO再試行、失敗時の対象限定診断、`service diagnose`を追加。追加6テストは修正前4件失敗→修正後全件成功。uv環境の全44テストとruff checkが成功。

修正後の開発セッション内startもエラー5。launchd詳細ログはsandboxにより取得拒否。次の操作は本人の通常ターミナルで`./scripts/vmp service restart`。失敗時には診断情報も表示される。登録解除との競合が唯一の原因とは断定しない。管理者権限・データ削除・無根拠な権限拡大は行わない。

iPhone実録音（処理ID先頭2fbd3c9633aa）の音声・文字起こしは残っている。stage=transcribed、attempts=0、error_codeなし。録り直し不要。サービス復旧後、同じ文字起こしを使ってCodex→Notionの実E2Eと重複件数を確認する。Git・iPhoneロック長時間・実再起動・モデル比較・private版は引き続き未完了。

## 過去の作業記録

2026-10-23。ユーザー仕様は会話内の依頼、設計・計画はdesign.md。

- 環境調査：完了。iCloudの存在確認と同期の実機確認は区別。
- 基本アプリ：実装済み。Minutesのtranscribeを再利用。独自ASR・Webサーバー・API課金なし。
- 信頼性：ハッシュ完了マーカー、SQLite、独立段階、再試行、投稿成否不明照合、privateの永続指定、停止時子プロセス終了を実装。
- 導入：修正版をユーザーが実行済み。uv環境、Application SupportのMinutes 0.30.10・Whisper medium・Silero VAD、専用Codex認証を確認。launchd running、heartbeat更新、エラーログ空。クラウドはfalseのまま。
- Notion：DBとData Source作成済み、接続確認ページ1件。ローカル用接続トークンは未設定。
- iPhone：Macのアプリ内に「会話を記録（テスト用）」をネイティブ作成し、音声とSHA256付きマーカーをminutes-inboxへ保存する設定を完了。共有ファイルshortcuts/Record-to-Notion-test.shortcutを書き出し。iPhoneへの同期・実行はユーザー待ち。private版ネイティブ作成は未完了。
- 検証：uv環境で38テストとruff通過。statusを読み取り専用へ修正。本セッションの直接ASRはMetalメモリ確保失敗でsignal 11。LaunchAgent上の実ASRはiPhoneテスト録音待ち。実LLM/Notion RESTはまだ未検証。
- レビュー：独立レビューの重要指摘を再現テストで修正。実機境界は未評価。
- Git：初期化が拒否されたため未初期化。gitignoreと初期化コマンドを用意。

次の作業：iPhoneの「会話を記録（テスト用）」で10〜20秒録音→音声とready.jsonの同期、launchdのASR結果を確認。続いてsetup.mdのNotion認証・学習オプトアウト確認とクラウド有効化を本人が実施し、E2Eへ進む。ロック・長時間、再起動・オフライン復旧、重複投入も実検証する。

追記：ユーザーのiPhone画像でショートカット同期を確認。実行時にminutes-inboxの「有効なファイルプロバイダがURLから見つからない」エラー。Mac受信キュー0件。iPhoneの編集画面で2つの「ファイルを保存」の保存先をiCloud Drive/minutes-inboxへ一度ずつ選び直す必要がある。Mac側で再設定してもiPhoneのアクセス参照は修復できないため、本人の初回操作待ち。

20:36の追記：ユーザーがiPhoneで保存先を再選択して録音。音声とready.jsonがMacへ自動到着、SHA256一致、launchdからWhisper mediumの実ASR成功。処理ID先頭2fbd3c9633aa、stage=transcribed、attempts=0、error_codeなし。日本語33文字・セグメント1件。全文を文書やログへ記載しない。開発セッションの直接Metal実行失敗と本番launchdでの成功は区別する。

現在の次工程はNotionトークンのKeychain登録、ChatGPTの学習オプトアウトを本人が確認し、クラウドを有効化してservice restart。待機中の文字起こしを再利用してCodex→Notionを検証する。録音し直す必要はない。

Notion作成画面をブラウザに用意し、コネクト名voice-minutes-pipelineと認証方法APIトークンまで入力済み。作成ボタンは開発者規約への同意を伴うため押していない。タブ1218651は本人操作用に保持。作成→会話ログDBへの接続許可→通常ターミナルの./scripts/vmp set-tokenで非表示入力、の手順。トークンをチャットへ貼り付けるよう依頼しない。ChatGPTオプトアウト未確認、cloud_enabled=falseを維持。

更新：本人がNotion接続を作成し、APIトークンを保持済み。接続ID402d2916-bbfe-81b2-8c2b-002746a2dbf0、workspace a5e5c311-a997-4bc6-b040-fbfd1820c3ef。コンテンツへのアクセスは最初0件。アクセス編集で会話ログDBだけを手動選択済み、親の自分のメモ帳は未選択。「保存する」は新しいアクセス権の付与なので本人に操作依頼。ブラウザ1218651を保持。次に本人が./scripts/vmp set-tokenでKeychain保存、ChatGPT学習OFF確認後enable-cloud --optout-confirmedとservice restartを実行する。まだトークンをツールやチャットへ取り込んでいない。

設計上の判断：mediumを暫定採用／Notion成否不明時は自動再作成しない／通常音声の全文はCodexに送るがNotionは要約のみ／private指定は送信前に優先、送信済み内容を後から取り消す仕組みはない／Macスリープ中の処理・iPhoneプッシュ通知は初期版の保証対象外。
