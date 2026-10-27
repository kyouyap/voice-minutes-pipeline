# テストの規約

`tests/`には、架空データと隔離した保存先で再現できる振る舞いのテストを置く。本書を分類・配置・実I/Oの安全条件・テストの選び方の正本とする。[共通指示](../AGENTS.md)、[Python共通規約](../docs/development/python_conventions.md)、[実装規約](../src/AGENTS.md)を適用する。検査コマンドとCI・実機確認の範囲は[成果物横断の検証戦略](../docs/development/testing_strategy.md)を読む。

## 説明とテストの単位

- 新規・変更するテストとfixtureは英語ASCIIの`snake_case`で命名する。テストのdocstringは日本語でGiven（前提）/ When（操作）/ Then（期待する結果）を説明する。fixtureと補助関数は日本語のGoogle Style docstringに従う。
- 一つの振る舞いを単位にし、正常系・異常系・境界値を確認する。Thenは戻り値・状態・例外・副作用のassertに対応させ、実装の行順や同じ文言の存在だけを固定するテストを追加しない。
- 配置・依存の変更では`architecture/test_architecture.py`を確認する。実装の責務を変更した場合は、公開契約と失敗・再開のテストを併せて更新する。
- 既存のunittest形式とpytest形式を、無関係な変更で一括移行しない。命名・docstringの意味はレビューで確認し、専用自動検査があると想定しない。

## 配置とテストの選び方

配置は検証対象の責務に合わせる。Unit・Integration・E2Eの分類別ディレクトリには分けず、複数の責務を通る試験は主に検証する責務へ置く。

| 変更対象 | 配置・選ぶ試験 |
| --- | --- |
| CLI引数・設定確定・終了コード・サービス操作 | `voice_minutes/commands/`。`test_cli.py`・`test_service.py`で公開入口の呼出制御を確認する |
| 取り込みから保存・再開までの進行 | `voice_minutes/services/`。JPRは`test_jpr.py`、停止・成否不明後の再開は`test_process_flow.py`、旧入力は`test_pipeline.py`、保全・復旧は`test_backup.py`・`test_cutover.py`等を選ぶ |
| 生成依頼・表示変換・公開・照合など個々の操作 | `voice_minutes/components/`。変更した操作に対応する試験を選び、公開変更では`test_publishing.py`の再送・読み戻しも確認する |
| CLI・HTTP・ファイル等の具体的な境界操作 | `voice_minutes/clients/`。Minutesの呼出契約は`test_minutes_client.py`、OS固有の境界は`test_macos.py`、資源制御は`test_resource_policy.py`を選ぶ |
| 値・検証規則、設定の読込・検証 | 対象を分離して追加する際は`voice_minutes/models/`・`voice_minutes/config/`へ対応させる。現時点では専用ディレクトリはなく、既存の設定試験は`voice_minutes/clients/test_minutes_client.py`等に含まれる |
| 旧互換入口をまたぐ連携 | `voice_minutes/test_integrations.py`。Notion呼出契約、子プロセス停止、例外の同一性等を確認する |
| 補助スクリプトの実装 | `scripts/`。ビルドは`test_minutes_build.py`、導入は`test_install.py`。実装が使う外部コマンドの代替範囲も確認する |
| wheel・同梱資源・リポジトリ外での公開入口 | `packaging/test_packaging.py`。配布物の作成・別環境への導入と入口・資源の確認を選ぶ |
| ソースの配置・依存方向 | `architecture/test_architecture.py`。業務結果を示す試験とは分ける |

