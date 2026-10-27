# Minutes中心の処理への切替

2026-10-28、日本語タイトル検査の修正版をmainへ統合・pushし、本番へ導入して単一workerを再開した。指定した既存ページの承認稿反映と、現在残る全ページのタイトル更新も完了した。版・保全・確認範囲は[本番反映記録](../work/archives/2026-10-28-japanese-title-and-approved-record-cutover.md)を参照する。以下は再導入・切替・rollbackの手順。未構成の環境は[初回セットアップ](setup.md)から進める。

## 全文一括方式の確認と再導入

2026-10-27に[全文一括方式の設計・実装・本番切替](../work/README.md)が承認され、以下の確認と保全を行って反映した。次の再導入・切替でも同じ境界を守る。実録音の生成・保存と既存ページの個別更新は、最新の[本番反映記録](../work/archives/2026-10-28-japanese-title-and-approved-record-cutover.md)で確認する。

1. レビュー済みcodeと`patches/minutes/upstream.json`に一致する新archive・隣接`.build.json`・SHA-256・`minutes --version`を揃える。試作のrun-003用binaryを本番へ流用しない。
2. 正式テンプレートの`MEETING_RECORD_WHOLE_NAMED_V1`、要約engine=`agent`、新しい`meeting_record`の受入・日本語表示を合成試験で確認する。モデル・並列度・時間制限・原音の処理は変更しない。
3. 現在のworker・全ジョブ・保留対象・完了ページ・投稿manifestを読み取り、停止とbackupの前に切替対象を提示する。保留解除や既存録音の再生成を切替へ含めない。
4. 切替の確認を受けてから、以下の保全・復元確認・設定変更・単一worker確認を実施する。新方式の上限超過は即保留とし、自動分割や同じ録音の再処理へ戻さない。
5. workerのheartbeat・lock・SQLite・既存成果物を確認する。実録音とNotion書込みの検証を行う場合は、別途対象を決めて承認を得る。

旧成果物は従来の受入・表示を維持する。保存済み投稿計画を持つジョブはその計画を再利用し、切替で見出しや話者表記を書き換えない。rollbackでも切替後の公開状態と成果物を保全し、DBを古いsnapshotで上書きしない。

## 現在導入済みの全文一括版

新規録音は変更版Minutesの`process`で生成し、`get --json`の結果を保存してNotionへ渡す。旧独自生成は呼ばない。旧v1/v2成果物と投稿manifest、完了済みページ、旧非公開意図、旧memory表と未反映行は保持する。

| 項目 | 切替時の値・扱い |
| --- | --- |
| 実装checkout | `/Users/ogatatakuya/00_Workspace/10_開発/プロジェクト/voice-minutes-pipeline`、`main`。切替時にレビュー済みcommitを固定して記録する |
| Minutesソース | v0.30.10、commit `8f4aa2fbeea7e7563341c334949d016053403d33` |
| patch digest | `ce5560bac212d465ebad5308e50b33b08018ec62c7b94ef6a210c68e3a3d64d2` |
| 検証済みarchive | 私有操作記録の`release/minutes-macos-arm64-sherpa-shared.tar.gz`（保存先は[本番反映記録](../work/archives/2026-10-28-japanese-title-and-approved-record-cutover.md)）。SHA-256 `13f0edd7870a3ac45e05d07f0359eddfd2dc566a813879337cbac01143be3dc8`。隣の`.build.json`も必要 |
| 変更するVMP設定 | `[processing].minutes_bin`のみを上記digest付き導入先へ変更。入力先・data・logs・Notion先・cloud許可・Codexモデル・認証は引き継ぐ |
| 元native設定 | `data/minutes-config.toml`を保持。workerは読み込んだ値から`data/minutes/config.toml`を生成する |
| native設定の実効差分 | 出力先=`data/meetings`、認識=`whisper`/日本語、要約=`agent`/設定済みCodex、話者分離=`pyannote-rs`。利用者の認識モデルと保存先は保持。専用CODEX_HOME、実行時間制限、テンプレートを適用 |

上記archiveは現在の5patchのmanifestに一致する全文一括版である。再導入する版のmanifest・archive・sidecar・versionを揃える。初回導入の`.runtime/minutes-final-fix.tar.gz`等は過去の成果物として保持し、別版の代わりには使わない。

旧観測性版の導入値は[旧反映記録](../work/archives/2026-10-27-observability-cutover.md)に保持する。現在のLaunchAgent plistと稼働workerは、上記の主checkoutを参照する。旧commit `8649d3f`の固定checkout `/Users/ogatatakuya/.codex/worktrees/legacy-runtime-before-minutes/voice-minutes-pipeline`は常駐の実行先から外し、現在は停止したまま保持している。

