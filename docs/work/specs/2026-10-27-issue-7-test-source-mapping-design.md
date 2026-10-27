# テストの責務別配置と分類規約

Issue [#7](https://github.com/kyouyap/voice-minutes-pipeline/issues/7)の分類・実I/O規約に加え、利用者が2026-10-27に追加した「account_meと同様にテストをsrcへ対応させる」範囲を実装する。`sec`は`src`と解釈した。設計上の詳細は`resolve`による自律判断であり、本書を利用者が承認したとは記録しない。

## 目的と制約

実装者が変更した責務からテストを探し、新規テストの分類と実I/Oの扱いを判断できるようにする。開始baseはmainの`b6d7c7f8dc5e64c49f829d0db04e261e0aee4ec5`。全22ファイル・210ケースを保持し、テスト名、assert、parameter、marker、fixtureの意味を変えない。アプリコード・依存は変更しない。

複数のテスト責務と実行入口・文書の参照を変更するため、`architectural`経路を選ぶ。アプリの依存方向、保存形式、外部書込み、稼働workerの操作は変更せず、`high-risk`には該当しない。

## 比較した案

| 案 | 判断と理由 |
| --- | --- |
| 平坦な配置のまま対応表だけ追加 | 変更は小さいが、利用者が追加した実配置の対応を満たさない |
| Unit・Integration・E2Eを最上位にする | 同じソース責務が分類ごとに分散する。account_meの責務別配置とも異なる |
| ソース責務を主軸にし、分類を独立した判断基準にする | 採用。account_meの`test/account_me/`と同じ考え方で、`tests/voice_minutes/`以下を対応させる |

## 配置契約

[実装規約](../../../src/AGENTS.md)の責務を基準にし、import先すべてへの一対一対応は求めない。Serviceを通して工程をつなぐ試験はService側へ置く。専用テストがない層の空ディレクトリは作らない。既存ファイルは分割せず、複数責務を公開する旧互換入口の試験だけpackage直下へ置く。

すべて移動元は`tests/`直下。ファイル名は保持する。

| 移動先 | ファイル | 主な検証責務 |
| --- | --- | --- |
| `tests/voice_minutes/commands/` | `test_cli.py`, `test_service.py` | CLI・管理操作・サービス操作の公開入口 |
| `tests/voice_minutes/services/` | `test_pipeline.py`, `test_cutover.py`, `test_basic_pipeline_rollback.py`, `test_process_flow.py`, `test_backup.py`, `test_jpr.py` | RecordingPipeline・Maintenanceによる取り込み、再開、復旧の組合せ |
| `tests/voice_minutes/components/` | `test_minutes_processing.py`, `test_minutes_rendering.py`, `test_publishing.py`, `test_legacy_publication.py`, `test_records.py`, `test_rendering.py` | 生成依頼、公開・表示、旧成果物の検証・表示 |
| `tests/voice_minutes/clients/` | `test_minutes_client.py`, `test_resource_policy.py`, `test_macos.py` | 代替CLIとの契約、子プロセスとOS境界 |
| `tests/voice_minutes/` | `test_integrations.py` | 旧`integrations.py`のNotion・プロセス操作と例外の互換入口 |
| `tests/scripts/` | `test_install.py`, `test_minutes_build.py` | installer・Minutesビルド補助 |
| `tests/packaging/` | `test_packaging.py` | wheelの導入・公開入口・同梱資源 |
| `tests/architecture/` | `test_architecture.py` | 層間依存とI/O責務 |

共有データを提供するテストmoduleへのimportは`tests.*`で明示する。`tests/voice_minutes/`が本体packageを隠さないよう、各テストディレクトリを`__init__.py`でpackageにする。共通fixture基盤や独自のimport操作は追加しない。`__file__`からのroot計算は移動先深さへ追従させ、Makefileと現行文書の参照を更新する。過去の設計・計画・検証記録の実行パスは当時の証跡として保持する。

## 分類・実I/O規約

分類と配置・保証水準は別の軸とする。Unitは同一processでの規則・変換と代替境界、Integrationは部品の組合せや実ファイル・SQLite・子プロセス・OS境界、E2Eは利用者の公開入口から対象の主要終端までを確認する。`run_once`から始まる既存の一連フローはIntegrationであり、実機E2Eや公開CLIからのE2Eと呼ばない。

正本は[tests/AGENTS.md](../../../tests/AGENTS.md)。プロセス、thread、通信、ファイル・SQLite、実時間の許容・代替・隔離・timeout・cleanup、変更時の選び方、既存例を定める。[検証戦略](../../development/testing_strategy.md)は成果物・保証水準・CIの正本を維持し、詳細を重複させない。

既存の一部には個別timeoutや失敗時cleanupが不十分な箇所がある。規約の記載だけで全既存テストの適合を宣言せず、該当箇所と解消条件を明記する。marker付与、分類別Make入口、共通実行ガード、既存テストのI/O改修は今回実装しない。実録音・実Notion・実Minutesモデル・常駐workerの操作も対象外とする。

## 受入と検証

1. 移動前後のcollection manifestでパスだけを対応表に従い正規化し、210ケースの識別子・marker引数・fixture名・parameterが一致することを確認する。順序、集合、object address、NaNなどの表現差は意味に影響しない形で比較する。
2. 移動で壊れやすい共有import、root計算、単独ファイル実行、`make architecture`を確認する。
3. 最終commitのcleanなtreeでRuff・mypy・全pytest・architecture・docs-check・diff-checkを実行する。分類別実行や実外部サービスの成功は主張しない。

新規ADRは作らない。[設計判断の索引](../../project/decisions/README.md)にあるソース責務・依存の判断を変えず、その責務にテストを対応させるため。自己レビューでIssueの完了条件・利用者の追加範囲・既存正本との整合を確認した。
