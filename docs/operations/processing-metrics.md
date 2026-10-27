# 工程時間と話者分離の状態を確認する

SQLiteの`stage`は再開・公開状態を表す。Minutes内部の文字起こしや話者分離の進捗は別の工程記録で確認する。`queued`表示だけで、Minutesが未実行・停止中とは判断しない。

この記録は`0003-long-audio-observability.patch`を含むMinutesと、対応するVMPで追加した。2026-10-27に本番へ導入し、通常workerの起動を確認した（[反映記録](../work/archives/2026-10-27-observability-cutover.md)）。待機3件は保留しており、実運用の工程ログは次の通常録音で確認する。導入・切替は[切替手順](minutes-cutover.md)、調査時の実測と適用範囲は[性能調査](../work/archives/2026-10-27-long-audio-performance.md)を参照する。

## 読む場所と意味

| 場所 | 記録 | 確認できること |
| --- | --- | --- |
| 設定したlogs配下の`worker.log` | `phase=attempt event=start/end` | 録音一回の試行の開始・終了、経過秒数、結果。再試行までの待機を含めない |
| 同上 | `phase=generation event=start/end`、`minutes_audio` | Minutesへの生成依頼から取得・検証・保存までの時間、原音byte数、音声秒数、RTF |
| 同上 | `phase=generation event=reuse outcome=cached` | 保存済み成果物を再利用したこと。新規生成時間と混ぜない |
| 同上 | `phase=publish event=start/end` | Notion保存・照合の呼出し時間と結果。保存途中・照合待ちはcompleteと区別する |
| data配下の`minutes/logs/minutes.log` | `transcribe.start/end` | 文字起こしの開始・終了、成功/失敗、所要時間 |
| 同上 | `diarize.start`、`diarize` | 話者分離の開始・終了、成功/失敗/スキップ、固定理由コード、区間数・ラベル数 |
| 同上 | `summarize.start/end` | Minutes内のまとめ・逐語録生成の開始・終了と所要時間 |

VMPの`id`は短縮した処理IDで、ログの時刻は既存のformatterが付ける。nativeの新規工程記録は`ts`、`duration_ms`、`extra.outcome`を使い、取得済みの音声時間があれば`extra.audio_seconds`と`extra.rtf`を加える。通常運用は単一workerなので、VMPの生成開始・終了時刻の間にあるnativeの工程記録を確認する。nativeの新しい`file`欄は固定の`audio`であり、原音名ではない。

音声時間の取得に失敗した場合、VMPは`unknown`、nativeは音声時間とRTFの項目なしで記録する。ゼロや非有限値を使って比率を補わない。録音一回の試行全体のRTFは、同じIDの音声秒数とattemptの経過秒数から計算できる。音声時間は新規生成時に取得するため、生成ログが保持期間外の公開再開では、RTFを取得できない場合がある。

## 判断するとき

RTFは処理秒数÷音声秒数。架空の120秒音声を30秒で処理した場合は0.25で、音声の再生時間の4分の1で処理したことを表す。Minutes処理全体、文字起こし、要約、Notion保存を別の測定範囲として読み、重なった範囲を合算しない。

開始があり終了がない場合、それだけでは停止と断定しない。実プロセスの存在、経過時間、CPU/GPU・メモリ、停止時刻と一緒に確認する。強制終了・電源断では終了記録が残らないことがある。標準エラーは既存どおり読み取って破棄し、任意の末尾文字列を通常ログへ出さない。

話者分離の`outcome=error`は`reason_code`で区別する。例えば`worker_timed_out`は一回のworkerの期限超過、`worker_busy`は前のworkerがまだ終了していない場合を表す。音声長の上限125分と、worker一回の上限900秒は別の制限である。失敗理由は既存のprocessing warningにも保持し、話者分離だけの失敗では匿名の議事録を届ける既存契約を維持する。

VMP側の新しい`reason`は`generation_pending`、`publish_pending`、`internal_error`等の安全な分類であり、元の例外本文ではない。具体的な既存の`error_code`は`status`で確認する。原音・成果物・投稿manifestを削除してやり直さない。

nativeログには変更前の記録や今回の対象外の記録も残る。共有するときは新規工程の時刻・所要時間・固定理由コード・数値項目だけを取り出し、`file`や`extra`全体、任意エラー本文、話者の由来をチャットやIssueへ転載しない。