公式stock binaryは逐語録の契約を持たず、このworkerは起動後の生成時に拒否する。通常installerの`--install-deps`だけでは本版の準備は完了しない。既存サービスを止める前に、下記のbinary・モデル・設定差分を揃える。

## 停止前の準備

1. 切替用checkoutで`uv sync --locked`を実行し、レビュー済みcommit、旧checkout、旧commit、LaunchAgentの`ProgramArguments`/`WorkingDirectory`を作業記録へ残す。元checkoutを上書きしない。
2. ローカルarchiveのdigest・隣接sidecarを確認して、別版のディレクトリへ導入する。この操作は設定・認証・LaunchAgentを変更しない。

   ```sh
   VMP_ARCHIVE="/Users/ogatatakuya/Library/Application Support/voice-minutes-pipeline-operations/20261028-003933-approved-record-cutover/release/minutes-macos-arm64-sherpa-shared.tar.gz"
   uv run --locked python scripts/install.py --minutes-only \
     --minutes-archive "$VMP_ARCHIVE" \
     --minutes-sha256 13f0edd7870a3ac45e05d07f0359eddfd2dc566a813879337cbac01143be3dc8
   ```

3. 導入先の`minutes --version`の先頭行が次と一致することを確認する。release URLの後続行は判定に使わない。

   ```text
   minutes 0.30.10-vmp.ce5560bac212d465ebad5308e50b33b08018ec62c7b94ef6a210c68e3a3d64d2
   ```

4. モデル保存先を確認する。認識モデルは元native設定の`transcription.model`/`model_path`を維持する。話者分離用の`diarization.model_path`は絶対パスで明示し、実効設定が未作成なら元native設定で`model="legacy"`とともに指定する。未指定なら両方の実効保存先は`data/minutes/models`となる。
5. 話者分離モデルを標準CLIで準備する。次はdownloadを伴う手順であり、本変更の検証では実行していない。`MINUTES_CONFIG_PATH`には上でmodel_pathを揃えた設定を使う。worker開始後は`data/minutes/config.toml`が同じ保存先を指すことを確認する。

   ```sh
   MINUTES_CONFIG_PATH="$VMP_DATA/minutes-config.toml" \
   MINUTES_DATA_DIR="$VMP_DATA/minutes" \
     "$VMP_MINUTES" setup --model legacy --diarization
   ```

   `VMP_DATA`は現在のdata絶対パス、`VMP_MINUTES`は次の導入先を事前に指定する。`~/Library/Application Support/voice-minutes-pipeline/tools/minutes/0.30.10-vmp.ce5560bac212d465ebad5308e50b33b08018ec62c7b94ef6a210c68e3a3d64d2/minutes`。設定した話者モデル保存先に`segmentation-3.0.onnx`と`wespeaker_en_voxceleb_CAM++.onnx`があり、workerユーザーが読めることを確認する。`process`は不足ONNXを自動取得しない。ファイル確認は精度評価ではない。

新規導入の場合も通常installerは`--no-start`を付けて実行し、上記archive導入と`minutes_bin`設定、モデルと専用ChatGPT認証・Notion設定の確認を済ませてから起動する。通常installerの`setup --model medium --download-only`は選択済みモデル設定を変更しないが、mediumや不足VADのファイルを追加し得る。選択モデルを削除する手順にはしない。

## 単一workerの停止と保全

1. 現在の実行checkoutから`./scripts/vmp service stop`を実行する。launchdの登録解除、旧PIDと子プロセスの終了、worker lock解放を確認する。KeepAliveがあるため、SIGTERMだけで停止済みとはしない。
2. 未処理一覧を`status`で保存し、`publishing`のmanifestと公開先IDを確認する。成否不明はそのまま照合待ちとして引き継ぎ、manifestを削除しない。
3. 新checkoutのCLIを現在の設定で実行し、新規の外部退避先へbackupする。

   ```sh
   ./scripts/vmp --config "$VMP_DATA/config.toml" backup /Volumes/Backup/vmp-before-minutes-cutover
   ```

   backup CLIはworker lockを取得する。原音、旧文字起こし・議事録、投稿manifest、native JSON/Markdown/private状態、SQLite snapshot、元・実効設定、必要template、実行binary・同梱library・build sidecar・SHA-256 manifestを保存する。専用Codex認証とmodelsは含めない。Keychainもexportしない。認証は専用の既存領域を保持し、紛失時は再ログインする。モデルは再取得可能なものとして保存先を記録する。
4. plistと旧/新commit・archive sidecarを同じ保護された退避先へ別途保存する。`backup`はLaunchAgentを自動保存しない。元dataと退避先のSHA-256 manifest、各SQLiteの`PRAGMA integrity_check`、原音・旧manifest・native参照先が揃っていることを確認する。
5. 別の私有一時領域へ退避内容をコピーして復元確認する。設定のdataだけをその領域に向け、`status`がDB内容・権限・mtimeを変えないことを確認する。workerは起動しない。保存済みJSON/DB内の絶対参照は元の場所を保持するため、別領域での`status`成功を生成・投稿の復旧成功とは扱わない。本復旧では元のパスに戻すか、別途参照移設を検証する。

