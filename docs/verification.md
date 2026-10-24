# 2026-10-24 詳細会話記録への改定

- 全87自動テストとruffを確認。既存50テスト時点からあるSQLite接続のResourceWarningは引き続き観測されるが、テスト失敗はない。
- 架空の打ち合わせ・家族・アイデア・雑談・混在会話を、実際のCodex CLI（設定モデル `gpt-6.1-sol`、専用ChatGPT認証）で評価。5ケースすべてで構造、原文対応、重要語、決定・ToDoの扱い、話者の非推測、本文への機械的な参照の非表示を確認。合計41発言。出力Markdownを読み返した。
- 評価JSONと読み返し用Markdownは `.runtime/evaluations/20261024-detailed-records/` に保持。これらの架空会話は実Notionへ投稿していない。
- 長文の欠落・重複・話題再訪、原文とセグメント不一致、3段の応答、100ブロック超、日本語のバイト上限、ページネーション、追記成功後の応答断、未送信との区別、不一致・壊れたマニフェストを自動テストで確認。
- Notionの会話ログの標準ビューから処理IDを非表示にし、取得し直して表示プロパティを確認。残りの列順は従来の順序を維持。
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

**完成条件は未達です。** [初期設定](setup.md) と [iPhone設定](iphone.md) を実施して実E2Eを通すまでは、日常利用の2操作・無人運用が確認できたとは扱いません。

## 2026-10-23 サービス再起動の修正

- 本人の`enable-cloud --optout-confirmed`後、旧`service restart`のbootstrapがエラー5で失敗。サービス登録は消えている一方、plistの構文・所有者・実行パスは正常。録音・文字起こし・SQLiteの処理待ちは残っている。
- 旧コードはbootout直後にbootstrapし、失敗時の待機・復旧がなかった。通常の再起動をSIGTERM＋KeepAliveへ変更。停止中の起動にはEIOだけの上限付き再試行を追加。失敗時はサービス固有の診断情報を表示する。
- 修正前に追加回帰テスト6件中4件が失敗、修正後は6件すべて成功。uv環境の全44テストとruff checkが成功。
- 制限付き開発環境でのbootstrapもエラー5。OSの詳細ログ取得はsandboxにより拒否されたため、本人の通常ターミナルでの再起動結果は別途確認が必要。登録解除との競合が本人のエラーの唯一の原因だったと断定しない。
