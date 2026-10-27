# 2026-10-27 常駐workerのBackground制限による話者分離の期限切れ（Issue #13）

同一の約2時間音声を、同じ話者分離プログラム・設定で隔離計測した。`Background`指定だけで900秒の期限切れを再現し、修正候補の`Standard`区分を使う一時LaunchAgentでは169.97秒で成功した。新規導入用のLaunchAgent生成値を`Standard`へ変更した。**本番のplist・workerと既存Notionページには反映していない。** [Issue #13](https://github.com/kyouyap/voice-minutes-pipeline/issues/13)の修正PRで最終検証したHEAD・チェック結果を管理する。

| 実行条件 | FFmpeg変換・私有保存 | 区間検出 | 話者分離の全体時間 | 結果 |
| --- | ---: | ---: | ---: | --- |
| 通常の直接起動 | 19.63秒 | 26.17秒 | 108.44秒 | 成功、7ラベル・1,335区間 |
| 同じ起動に`taskpolicy -b`を追加 | 406.91秒 | 140.26秒 | 900.19秒 | `worker_timed_out`。特徴抽出・分類の終了前に期限到達 |
| 修正候補の`Standard`を一時LaunchAgentで実行 | 81.47秒 | 26.18秒 | 169.97秒 | 成功、7ラベル・1,335区間 |

OSの`Background`制限が音声変換とCPU処理を遅らせ、固定期限内に結果を返せなくすることを確認した。`Standard`もmacOSの既定相当の実行制限を使い、アプリ相当の`Interactive`にはしない。定義の省略でも既定相当だが、常駐処理と`Background`指定を混同して戻さないよう値を明示する。モデル・並列度・期限の変更や子プロセスごとの独自優先度制御は追加しない。

計測は本番のMinutes固定ソースと3パッチを基にした私有release probeで、`minutes-core`の`diarize` featureと公開APIを使った。固定stageと所要時間だけを追加記録し、900秒期限・各1thread・既存legacy ONNXモデルを維持した。probeのSHA-256は`ecfb52e4c168e7839a278fa569dd40b6c7253fb548f97ff1031d03607f0e543f`。実音声・設定・詳細記録はGit外の私有計測先へ保持した。

この比較はASR・Codex生成・Notion公開を通さない話者分離単独の実測であり、修正後の全処理・継続運用の時間保証・話者数や名前の精度評価ではない。取得数はアルゴリズムのラベル数であり、実際の人数と一致することを検証した値ではない。

12ジョブ（完了9件・保留3件）、metaを除くSQLite全18表、稼働データの原音・成果物380ファイルのSHA・mtime・権限、設定・既存plist・導入済みbinaryが不変であることを確認した。本番workerのPIDも維持した。検証用LaunchAgentは終了・登録解除済み。既存環境へ適用する場合は[切替手順](../operations/minutes-cutover.md#設定変更と起動確認)に従い、利用者の切替指示を受けて`ProcessType`だけを変更する。

追加したplist契約テストは修正前に1件失敗、修正後に1件成功した。別の合成CPU処理でも、一時LaunchAgentの`Standard`区分が優先度20で動作し、検証後に登録解除されることを確認した。最終の必須検査・独立レビュー・公開状態は対応PRを根拠とする。業務フロー、保存・再開、privacy境界は変更せず、既存運用内の実行区分の修正に閉じるため新ADRは作成しない。

---

# 2026-10-27 工程記録の本番反映と通常workerの復旧

利用者の依頼により、観測性の修正をmainへ統合・pushし、変更版Minutesと主checkoutのworkerを起動した。単一worker・heartbeat・SQLite整合性・Notionの読取り接続を確認した。完了9件を維持し、待機3件だけを既存の保留フラグで停止した。865成果物とNotionの既存9ページは切替前後で不変だった。

退避と別領域での読取復元を確認済み。実録音の再処理やNotion書込みは実施していない。版・退避先・検証範囲は[切替記録](archives/2026-10-27-observability-cutover.md)を参照する。以下は作業時点の履歴である。

---

# 2026-10-27 長時間音声の性能調査と工程記録の修正

約2時間の同一音声を、依頼前から開始済みの隔離計測で確認した。文字起こしは31分34秒、話者分離は1分50秒で終了し、分離は成功した。前回900秒待機の直接原因は再現できていない。実測条件・比較案・検証の詳細は[性能調査](archives/2026-10-27-long-audio-performance.md)を正本とする。

工程記録と話者分離の失敗理由保持を`fix/long-audio-observability`へ実装し、Python223件、native core no-default2059件、diarize有効対象14件が成功した。Ruff、mypy、nativeの形式・patch検査、本番同featureのarm64 release build、独立最終レビューを確認した。

通常workerは利用者の指示による停止を維持し、計測用プロセスも終了した。本番のbinary・設定、SQLiteのジョブ状態、既存成果物・Notionページは変更していない。**主checkoutへの統合・push・本番導入は未実施**。精度の比較・採点も実施していない。以下は各作業時点の履歴である。

---

# 2026-10-27 mainのpushと新方式の起動

利用者の依頼により、mainをGitHubのprivate repositoryへpushし、変更版Minutesによる新workerを起動した。主checkoutの実行コードは`dd001b2`で、常駐PID **44244**、実行先とheartbeatの継続、workerロックの保持を確認した。追加バックアップは作成していない。

- ローカルarchiveのSHA-256とbuild sidecarを照合し、digest付きの別ディレクトリへ変更版Minutesを導入した。起動時の`--version`が切替手順の完全な識別子と一致した。
- Minutes標準の`setup --model legacy --diarization`を実行し、`segmentation-3.0.onnx`（5,983,836 bytes）と`wespeaker_en_voxceleb_CAM++.onnx`（29,292,684 bytes）を取得した。large-v3の選択・ファイルサイズ・mtimeは維持した。
- VMP設定は`processing.minutes_bin`だけ変更し、他の解析済み設定値が一致した。元native設定は変更せず、実効設定の要約をagent、話者分離をpyannote-rsにした。LaunchAgentの実行先を主checkoutのPythonと同じWorkingDirectoryへ揃え、他のplist値は保持した。
- `healthcheck --remote`の全項目が成功。専用ChatGPT認証、音声モデル、Notion tokenの取得と実data sourceのschemaを確認した。認証本文は記録していない。
- 起動後も既存12件はdone、400成果物と旧memory 15表は不変、SQLiteの`quick_check`はokだった。新しい実録音の生成・Notion保存の一連処理と、認識・話者推定の精度評価は実施していない。

起動時のコード・設定と確認結果の詳細は[切替手順](../operations/minutes-cutover.md)を参照する。本節は起動時点の記録であり、現在の稼働状態と実行先は`service status`と実際のLaunchAgentで確認する。

---

# 2026-10-27 mainへのローカル統合

レビュー済みの実装を`main`へfast-forwardで統合した。統合先のPython 3.13.0 / SQLite 3.51.0で判明したDB復元の互換性問題を`9b7c3a0`で修正し、独立レビュー後に統合した。**常駐workerは利用者の指示により停止済み。新方式の起動・実録音処理・Notion実書込み・pushは未実施**。

- 統合先で`uv sync --locked`、pytest **210 passed**、Ruff成功、strict mypy **48 files**を確認した。pytestにはアーキテクチャ・clean wheelの検査も含む。
- SQLite backup API後、退避先だけを`journal_mode=DELETE`にする。元DBのWAL設定・内容・権限・mtimeを保持し、復元先を通常の読取専用接続で検査できる。SQLite 3.51.0 / 3.47.1の両方で対象3件が成功し、復元後のWAL再開も確認した。
- 統合前に旧workerをcommit `8649d3f`の固定checkoutへ一時移設した。最終的にはPID 6872を停止し、launchdの登録解除とworkerロック解放を確認した。LaunchAgentのplistは下記の旧実行先を保持している。
- 設定ファイル、既存400成果物、旧memory 15表の不変とSQLiteの`quick_check=ok`を確認した。元からの`docs/development/python_conventions.md`の編集は、未コミットのまま保持した。作成済みの退避と統合前のstashは残し、追加バックアップは行っていない。

残存plistの旧実行先は`/Users/ogatatakuya/.codex/worktrees/legacy-runtime-before-minutes/voice-minutes-pipeline`。このcheckoutはplistから参照される間は削除しない。新方式を起動する場合は[切替手順](../operations/minutes-cutover.md)でbinary・モデル・設定と実行先を揃える。mainに統合しただけで新方式を起動したとは扱わない。

変更版Minutesのarchiveとbuild sidecarは主checkoutの`.runtime/minutes-final-fix.tar.gz`と隣接ファイルへ保全した。Rust patchとbinary identityは次節の検証済み値から変更していない。

---

# 2026-10-27 最終統合レビュー後の修正検証

任意のnative `source`を必須とする誤判定、成功時のcoverage footerの公開拒否、旧非公開markerの生成直前の反映漏れ、長文統合後の取消し済みToDo等の復活を修正した。独立した最終統合レビューと`c8ff6c9..5549d94`の限定再レビューを完了し、4指摘すべての解消と新規の問題がないことを確認した。**実録音・実Codex生成・実Notion書込み・モデル取得・稼働切替は未実施**。

- nativeのcapture由来`source`は省略可能とし、存在する文字列はそのままsnapshotへ残す。タイトル・種類・日時・所要時間・完了状態・未知の警告の検査を維持した。
- `SummaryCoverage.message`の成功文と、末尾のraw Transcript直前という位置に一致する技術注記だけを表示から外す。snapshotは変更しない。一般の引用・途中の同形引用は引き続き保留し、発言内の同じ語句は保持する。
- 各ジョブの生成前と公開前に旧非公開markerを同期する。A公開中にBのmarkerが到着する二ジョブ試験で、Bの生成・公開が始まらないことを確認した。
- `MEETING_RECORD_V1`の統合結果が決定・ToDo・未決事項・実施表明・参加者の最終値を所有する。部分生成結果の無条件unionを止め、引受けと取消しの両発言は逐語録へ原順で残す。汎用方式の既存保持動作は維持した。

Pythonはpytest **209 passed**、unittest **77 tests / OK**、Ruff成功、strict mypy **48 files**、architecture/packaging **7 passed**、sdist/wheel成功。native要約テストは **131 passed**、`cargo fmt --all --check`とcore/CLIの`cargo check --locked`が成功した。既知のnative core全体のbaseline失敗10件は再実行しておらず、解消済みとは扱わない。

変更したpatchを固定commitから再適用し、新規作業先で既存build scriptを通してrelease buildを完了した。新archiveは`.runtime/minutes-final-fix.tar.gz`、SHA-256 `891090c924c58db25a268d224ce738979c5fbc29f62e5b813d4d6c1ca22cb345`、patch digest `564cc5e58f3d5de7227071843a203a1ea90038a5eca00a4934bfb5687f67c949`。隣の`.build.json`を来歴として保持する。旧archiveは上書きしていない。

隔離した一時HOMEへ実installerで導入し、version/process help/get help、ABI 2と必要10シンボル、既存VMP/native設定・選択モデル・専用/通常認証・公式binaryのsentinel不変、LaunchAgent未作成を確認した。新binaryの実`get --json`でsource省略・標準coverage付きの架空Markdownを読み、`NotionPublishing`とFakeNotionで公開完了・保存snapshot不変を確認した。認識・生成の実行や実外部送信ではない。

切替のbinaryパスとarchiveは[切替手順](../operations/minutes-cutover.md)を参照する。以下は初回実装時点の検証記録であり、最終レビュー修正後のnative identityと検証件数は本節を正本とする。

---

# 2026-10-27 Minutes中心の処理の実装・合成検証

隔離worktree `feature/minutes-centered-pipeline`で新しい生成・公開経路を実装し、架空データによる検証とPython配布buildを確認した。**実録音・実Codex生成・実Notion書込み・モデルdownload・常駐サービス切替は未実施**。独立した統合レビューは親側で行う。

## 合成検証

- `tests/test_process_flow.py::test_minutes_process_restart_publishes_once`はJPR相当の到着、代替ffprobeとMinutesの実プロセス、native成果物保存、既存FakeNotionの追記成功後の応答断、新しいPipelineでの再開を通す。`(process_calls, created_pages) == (1, 1)`、220発言の原順全文、応答階層、ページネーション、manifest完了とDB doneを確認した。実Minutes/Codexによる内容生成の検証ではない。
- `tests/test_backup.py::test_backup_restores_native_and_legacy_artifacts`は別の一時領域へ復元し、原音・旧成果物/manifest・native JSON/Markdown/private状態・設定/template・binaryとsidecarのSHA-256一致、SQLite integrity、元の参照先を確認した。元データの内容・権限・mtime、復元先status実行前後のDB内容・権限・mtimeも一致した。認証とmodelsはコピーしない。設定した独自モデル保存先の除外も検証した。
- 通常installerを代替subprocessで実行し、既存VMP/native設定、large-v3選択モデル、専用/通常Codex認証、Notion先のsentinelが変わらないことを確認した。`setup --model medium --download-only`の維持を検査し、実downloadは行っていない。`process --help`の照合は固定nativeの`--content-type`契約へ修正した。
- backup CLIの二重lockを回帰試験で検出し、CLIだけが既存worker lockを一度取得する契約へ揃えた。旧basic-pipeline回帰のSQLite接続未closeもtracemallocで特定し、明示closeへ修正した。

## 実行結果

| 検査 | 結果 |
| --- | --- |
| `uv sync --locked` | 成功、21 packages resolved / 20 audited |
| `uv run --locked python -m pytest tests` | 196 passed |
| `uv run --locked python -m unittest discover -s tests -v` | 77 tests / OK、最終実行でResourceWarningなし |
| `uv run --locked ruff check src scripts tests` | All checks passed |
| `uv run --locked mypy --strict src/voice_minutes` | 48 source files、問題なし |
| `uv run --locked python -m pytest tests/test_architecture.py tests/test_packaging.py` | 7 passed。全pytestにも含む |
| `uv build` | sdist・wheel成功 |
| `git diff --check` | 成功 |

unittest discoverはpytest形式の試験を実行しないため、196件の全検査はpytestの結果を参照する。ローカルarchiveのRust build・専用HOMEへの導入・plugin ABI検証は先行Taskで実施した証跡を引き継いだ。Rust patchは変更しておらず今回再buildしていない。native core全体の既知のbaseline失敗10件を、Python試験の成功によって解消済みとは扱わない。

Make/CI・設計判断索引・成果物横断検証文書の不在は既存checkoutの欠落として扱い、別プロジェクトのコマンドや承認を今回の成功条件へ補っていない。Python規約の元checkoutの他者編集は変更していない。

## 稼働へ反映する前に

変更版binary・設定差分・モデル準備・単一worker停止後のbackup・未完了引継ぎ・起動確認・現在の公開状態を保つrollbackは[Minutes切替手順](../operations/minutes-cutover.md)にまとめた。ファイルの存在、合成の全文一致、ローカルbuildは認識・話者推定・実発言保持の精度を証明しない。

以下は切替前の旧構成の過去の実施記録であり、本版の稼働結果ではない。

---

# 2026-10-26 基本パイプラインへの復帰

確認・訂正・学習・訂正後の再生成を実行経路から外し、通常ASRのメモリ保護を残した基本構成へ切り替えた。既存の単一常駐サービスを再開した。

## 確認できたこと

- レビュー済みコード`f2fed3c`を主チェックアウトのmainへローカルfast-forwardした。固定依存を同期し、この実行場所でもpytest 108件・23 subtests、Ruff、型stub付きmypy（26ファイル）が成功した。実装側の最終unittestも108件成功。ランタイム依存とuv.lockは変更していない。
- LaunchAgentの実行ファイルと作業ディレクトリを主チェックアウトへ変更し、設定から旧`[memory]`節だけを除いた。入力先、保存先、認証参照、Notion出力先、その他の処理設定、LaunchAgentの残りの項目は前後の値比較で一致した。Just Press Record入力・クラウド送信有効の設定を維持した。
- 起動後はlaunchdのrunning、PID 27966、worker 1つ、同じPIDによるheartbeatの継続更新、workerロック、実際の作業ディレクトリを確認した。旧workerとの二重稼働はなかった。
- 起動前後で既存400ファイル（原音・文字起こし・議事録関連）のサイズとSHA256がすべて一致した。旧`memory_*`15表はバックアップと全行の値が一致し、SQLiteのintegrity_checkはok、基本ジョブ12件はdoneを維持した。保留中の訂正を適用・削除していない。
- 実設定の読み取り専用ヘルスチェックは12項目すべて成功した。Minutes、音声モデル、Codex認証、Notionの認証・スキーマを確認し、切替後にも既存の完成済みNotionページのまとめ・詳細記録を再取得した。
- 旧Notionの「確認する」「会話の記憶」は廃止済みのタイトル・案内へ変更した。再取得で案内と既存の子ページ・DB参照の保持を確認した。

## 自動検証とレビュー

旧memory設定が有効で未反映の訂正行がある合成DBでも、基本処理のNotion保存照合だけが完了し、旧表・原音・文字起こしが変化しないことを確認した。既存の重複防止、local-only、投稿再開の検証も成功した。

ASRのメモリ不足・状態取得失敗では失敗回数を増やさず待ち、復帰後に処理できることを確認した。タスクレビューで、長時間ASRの中断後に待機期限が過去になる問題を検出した。中断検知時から300秒以上先に修正し、時計を進める合成テストで修正前の失敗と修正後の成功を確認した。再レビュー・全体レビューはいずれも未解決の指摘なし。

## 保管と未検証の範囲

切替前の設定、LaunchAgent、整合性のあるSQLiteバックアップ、前後比較の記録はApplication Support配下の`rollback-backups/20261026-173458-basic-pipeline/`に保持した。旧実行コードと未完成のiPhone試験コードも別worktreeに残し、本番から外した。

今回の変更後、新たなiPhone実録音からNotion投稿までの一連の実機確認は未実施。既存ページの再取得・自動テスト・常駐サービスの稼働確認とは区別する。

既存のSQLite接続のResourceWarningはunittestのbaselineにもあり、今回解消したとは扱わない。pytestは直接実行すると既存のscripts importで収集失敗するため、`python -m pytest`で実行した。型検査のtypes-jsonschemaは検査環境だけに追加した。

# 2026-10-24 Whisper large-v3への変更と既存会話の再作成

- 利用者の依頼により、Whisperをmediumからlarge-v3へ変更。Minutes 0.30.10の対応モデルと公式CLIの`setup --download-only`を確認し、3,095,033,483 bytesのモデルを取得した。既存のMinutes設定を退避して、`transcription.model`だけをlarge-v3へ変更。空き容量確保のため旧mediumのダウンロード済みモデルは削除した。音声や旧記録は削除していない。
- 元の文字起こし・議事録JSON・Notion本文とSQLiteスナップショットを、Application Support配下の`reprocess/20261024-201903-large-v3/backup/`へ退避。新しいASRと生成チェックポイントは別領域に置き、mediumの認識結果を再利用していない。
- 先ほどの約22分の会話は、ASR本文551文字から4,663文字、詳細429項目で再生成。同じNotionページをコネクタで更新し、全ブロックの種類・順序・本文・ネストと、タイトル・カテゴリ・参加者・ToDo・日付をRESTの読み返しで照合した。ローカルの正本も更新し、旧発行マニフェストを退避した。`recent.published.json`に完了証跡を保存。
- 兄との約2時間の会話も5分割すべてをlarge-v3で再認識し、本文16,516文字、詳細817項目で再生成。同じNotionページを更新し、全ブロックの種類・順序・本文・ネストとプロパティの一致をRESTで確認。ローカル正本も更新し、`brother.published.json`に完了証跡を保存した。
- 両ページは作成し直さず元のページIDを維持。再作成終了後に通常の常駐サービスを再開し、launchdのrunningと新PID3518を確認した。処理中に新たに到着した録音は通常のキューで扱い、今回指定された2件の更新とは分けて確認している。
- ヘルスチェックがmediumの有無を固定で調べていたため、Minutes設定で選択したモデルと保存先を調べるよう修正。large-v3だけがある場合と、選択したlarge-v3がなくmediumだけがある場合を回帰テストで確認。全97テスト、ruff、実設定での`healthcheck --remote`が成功。
- 認識文字数の増加を正答率の向上とは扱わない。原音と正解文によるCER評価は実施していない。

# 2026-10-24 テスト録音の処理停止修正

- 19:04のテスト録音は取り込み・ASR後、`record_invalid_part`で6回再試行していた。実Codexへ同じ単位を渡し、「乾杯!」をgreetingとして除外する生成と、厳格な除外検証の不一致を再現した。
- 各入力単位で受理できる除外理由を生成時にも明示し、それ以外の挨拶・非発話も詳細へ残すよう修正。構造・参照の検証違反は同じ要求を繰り返す前に一度補正を要求し、その後も不正なら分割する。単一単位の不正を黙って捨てる処理は追加していない。
- 再処理で詳細生成・Notion本文保存は成功したが、最後の整理中表示の削除がHTTP400となった。実APIのvalidation_errorと[公式移行ガイド](https://developers.notion.com/guides/get-started/upgrade-guide-2026-03-11)で、2026-03-11では`archived`が廃止され`in_trash`を使うことを確認し修正。
- 既存の保存マニフェストを保持して完了処理から再開。元と同じ[Notionページ](https://app.notion.com/p/403d2916bbfe8151ab23d587b254686b)で処理完了となり、コネクタで「まとめ」「詳細記録」、整理中表示なし、本文の原文ID・発言ID非表示を確認した。
- 修正を元のチェックアウトへ反映し、常駐サービスを起動。独立した旧プロセスとの競合を避け、ワーカーロック解放後に再試行を予約した。新プロセスPID52809のrunningを確認。
- 挨拶の除外失敗からの補正、受理できる除外候補の伝達、完了処理拒否後の再開を回帰テストに追加。全96テストとruff成功。Notion代替実装も現行APIの`in_trash`に合わせ、古い`archived`を拒否するよう修正した。

# 2026-10-24 詳細会話記録への改定

- 全93自動テストとruffを確認。既存50テスト時点からあるSQLite接続のResourceWarningは引き続き観測されるが、テスト失敗はない。
- 架空の打ち合わせ・家族・アイデア・雑談・混在会話を、実際のCodex CLI（設定モデル `gpt-6.1-sol`、専用ChatGPT認証）で評価。5ケースすべてで構造、原文対応、重要語、決定・ToDoの扱い、話者の非推測、本文への機械的な参照の非表示を確認。合計41発言。出力Markdownを読み返した。
- 評価JSONと読み返し用Markdownは `.runtime/evaluations/20261024-detailed-records/` に保持。これらの架空会話は実Notionへ投稿していない。
- 作業の取り消し・完了・期限変更を、古い抽出候補を渡して実Codexの照合工程で個別に評価。3件すべてで、該当ToDoだけが消えるか期限が更新され、関係のない未決事項は残った。
- 家族向けの最初の評価文には関係性の明示がなく、新規生成時に一度「雑談」に分類された。家族と明示した評価文で家族向けの形式を確認した。人物の関係を推測してカテゴリを固定する処理は加えていない。
- 長文の欠落・重複・話題再訪、原文とセグメント不一致、3段の応答、100ブロック超、日本語のバイト上限、ページネーション、追記成功後の応答断、未送信との区別、不一致・壊れたマニフェストを自動テストで確認。
- 独立レビューの重要指摘4件を再現テストで確認して修正。閉じた枝への返信による表示順の入れ替わり、後半で取り消したToDoの残存、不一致セグメント後の反復発言への時刻誤対応、不正な期限のキャッシュによる再試行不能を解消した。修正後に全93テストを確認。軽微として保留した指摘はない。
- Notionの会話ログの標準ビューから処理IDを非表示にし、取得し直して表示プロパティを確認。残りの列順は従来の順序を維持。
- 元のチェックアウトのファイルが着手時から変わっていないことをハッシュで確認し、変更した25ファイルを反映。反映した全ファイルの一致、元のチェックアウトでの93テスト・ruff成功を確認。`./scripts/vmp service restart` が成功し、launchdのrunning、新PID 65511（旧19132）と新プロセスのheartbeat更新を確認した。既存7件はdone、待機0件。
- この時点で新形式の実録音をNotionへ保存した実機確認は未実施。従来形式の約2時間の実録音成功とは区別する。
- 原文IDの網羅性は構造検証であり、意味の完全な保持を保証するものではない。音声認識そのものの認識精度は今回の変更・評価対象外。

以下は従来の検証記録。

# 検証記録 — 2026-10-23

## 2026-10-24 Just Press Record長音声の実E2E

- 実設定のinput_mode=jpr、監視先はJPRアプリのiCloud Documents。本人による設定切り替え・Keychain許可操作後、7254.229333秒の録音がdone、error_codeなしとなった。
- 処理ID先頭3d64811702d1をNotion上で照会し、ページ1件を確認。約2時間のローカルASR・Codex要約・Notion REST投稿が実経路で成功。JPR対応後の全50自動テスト・ruffは前工程で成功。
- 最初のJPR録音83e4afc074fbは別ジョブで、認証失敗時のバックオフにより17:32 JSTの自動再試行待ち。これを投稿完了と混同しない。

## 2026-10-24 iCloud修正反映後の実検証

- 本人の再起動後、常駐ログに材料化ポリシーold=1→new=2を確認。未ダウンロードだった5件目をワーカー自身が自動取り込み、ASR・Codex要約・Notion保存を完了。開発セッションからの本文読取でダウンロードを促すことはしていない。
- 処理ID先頭621c75704d85はdone、attempts=0、error_codeなし。Notion検索で1ページ、本文は要約のみ。
- ただし保存音声はffprobeのstream/formatいずれも6.269388秒（AAC270frames）。本人の約20秒という申告と差がある。ロック状態で全長を録音できることは未確認。前後に目印の発話を入れる実機テストが必要。

## 実行して成功した確認

- `uv run --locked --no-sync --offline --cache-dir .runtime/uv-cache python -m unittest discover -s tests -v`：**45 tests / OK**。導入後のuv環境で実行。jsonschema 4.26.0、attrs 26.1.0、rpds-py 0.30.0を確認。
- 短いiPhone実録音4件がlaunchdからローカルASR→Codex構造化要約→Notion REST投稿を完了。4件ともdone・error_codeなし、待機0件。最初のページ本文をコネクタで取得し、全文・音声を含まず要約のみであることを確認。Notion上で処理ID別に集計し、各1ページを確認。iPhone本人による閲覧確認は別途必要。
- `uv lock --offline --cache-dir .runtime/uv-cache`：成功。ローカルの既存uvメタデータから7パッケージを固定し、`uv.lock`を生成。
- ユーザーの修正版インストーラ実行後、Application SupportにMinutes 0.30.10、mediumモデル1,533,763,059 bytes、Silero VADを確認。専用CodexのChatGPTログインも確認。
- `launchctl print`で常駐state=running、`.venv/bin/python`使用、KeepAlive/RunAtLoadを確認。SQLiteのheartbeat更新とエラーログ0 bytesを確認。再起動後の実検証とは別。
- `./scripts/vmp status`で本番の空キュー・heartbeatを読み取り。statusがファイル権限変更やDB初期化をしないよう修正し、回帰テスト2件を追加。
- ネイティブのショートカットアプリで「会話を記録（テスト用）」を作成。音声/マーカーの保存先、確認ダイアログOFF、SHA256、日時、本文とファイル名の参照をUIで確認。アプリから`shortcuts/Record-to-Notion-test.shortcut`へ書き出し成功（23,565 bytes、AEA1）。その後のiPhone実行結果は次項。
- **iPhone実録音→ローカルASRに成功。** iPhoneで2つの保存先を選び直した後、M4 MacのiCloud受信フォルダに音声194,478 bytesと完了JSON119 bytesが自動到着。SHA256一致・タイムゾーン付き日時を確認。常駐プロセスが取り込み、Whisper mediumで日本語33文字と時刻付きセグメント1件を生成。状態は`transcribed`、再試行0・エラーなし。全文はログやNotionへ出していない。クラウド無効のためこの段階で待機。
- `ruff check voice_minutes scripts tests`：All checks passed。
- `python3 -m compileall -q voice_minutes scripts tests`：終了コード0。
- `python3 scripts/install.py --render-only /tmp/vmp-install-preview`：設定2ファイルとlaunchd plistを生成。TOML・plistとして解析成功。
- 通常・ローカル専用の`.wflow`雛形を生成、plist解析成功。保存先2箇所の初回設定質問を確認。
- 一時データ領域でCLI `once`、`status` を実行、SQLite作成・空キュー・heartbeatを確認。
- Codexの厳格設定で起動し、設定の構文エラーなく通信試行まで進むことを確認。通信自体はDNS制限により失敗。
- Notion「自分のメモ帳」を読み、「会話ログ」DBとData Sourceを作成。既存内容の破壊的変更なし。
- 「接続テスト：会話ログの保存先確認」ページを作成し、再取得してプロパティと本文を確認。

Notion接続確認：[テストページ](https://app.notion.com/p/402d2916bbfe81ec8447e401deb3d727)。これはローカルRESTや実録音のE2Eではありません。

## 自動テストの範囲

| 項目 | 検証方法 |
|---|---|
| 同じ音声の別名投入 | SHA256主キーで1ジョブ・ASR1回・投稿1回 |
| 同期途中 | マーカー不足・ハッシュ不一致で未取り込み |
| 不正マーカー | JSON配列等を拒否し、他録音の処理を継続 |
| private | 通常コピーとの重複、settle待ち、マーカー先着、ASR中の先着を検証 |
| クラウド無効 | ASR後で停止し、有効化後に継続 |
| ASR再実行回避 | 再起動・LLM失敗時に全文を再利用 |
| Notion重複回避 | 成否不明後は検索のみ。見つかれば既存URLで完了 |
| Notion制限 | 429のRetry-Afterを保持、503作成は成否不明として扱う |
| Notion契約 | 2026-03-11ヘッダー、Data Source親、処理ID、要約本文のみ |
| 長音声 | 30分ごとの分割、セグメント時刻補正、部分チェックポイント（ASRは代替） |
| 長い文字起こし | 部分要約と統合、大きい部分要約を縮約して再統合（LLMは代替） |
| 実行境界 | 会話は標準入力、APIキー非継承、ツール無効化フラグ、APIキー認証拒否 |
| 外部コマンド失敗 | 本文・stderrが例外文字列に出ない |
| タイムアウトと停止 | 自身が起動した子プロセス群を終了 |
| 移行 | 音声参照がデータディレクトリ内の相対名 |
| 疑似E2E | 実WAV・ffprobe・実子プロセス・実SQLite、再起動を通過。ASR/LLM/HTTPだけを明示した代替実装に置換 |
| 導入 | SHA256不一致で既存CLIを保持、リンク入りアーカイブを拒否、同梱ライブラリを保持、Minutes導入でbrew/compilerを呼ばない、uvが別の有効環境を変更しない |

疑似E2Eは日本語・空白を含むパスで検証し、SQLiteの `integrity_check` もOK。音声認識の精度や本番サービスとの互換性を証明するものではありません。

## 独立コードレビュー

別エージェントがソース・テスト・導入手順を点検しました。次の指摘を再現テストで確認し、修正しました。

- 不正な完了JSONによる監視停止。
- privateの安定化待ち・マーカー先着・長時間処理中の同期による送信禁止判定の遅れ。
- read-onlyだけでは残るCodexの画像・アプリ等の機能。専用設定と明示無効化を追加。
- 大きい部分要約を縮めている途中で長文統合を中断する条件。

実サービスのツール一覧やShortcuts実行まではレビュー環境でも確認できていません。

## 未完了・失敗した確認

| 項目 | 実際の結果と理由 |
|---|---|
| 開発セッション内の直接ASR | 3秒の無音WAVでMetalメモリ確保に失敗しsignal 11終了。通常のLaunchAgent経路では実iPhone音声のmedium ASRに成功したため、直接実行の失敗を本番障害とは扱わない。直接実行との差の詳細原因は未確定 |
| small/medium/large-v3比較 | 未実施。比較用スクリプトあり。mediumは暫定選択 |
| 日本語の合成音声 | `say -v Kyoko`は終了0だが音声0フレーム。空音声を検出するよう生成スクリプトを修正。無効な検証用WAVは破棄 |
| 旧雛形のCLI署名 | 形式エラーのまま。代わりに通常版をネイティブアプリで作成・書き出し済み。private版のネイティブ複製とiPhone実行は未完了 |
| iPhone画面ロック・長時間 | 短い実録音の保存・転送・ASRは成功。画面ロック中の継続、長時間、別アプリ使用、機内モードの実機確認は未実施 |
| iPhoneでの議事録閲覧 | iPhone実録音からNotion保存まで4件成功。本人のiPhoneでページを開く確認は未実施 |
| 再起動後の実サービス復旧 | キュー再接続テストは成功、macOS再起動とlaunchdでの復旧は未実施 |
| Git初期化・コミット | `.git: Operation not permitted`。Git未初期化、コミット0件 |
| 配布用wheelビルド | 本番用editableパッケージのuv導入は成功。独立した配布用wheelの生成は未検証 |
| iPhone完了通知 | 初期版では実装していない。Notionで結果を閲覧 |

**完成条件は未達です。** [初期設定](archives/2026-10-23-initial-setup.md) と [iPhone設定](../operations/iphone.md) を実施して実E2Eを通すまでは、日常利用の2操作・無人運用が確認できたとは扱いません。

## 2026-10-23 サービス再起動の修正

- 本人の`enable-cloud --optout-confirmed`後、旧`service restart`のbootstrapがエラー5で失敗。サービス登録は消えている一方、plistの構文・所有者・実行パスは正常。録音・文字起こし・SQLiteの処理待ちは残っている。
- 旧コードはbootout直後にbootstrapし、失敗時の待機・復旧がなかった。通常の再起動をSIGTERM＋KeepAliveへ変更。停止中の起動にはEIOだけの上限付き再試行を追加。失敗時はサービス固有の診断情報を表示する。
- 修正前に追加回帰テスト6件中4件が失敗、修正後は6件すべて成功。uv環境の全44テストとruff checkが成功。
- 制限付き開発環境でのbootstrapもエラー5。OSの詳細ログ取得はsandboxにより拒否されたため、本人の通常ターミナルでの再起動結果は別途確認が必要。登録解除との競合が本人のエラーの唯一の原因だったと断定しない。