## 設定変更と起動確認

workerのLaunchAgentは`ProcessType=Standard`を使う。`Background`を指定すると子プロセスの音声変換や推論にも強い実行制限が掛かり、同じ音声・モデルでも話者分離の900秒期限に達し得る。`Standard`はmacOSの既定相当であり、モデル・並列度・時間上限やメモリ保護を変更しない。根拠と検証範囲は[Issue #13](https://github.com/kyouyap/voice-minutes-pipeline/issues/13)を参照する。

新しいinstallerはこの値を生成するが、既存のplistは自動で更新されない。既存環境に`Background`が残っている場合は、利用者の切替指示を受け、停止・退避を済ませてから`ProcessType`だけを`Standard`へ変更する。他のplist値と設定を保持し、`plutil -lint`で構文を検査してから以下の起動確認を行う。設定一式を作り直す目的で通常installerを再実行しない。

起動前に、未完了ジョブが自動処理・外部送信へ進むか確認する。対象の再開が未承認なら停止とworker lockの取得を確認し、対象IDの`blocked=1`だけを設定して変更前行・理由を私有記録へ残す。stage・成果物・投稿manifestを消さず、再試行操作で勝手に保留を解除しない。以前の保留3件は利用者の再開承認を受けた。現在の状態は`status`と最新の[本番反映記録](../work/archives/2026-10-28-japanese-title-and-approved-record-cutover.md)で確認し、過去の保留値を再設定しない。

1. 停止を維持したまま、`config.toml`の`[processing].minutes_bin`を変更版の絶対パスへ変更する。変更前後で他の設定値、元nativeモデル選択、専用認証、Notionのdatabase/data sourceが一致することを確認する。credential本文は記録しない。
2. plistの`ProgramArguments[0]`を切替用checkoutの`.venv/bin/python`、`WorkingDirectory`を同じcheckoutへ向ける。設定引数は既存configの絶対パスを維持する。plistの他の値を保持する。通常installerの再実行で設定一式を置き換えない。
3. `./scripts/vmp healthcheck`で導入状態を確認する。これはONNXの準備や実録音の成功まで証明しない。送信許可・専用ChatGPT認証・認識モデル・ONNX・binary identityを個別に確認する。
4. `./scripts/vmp service start`を一度実行する。launchdの実行先、PID、workerが一つであること、heartbeatの継続、lock、SQLite integrityとjobs、保存先を確認する。
5. `done`は既存ページを維持し、旧議事録がある未完了ジョブは旧成果物から公開を再開することを確認する。旧非公開・`local_done`は送信しない。`publishing`で成果物が欠損・破損する場合は再生成せず保留する。未生成ジョブだけ新方式へ進む。
6. 実録音の確認を別途行う場合、対象処理IDを決め、原音→native Markdown/get JSON→Notion一ページ→読み戻し→DB doneを追う。実録音・外部書込みの実施記録と合成試験の結果は分ける。

## 戻す条件と手順

起動先不一致、二重worker、繰り返す生成保留、native成果物やNotionとの不整合が出たら、まず停止して調査する。モデル不足や認証切れは、その条件の復旧で済むかを判断する。

1. 新workerと子プロセスを止め、**切替後の現在のDB、旧/native成果物、投稿manifest、公開先ID・URL、設定とplistを新しい退避先に保全する**。既に送信した部分も含めてNotionの現状を読み戻す。切替前backupを現在dataへ上書きしない。
2. 新方式で生成・投稿を始めたジョブのIDを確定する。旧workerがnative成果物を再生成・重複投稿しないよう、停止中の現在DBで該当未完了行を`blocked=1`へ保留する。stage、notion_id、URL、manifest、成果物は保持する。変更対象ID・変更前の行・変更理由を私有の作業記録へ残す。対象不明ならworkerを止めたままにする。
3. 旧code・旧binary設定・旧plistへ戻す場合も、現在の公開状態を保持したDBと成果物を使う。切替前DBへの単純復元は行わない。旧codeが現在状態を安全に扱えない場合は起動せず、照合・移行方法を別途決める。
4. 復帰後は実行checkout・PID・heartbeat・DB・既存ページ・保留対象を確認する。新方式で保存・投稿した状態を消して「切替前へ戻った」としない。元バックアップは復元材料として残し、復帰操作そのものを別の実施記録にする。

旧形式互換は、未完了の旧ジョブがなく、既存backupの復旧で不要と確認するまで残す。撤去は別変更で扱い、自動削除期限は設けない。