対象を絞る例は`uv run --locked python -m pytest tests/voice_minutes/services/test_jpr.py`。共通fixture・補助関数や境界契約を変える場合は利用側の試験も選ぶ。Python変更後の必須検査、全体検査とCIは[検証戦略](../docs/development/testing_strategy.md#ローカルとciの入口)に従う。

## Unit・Integration・E2Eの判定

実際に通る境界でケースごとに判定する。配置やファイル名、実行速度、markerの有無だけで判定しない。同じファイルに分類の異なるケースがあってよい。分類は試験の構成を示し、[保証水準](../docs/development/testing_strategy.md#保証水準)は何を確認できたかを示す。Integrationであることだけで実サービスの互換性を保証しない。

| 分類 | 条件と保証範囲 |
| --- | --- |
| Unit | 一つの規則・操作を同一process内で検証し、実I/Oを行わない。境界はmock / fakeへ差し替え、結果と必要な呼出しを確認する |
| Integration | 複数の部品や、ファイル・SQLite・子プロセス・OS API等の実境界を組み合わせる。合成データと代替サービスで、実際に通した境界の契約・保存・停止・再開を確認する |
| E2E | 利用者が使う公開入口から主要な処理終端までを通す。実行入口・終端・代替境界・環境・timeout・成功失敗時の後始末を明示する。CLIの`--help`だけでは業務フロー全体のE2Eとしない |

具体例：

1. `services/test_jpr.py`は、一時フォルダへJPR相当の合成コンテナを置き、`run_once`で受付・重複防止を確認するIntegration。iPhone録音やiCloud同期を保証しない。
2. `services/test_process_flow.py`の`test_minutes_process_restart_publishes_once`は、実Pipeline・一時SQLite・代替ffprobeと代替Minutesの実子プロセス・FakeNotionを使うIntegration。追記の応答喪失後の再開で、生成一回・一ページ・原順全文・manifestとDBの完了を確認する。`run_once`を直接呼ぶため公開入口からのE2Eではなく、実Minutes・実Notionの成功も示さない。
3. `clients/test_macos.py`のDarwin限定試験は、子プロセスから実カーネルI/O policy APIを呼ぶIntegration。ユーザーデータは取得せず、Darwin以外ではskipする。Linuxでの成功やskipをmacOS実機確認へ広げない。

## 実I/Oと資源の安全条件

Unitでは、テスト本体だけでなくfixture・補助関数・呼出先も実I/Oを行わない。Integration / E2Eで実境界が必要な場合は、次の条件を満たす。実境界の意味を確認する試験を、速度だけを理由にmockへ置換しない。

| 境界 | Unitでの代替 | Integration / E2Eでの条件 |
| --- | --- | --- |
| process | 起動・終了をmockし、引数や結果を確認 | 起動ごとに有限のtimeoutを設ける。終了・取消・timeout・assert失敗を含め、子process群を停止し回収する |
| thread | 同期処理を直接呼ぶか、起動・同期をfakeにする。実threadを開始しない | 停止手段と有限の待機・joinを持つ。成功失敗の両経路で終了を確認し、daemon指定だけで後始末を代用しない |
| network・socket | opener等の境界をfakeにし、実接続しない | 通常はFakeNotion等を使う。local serverが必要ならloopback・専用port・有限timeoutへ隔離し、接続とserverを成功失敗時とも閉じる。実サービスは通常検証の対象外 |
| ファイル・SQLite | メモリ上の値やmock / fakeを使う | `tmp_path`または`TemporaryDirectory`へ隔離する。一時ファイル・一時SQLiteも実境界なのでIntegrationとする。接続・handleを閉じ、成功失敗時とも回収する |
| 時刻・待機 | fake clock、`now`引数、patchを使い、正の`sleep`や実同期待機をしない | 実待機が必要な理由を示し、期限を設ける。retry・timeoutの論理は可能な限り時刻注入で確認する |

- ユーザーのHOME、iCloud入力、稼働workerのDB・設定・ログを試験先にしない。環境変数・設定も試験用に隔離する。
- 実録音、会話本文、認証情報、話者の由来情報をfixture・標準出力・ログ・Gitへ持ち込まない。固定した架空の内容とテスト専用の認証ダミー値を使う。
- Notionは`voice_minutes/components/test_publishing.py`のFakeNotion等、Minutesは代替CLIやmockを使う。通常のテストからNotion、Codex、Minutesの実サービスやモデルダウンロードを呼ばない。書き込み成否不明・再試行・成果物再利用を実サービスへの再送で検証しない。
- 資源はfixtureの後処理、context manager、`try/finally`等で回収する。実録音の再処理・実Notion投稿・常駐workerの停止や切替は、[検証戦略の外部操作境界](../docs/development/testing_strategy.md#外部操作と実機確認の境界)に従う。

## 未自動化と既存試験の不足

本書は規約であり、分類markerの付与・自動判定、Unit境界の共通実行guard、分類別Make入口は未導入。markerなしをUnitとみなさず、実行内容をレビューして上記の分類・安全条件を確認する。別プロジェクトの自動guardや分類別入口が本リポジトリでも動くとは扱わない。

次は[#7](https://github.com/kyouyap/voice-minutes-pipeline/issues/7)が所有する既存不足であり、恒久的な免除ではない。本変更では実装を改修しない。

| 確認箇所・不足 | 解消・本記載の撤去条件 |
| --- | --- |
| `packaging/test_packaging.py`の`test_clean_wheel_runs_outside_checkout`：build・venv作成・install・入口と資源の確認に使う`subprocess.run`に個別timeoutがない | 各呼出しに有限timeoutを設定し、timeout時にもprocess回収・一時環境の後始末を確認する |
| `voice_minutes/test_integrations.py`の`test_stop_cancels_the_active_child_group`：通常経路では取消とjoinを行うが、途中例外時のthread・子process回収を保証する後処理がない | `try/finally`等で取消・有限join・子process回収を成功失敗の両経路へ適用し、途中失敗でも残留しないことを確認する |

分類の自動化や上記の不足を解消した際は、実装と検証の根拠を確認して未導入・不足の記載を更新する。文書化だけを実装完了としない。
