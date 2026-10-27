# 工程記録の本番反映とworkerの復旧

2026-10-27、利用者の依頼により観測性の修正をmainへ統合・pushし、変更版Minutesを導入して通常workerを起動した。2026-10-27T13:16:38.215271+09:00時点で単一worker、heartbeatの継続、SQLite整合性を確認した。既存12件は完了9件・待機3件のまま保持し、待機3件だけを保留した。

## 統合と導入した版

| 項目 | 確認結果 |
| --- | --- |
| mainの統合commit | `def68afd7a3decd420a0f5215a09cdeb13c46567`。既存のorigin/main `5b8ef00`を含む。push後のremote SHA一致を確認 |
| 他の作業との統合 | mainのテスト再配置を保持し、追加した2ファイルとimportを追従。文書索引の競合は両方の行を保持して解消 |
| Minutes | `minutes 0.30.10-vmp.b453e8f4488c8b06fadcfcc0c00857cfb7ebcc1771807f20e6a61342c68b0fb1` |
| binary SHA-256 | `9dcbdbf5af454b64c90560c8caa698d135597be9112808acb3ddf6997f9e3176` |
| archive SHA-256 | `cd8745dd5cf5053a1c54d21486c32e10981f7c6b23a9add1524959ab11e8fc69` |
| ビルド元 | v0.30.10、`8f4aa2fbeea7e7563341c334949d016053403d33`へ全3patchを適用。ビルド元1,526ファイルの全件一致を確認 |
| 導入経路 | 検証済みbinaryを変更せず正規archiveとsidecarへ梱包し、既存`install_local_minutes`でdigest別の新規ディレクトリへ導入。4ファイルのSHA、版情報、共有libraryの読み込みを確認 |
| 変更した設定 | VMPの`processing.minutes_bin`のみ。元native設定・モデル・並列度・900秒期限・VMP/agentの時間上限・送信先・認証・plistを維持 |

配布用archiveと隣接する`.build.json`は、私有操作記録の`release/minutes-observability.tar.gz`へ保存した。旧binaryと旧archiveは削除していない。

## 待機ジョブと既存データ

1. 停止中のサービス・worker lockの解放・SQLite `integrity_check=ok`を確認した。
2. 待機3件は`blocked=0`のため、そのまま起動すると生成・外部送信へ進むことを確認した。3件ともDBのNotion ID/URLはなく、Notionの処理ID照会も0件だった。
3. 退避・復元確認後、worker lock内の一つのtransactionで対象3件の`blocked`だけを1へ変更した。stage、エラー、試行回数、再試行時刻、更新日時を含む他の値は保持した。IDと変更前の全行は私有操作記録に保存した。
4. 起動後も完了9件と保留3件を保持した。その他17表とschema、既存865成果物のSHA・mtime・権限は切替前と一致した。録音・議事録・投稿manifestは再生成・削除していない。
5. Notionの既存9ページは読み取り可能で、切替前後のページID・最終更新時刻・削除状態が一致した。保留3件のページ照会も0件のまま。Notionへ書き込んでいない。

保留した処理IDの先頭は`2a543a1e1e6f`、`aa7adb803625`、`0d14d47b1373`。利用者から対象を指定した再開依頼があるまで保留を維持する。起動直前にiCloudの対象4ファイルがすべて登録済みで、未登録がないことを確認した。以後、新しく同期される録音は通常どおり処理対象になる。

## バックアップと復旧

退避先は`/Users/ogatatakuya/Library/Application Support/voice-minutes-pipeline-backups/20261027-131111-observability-cutover`。原音、新旧成果物、SQLite snapshot、投稿manifest、元・実効設定、template、旧runtimeとbuild情報、LaunchAgent、旧履歴を私有領域へ保存した。ファイル照合と10個のSQLite整合性検査が成功した。静的な旧履歴DBはWALがない場合に限りimmutableな読取接続で検査した。

別の私有領域へコピーし、dataだけを復元先へ向けて`status`を実行した。12件の読取りが成功し、DBと設定のSHA・mtime・権限が不変だった。workerは復元領域で起動していない。設定内の絶対参照は保持しており、別パスでの生成・投稿の復旧までは検証していない。専用認証とモデルは元の場所に保持し、退避へ含めていない。

外付けSSDは書き込み権限がなく保存できなかったため、内蔵disk内のdata外側へ退避した。この退避は切替時の復旧用であり、disk故障への備えではない。

私有操作記録は`/Users/ogatatakuya/Library/Application Support/voice-minutes-pipeline-operations/20261027-131111-observability-cutover`。変更前行、設定・成果物照合、Notionの読取り結果、復旧手順を保存した。不整合時は新workerを止め、切替後の現在DB・manifest・Notion状態を保全してから、旧binary設定または旧commitの隔離checkoutへ戻す。切替前DBを現在DBへ上書きせず、保留3件は維持する。共通の[切替・rollback手順](../../operations/minutes-cutover.md)を使う。

## 検証と未確認

| 確認 | 結果・範囲 |
| --- | --- |
| 統合後のPython | worktreeと主checkoutで各223 passed。主checkoutは27.54秒。Ruff、mypy48 source files、Markdown検査成功 |
| GitHub CI | [統合commitのChecks](https://github.com/kyouyap/voice-minutes-pipeline/actions/runs/40448524724)成功 |
| 起動・接続 | main checkoutのPythonでPID `21913`が1件、launchd PID・DB PID一致、worker lock保持、heartbeat更新継続。`healthcheck --remote`は全項目成功 |
| ログ | workerが設定した`worker.log`を開いていることを確認。処理対象を保留したため生成・公開の開始はなく、nativeログのサイズも不変。新工程ログの内容・時間・機密非露出は合成テストで確認 |
| 実データ | 新しい実録音の作成、既存音声の再処理、実Codex生成、Notion書込みは本切替で実施していない |

実際の生成・話者分離・Codex・Notion保存で新工程ログが揃うことは、次の通常録音で確認する。モデル変更、話者分離の並列化、タイムアウト変更、認識・話者推定の精度評価は行っていない。[工程記録の読み方](../../operations/processing-metrics.md)を参照する。
