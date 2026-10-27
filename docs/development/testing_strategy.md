# 成果物横断の検証戦略

変更した成果物から検査を選び、何を確認できたかと何が未確認かを判断するための正本。検査コマンドの成功だけで、実録音・外部サービス・稼働workerの成功を示したとは扱わない。

依存とPython検査設定は [pyproject.toml](../../pyproject.toml) と [uv.lock](../../uv.lock)、命名・型・説明は [Python共通規約](python_conventions.md) を正本とする。テストの分類・配置・選び方・実I/Oの安全条件は [tests/AGENTS.md](../../tests/AGENTS.md)、補助スクリプトの変更は [scripts/AGENTS.md](../../scripts/AGENTS.md) を読む。層の責務は [実装規約](../../src/AGENTS.md) に従う。

## 変更対象から検証を選ぶ

1. [成果物ごとの検証契約](#成果物ごとの検証契約)から、正本・主検証・現在の入口を選ぶ。
2. [保証水準](#保証水準)を確認し、その検査で示せることと示せないことを分ける。
3. 処理結果へ影響する変更では、[取り込み・生成・保存・再開の対応](#取り込み生成保存再開の対応)から関連テストを選ぶ。
4. 実サービス・実録音が必要な確認は、[外部操作と実機確認の境界](#外部操作と実機確認の境界)に従い、通常の検査と分ける。

## 保証水準

| 水準 | 確認できること | 確認できないこと |
| --- | --- | --- |
| 文字列・ファイルの存在 | 必須項目、固定値、ファイルやパスの有無 | 対象形式の構文、実行時の意味、業務結果 |
| 構文・型・参照 | 形式を理解するツールによる構文・型・ローカル参照の整合 | 外部ツールやAPIの実際の応答、処理全体の完了 |
| 合成入力での実行 | 架空データ・一時領域・代替応答を使った、実行した経路の結果と後始末 | 代替したサービスや実機での成功、実会話の品質 |
| 異なる成果物間の契約 | 受け渡す項目・型・状態・内容が、実装した境界の両側で一致すること | 固定応答だけでは確認できない実Minutes出力や外部APIとの互換性 |
| 実機受入 | 特定の録音・設定・版・実環境で観測した一連の結果 | 未実施の条件、継続運用の時間保証、認識・話者推定の精度全般 |

複数の水準を組み合わせて確認する。例えばMarkdownのリンク検査は、説明の正しさや本文にあるコマンドの実成功を保証しない。代替MinutesがJSONを返した試験も、変更版Minutes自体が同じ出力を生成できることの証明にはならない。

## 成果物ごとの検証契約

実行定義は [Makefile](../../Makefile)、CIは [checks.yml](../../.github/workflows/checks.yml) を正本とする。CI欄の「check」は `make check`、「build」は `make build` を表す。対象pytestはcheck内の `make test` に含まれる。

| 変更対象・正本 | 主検証・現在の入口 | CI | 保証範囲と限界 |
| --- | --- | --- | --- |
| Python：`src/`・`scripts/`・`tests/`、pyproject設定 | `make lint`、`make typecheck`、`make test` | check | Ruffの静的検査、設定範囲の型、既存ケースの回帰。説明の意味はレビューで確認 |
| ソース配置・依存：[実装規約](../../src/AGENTS.md) | `make architecture`、[依存検査](../../tests/architecture/test_architecture.py) | checkのpytest | 層間の禁止依存やServiceのI/O境界。業務結果は別のテストで確認 |
| Minutesパッチ・ビルド：[固定元とパッチ識別情報](../../patches/minutes/upstream.json)、[ビルド入口](../../scripts/build_minutes.py) | `make test`内の[ビルド試験](../../tests/scripts/test_minutes_build.py)・[導入試験](../../tests/scripts/test_install.py) | checkのpytest | 固定情報・ハッシュ・パス、archiveとsidecar、既存成果物の保全。clone・cargo等は代替し、実Rustのコンパイル・パッチ適用・モデル実行は確認しない |
| native JSON・Markdown：[生成・保存方式](../project/architecture.md#まとめと逐語録の生成保存)、[Minutes Client](../../src/voice_minutes/clients/minutes.py)、[成果物検証](../../src/voice_minutes/models/minutes_validation.py) | `make test`内の[Client試験](../../tests/voice_minutes/clients/test_minutes_client.py)・[表示試験](../../tests/voice_minutes/components/test_minutes_rendering.py) | checkのpytest | 代替CLI・固定成果物による呼出契約、検証・整形・表示変換。実Minutesによる生成や出力形式の互換性は別確認 |
| SQLite・投稿manifest・backup：[保存と再開](../project/sequence.md#保存と再開)、[運用手順](../operations/README.md) | `make test`内の[公開試験](../../tests/voice_minutes/components/test_publishing.py)・[一連の処理](../../tests/voice_minutes/services/test_process_flow.py)・[backup試験](../../tests/voice_minutes/services/test_backup.py)・[切替試験](../../tests/voice_minutes/services/test_cutover.py) | checkのpytest | 一時SQLite・ファイルと代替Notionで、保存・照合・再開・保全を検証。稼働DBや実Notionの状態は保証しない |
| Python配布物：pyprojectのpackage設定・[同梱テンプレート](../../src/voice_minutes/templates/minutes/meeting-record.md) | `make build`と `make test`内の[配布試験](../../tests/packaging/test_packaging.py) | buildとcheckのpytest | wheel・sdist作成、別環境・リポジトリ外でのwheel導入、公開入口・同梱資源。実環境への導入完了は保証しない |
| shell：[scripts/vmp](../../scripts/vmp) | `make shell-check`（`bash -n scripts/vmp`） | check | 当該shellの構文。CLIの処理結果は[CLI試験](../../tests/voice_minutes/commands/test_cli.py)等で別に確認し、実サービス操作と分ける |
| LaunchAgent：[plist生成](../../scripts/install.py)、[サービス操作](../../src/voice_minutes/clients/worker.py) | `make test`内の[サービス試験](../../tests/voice_minutes/commands/test_service.py)。plist構文の専用自動検査入口は未導入 | checkのpytestのみ | launchctl等を代替した起動・停止・再試行の呼出制御。実plistの読込、実launchdの起動、iCloudアクセスは確認しない |
| 旧Shortcuts：[生成スクリプト](../../scripts/build_shortcuts.py)、[旧方式の記録](../work/archives/2026-10-24-iphone-shortcuts.md) | 生成形式・署名・端末動作の専用自動検査入口は未導入 | 専用検査なし | PythonファイルはRuff対象だが、それだけでは生成物・署名・iPhoneでの動作を保証しない。現行入力はJPR |
| Markdown：[文書一覧](../README.md)、各正本・規約 | `make docs-check` | check | 追跡対象とignore対象外の追加候補のローカルリンク・見出し参照。削除済みファイルは対象外。外部URL到達性・説明の意味は確認しない |
| GitHub Actions：checks.yml | `make workflow-check`（actionlint） | check | workflow構文・式の静的検査。triggerの発火・jobの実完了はCI runで確認 |

`make build`の実体は `uv build` であり、Python配布物を作成する。MinutesのRustビルドではない。`scripts/build_minutes.py` やinstallerの本実行も、通常の検査コマンドとして代用しない。ソース取得・ビルド・設定やモデルの変更を伴う操作は [初回セットアップ](../operations/setup.md) と [Minutes切替手順](../operations/minutes-cutover.md) で扱う。

## 取り込み・生成・保存・再開の対応

処理の正本は [処理シーケンス](../project/sequence.md)、完成出力は [業務フロー](../project/business_flow.md)。以下は検査を選ぶための対応表であり、処理方式を再定義しない。

| 変更する工程 | 既存テスト | 確認すること・代替している境界 |
| --- | --- | --- |
| 取り込み・重複防止 | [test_jpr.py](../../tests/voice_minutes/services/test_jpr.py)、[test_pipeline.py](../../tests/voice_minutes/services/test_pipeline.py) | 合成入力の受付、安定待ち、ローカル保存・重複防止。一部はprobe等を代替し、iPhone録音・iCloud同期は確認しない |
| Minutes生成・成果物再利用 | [test_minutes_client.py](../../tests/voice_minutes/clients/test_minutes_client.py)、[test_minutes_processing.py](../../tests/voice_minutes/components/test_minutes_processing.py) | 代替CLIの呼出し・設定、保存済み結果の再利用、保留・失敗の扱い。実モデルの認識・生成は確認しない |
| 表示変換・Notion保存と照合 | [test_minutes_rendering.py](../../tests/voice_minutes/components/test_minutes_rendering.py)、[test_publishing.py](../../tests/voice_minutes/components/test_publishing.py) | 固定成果物の話者表示、本文の順序・階層、分割保存と読み戻し。公開先はFakeNotionであり実APIではない |
| 停止・応答喪失後の一連の再開 | [test_process_flow.py](../../tests/voice_minutes/services/test_process_flow.py) | JPR相当入力から実Pipeline・一時SQLite・代替CLIの実子プロセスを通す。Notion追記応答喪失後の再起動で、生成一回・一ページ・原順全文・manifest完了・DB完了を検証。ffprobe・Minutes・Notionを代替する |
| 旧形式・非公開意図・復旧 | [test_legacy_publication.py](../../tests/voice_minutes/components/test_legacy_publication.py)、[test_cutover.py](../../tests/voice_minutes/services/test_cutover.py)、[test_backup.py](../../tests/voice_minutes/services/test_backup.py) | 固定した旧成果物の公開再開、送信禁止や既存設定・成果物の保全。一時データの試験であり、実backupから稼働を復旧した証明ではない |

対象を絞る例は `uv run --locked python -m pytest tests/voice_minutes/services/test_process_flow.py`。Python変更後は対象pytestに加え、`make lint`・`make typecheck`・`make test` を実行する。配置・依存変更では `make architecture` も確認する。

実録音を使う受入では、同期・取り込み・生成・Notion一ページへの全文保存と読み戻し・DB完了を実環境で確認する。既存の確認点は [切替手順](../operations/minutes-cutover.md#設定変更と起動確認) を参照する。通常テストの成功を、この実施結果として転記しない。

## 別形式の成果物を読む補助pytestの条件

対象形式を理解する専用ツールによる検査を主検証とし、PythonからJSON・Markdown・パッチ・plist等を読む補助pytestは、次をテストまたは隣接文書から追跡できる場合に用いる。

1. **境界契約**：どちらの正本の、どの項目・型・状態・入出力を対応付けるかを示す。
2. **補助が必要な理由**：専用ツールだけでは検出できない受渡しの不一致、または専用検査入口が未導入であることを示す。
3. **保証範囲と限界**：検出する不一致と、検出しない構文・実行結果・実サービスの挙動を分ける。
4. **置換・撤去条件**：専用検査へ移す条件と、補助pytestを維持・縮小・削除する条件を記録する。実装変更が必要なら所有Issueへ分ける。

例えば、固定JSONからNotion表示への変換試験はPython側の受渡しを確認するが、実Minutesの生成形式を検証しない。パッチのハッシュ・ファイル名の確認も、Rustの構文や適用・コンパイル成功を保証しない。文字列の存在や出現回数だけで、その形式の構文や業務結果を検証済みとしない。

移管先と同等の保証を確認するまで既存の安全検査を先に削除しない。アプリの振る舞い・依存方向を検査するpytestは、別形式への主検証の移管だけを理由に削除しない。

## ローカルとCIの入口

開発用依存は `uv sync --locked` で導入する。lycheeとactionlintはPython依存に含まれず、ローカルでは別途用意する。入口の実行定義をこの文書やworkflowへ複製せず、Makefileを参照する。

- `make check` はRuff、mypy、pytest、Markdown、workflow、shellの検査を組み合わせる。
- `make build` はPython配布物を作る。checks.ymlはmain push・PRで、Ubuntu / Python 3.11の単一jobから `make check`、続けて `make build` を実行する。
- 現在は文書だけの変更も同じCI経路で検査する。文書差分による検査選択や、分類別のCI jobはない。
- 文書だけのローカル変更では `make docs-check` と文章・根拠のレビューを行う。workflowを変更した場合は `make workflow-check`、shellを変更した場合は `make shell-check` と関連pytestも選ぶ。全体の組合せを確認する場合は `make check` を使う。

### Python対応範囲の検証

対応下限はPython 3.11。`pyproject.toml` のmypy設定は `files = ["src"]`、`strict = true` であり、`make typecheck` は追加のパス指定をせずに適用する。`tests/` と `scripts/` は現在のmypy検査対象外。Ruffやpytestの成功を、その型検査まで完了した根拠にしない。

CIのPython 3.11は、Linuxで実行できるテストと配布物作成の確認。macOS専用の挙動は別に確認する。[test_macos.py](../../tests/voice_minutes/clients/test_macos.py) はDarwinでは子プロセスから実カーネルI/O policy APIを呼び、Darwin以外ではskipする。ユーザーのiCloudデータをダウンロードする試験ではない。LinuxでのskipをmacOS動作確認として数えない。

### 未導入の検査と後続作業

Unit・Integration・E2Eの分類・実I/O境界・テストの選び方は [tests/AGENTS.md](../../tests/AGENTS.md) に定める。分類markerの付与・自動判定と共通実行ガード、分類別Make入口、規約専用の検査器・pre-commit・doctest自動収集は未導入。既存packaging試験の個別timeoutとthread試験の異常時cleanupの不足は、同書の [未自動化と既存試験の不足](../../tests/AGENTS.md#未自動化と既存試験の不足) に確認箇所・所有Issue #7・解消条件を記録する。規約の文書化と安全対策の実装完了を分け、日本語Google Style、Given / When / Then、名前や分割の妥当性も現在はレビューで確認する。

実機受入手順の独立した整備は [#8](https://github.com/kyouyap/voice-minutes-pipeline/issues/8)、詳細な外部連携・保存形式の正本は [#9](https://github.com/kyouyap/voice-minutes-pipeline/issues/9) で扱う。これらのIssue作成や文書化を、検査の実装・実機受入の完了としない。

## 外部操作と実機確認の境界

通常のテストは架空データ、一時領域、FakeNotionや代替CLIを使い、Notion・Codex・Minutesの実サービスやモデルダウンロードを呼ばない。実際のAPIやCLIが必要な確認は、対象・保存先・副作用を明示し、実環境操作への利用者の承認を確認してから通常テストと分けて行う。

インストーラー、worker起動、モデル取得、Notion投稿、実録音の再処理を、検査のつもりで実行しない。稼働環境の変更は [運用手順](../operations/README.md)、Minutes切替は [切替手順](../operations/minutes-cutover.md) に従う。認識・話者推定の精度評価は、保存・再開・表示形式の検証と区別する。実音声・会話本文・認証情報をGit、fixture、通常ログ、stdout/stderr、CI成果物へ含めない。

検証結果には、実行したコマンド、対象のcommit・版・環境、成功・失敗・skip、保証範囲と未確認項目を残す。ツール未導入、未実施、skipは成功に含めない。合成検証・worker起動・実録音の一連処理は、それぞれの根拠を [検証記録](../work/verification.md) に分けて記録する。
