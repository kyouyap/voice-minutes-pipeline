# 全文一括方式の本番反映記録

2026-10-27、利用者の「おっけー！」という承認を受け、検証・独立レビュー済みの全文一括方式をmainへ統合・pushし、本番へ反映した。切替直後は**単一worker・heartbeat継続・9件完了・3件保留**を確認した。実録音の再処理と実Notionへの書込みは行っていない。

## 反映した版

| 項目 | 確認値 |
| --- | --- |
| code commit | `3cdf3298bb6ab0de4ca5358e192096670461a6cd`。旧main `5fe287d7eed8cfec2a84893a6fba9df470a4ca6d`からfast-forward。GitHubと本番checkoutで一致を確認 |
| Minutes | `minutes 0.30.10-vmp.5b95f2d7a78e6b4d928c1827af9732d1d52bf59518d0fe0e1dad337ec307fa26` |
| patch digest | `5b95f2d7a78e6b4d928c1827af9732d1d52bf59518d0fe0e1dad337ec307fa26` |
| binary SHA-256 | `0948201c2fa135cd0f230031b74fbe64288ba41c0904a05fb13baa4c06d528ff` |
| archive SHA-256 | `85be6da107b62e8092b0aaa1bc32d2105359ee73d733a6bec4527e818c92b59b` |
| 正式テンプレート | `meeting-record` 1.1.0、`MEETING_RECORD_WHOLE_NAMED_V1` |
| worker | LaunchAgent `local.voice-minutes-pipeline`、PID 15152。実行先は本番main checkout |

本記録を含む切替結果の更新は文書差分のみであり、上記の検証済み実行コード・patch・テンプレートを変更しない。

## 停止・保全・復元確認

旧worker PID72780に子プロセスがないことを確認し、標準の`service stop`で登録を解除した。停止完了後に旧PID終了とworker lock解放を確認し、本番checkoutの更新前に既存backup CLIを実行した。

私有操作記録は`/Users/ogatatakuya/Library/Application Support/voice-minutes-pipeline-operations/20261027-222622-whole-input-cutover`。次を同領域に保持する。

1. `backup/`: 原音、旧・native成果物、SQLite snapshot、元・実効設定、テンプレート、旧binaryと同梱library。SHA-256 manifestの**401ファイル**を照合した。
2. `before/`と`before.json`: 変更前config・plist・native設定・旧commit・既存ジョブと成果物の照合値。認証本文は複製していない。
3. `restore-check/`: backupを別領域へ複製し、data参照だけを変更して`status`を実行した。12件と保留3件が読み取れ、DBの内容・権限・mtime・bytesが変わらないことを確認した。workerは起動していない。
4. `release/`: 検証済みarchiveと隣接`.build.json`。本番へ導入したbinaryのhash・versionと一致する。

復元確認は保存内容と読取操作の確認であり、別のdata位置で生成・投稿を復旧できることまで示さない。絶対参照は元のパスを保持する。modelsと専用Codex認証、Keychainは既存領域に保持し、backupへ複製しない。

## 切替と稼働確認

本番workerを停止したままmainをfast-forwardし、`uv sync --locked`を実行した。変更版Minutesは版別ディレクトリへ導入し、VMP設定は`processing.minutes_bin`だけを変更した。モデル、並列度、時間制限、送信先、送信許可、専用認証、元・実効native設定の意味は一致した。正式テンプレートを配置し、`_prepare`の版情報確認だけを実行した。音声処理・生成は呼んでいない。

既存LaunchAgent plistはbytes単位で維持し、`ProcessType=Standard`と構文の正常を確認した。`healthcheck --remote`は全項目成功。ChatGPT認証、Whisperモデル、話者分離ONNXの存在を確認し、Notionはdata sourceのGETで接続とschemaを確認した。モデル取得・Notion書込みは行っていない。

標準の`service start`を1回実行し、次を確認した。

- PID 15152のworkerが1つで、launchdのPID・heartbeat・実行directory・worker lockが一致する。複数時点でheartbeatが進み、旧PIDは終了している。
- **12件のジョブ全行が切替前と一致**。9件完了、待機3件は`blocked=1`のまま。再試行や保留解除は実行していない。
- **382ファイルのSHA-256と19テーブルの内容が一致**。DB比較では意図したheartbeatとworker_pidの更新だけを除外した。SQLite integrityは正常。
- workerに処理中の子プロセスはなく、切替後のログにattempt/generation開始はない。保留ジョブの再処理と外部送信は発生していない。

通常の新規録音は新方式で処理する。旧成果物や固定した投稿manifestを、新方式へ再生成・変換する操作は行っていない。

## 検証範囲と残る確認

切替直前に`make check build`を実行し、**pytest 291件成功（49.49秒）**、Ruff・mypy・文書リンク・workflow・shell・wheel/sdistが成功した。[GitHub CI](https://github.com/kyouyap/voice-minutes-pipeline/actions/runs/40512290679)も同commitで成功した。nativeの境界・配布物とFakeNotionを使う接続の検証は[実装計画](../plans/2026-10-27-issue-unassigned-whole-input-production.md)を参照する。

実録音・実モデルで新方式を生成し、実Notionの完成表示を読み戻す確認は未実施。新しい工程ログは合成試験で検証済みだが、今回のworker復旧では生成・投稿を行わないため新しい実処理の工程ログは発生していない。通常運用での長期稼働・内容の精度を、本記録の保証へ含めない。

戻す場合は[切替・復旧手順](../../operations/minutes-cutover.md#戻す条件と手順)に従い、停止後に切替後のDB・成果物・投稿状態を追加保全する。旧code `5fe287d7`、旧binaryとconfig/plistは保全済み。現在のDBを切替前snapshotで上書きせず、新方式で処理を始めた未完了ジョブがあれば保留してから扱う。
