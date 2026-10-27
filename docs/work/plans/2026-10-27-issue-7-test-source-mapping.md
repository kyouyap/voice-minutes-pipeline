# テストの責務別配置と分類規約の実行計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** テストをsrcの責務に対応させ、分類・実I/O境界と変更時の選択基準を定義する。

**Architecture:** テストは責務別に配置し、分類は独立した規約とする。全体実行は既存の再帰的なpytest入口を使う。

**Tech Stack:** Python 3.11+、uv、pytest、Ruff、mypy、lychee。

**Spec:** [設計](../specs/2026-10-27-issue-7-test-source-mapping-design.md)。詳細はresolveによる自律判断であり、人間による本計画の承認は未確認。

## Global Constraints

- 全22ファイル・210ケースを保持し、テスト名、assert、parameter、marker、fixtureの意味を変えない。
- アプリコード・依存は変更しない。
- 共有データを提供するテストmoduleへのimportは`tests.*`で明示する。
- 過去の設計・計画・検証記録の実行パスは当時の証跡として保持する。
- marker付与、分類別Make入口、共通実行ガード、既存テストのI/O改修は今回実装しない。
- 実録音・実Notion・実Minutesモデル・常駐workerの操作も対象外とする。
- 新規・変更する説明は日本語とし、reader-oriented-writingを適用する。新規補助関数はPython共通規約に従う。

## Review Focus

- ディレクトリ移動で別テストのhelper importが壊れる：Task 1のcollection比較と単独ファイル実行で確認する。
- テストpackageがアプリを隠す：Task 1でpackage化し、本体importと配布試験のroot計算を確認する。
- 架空のE2E保証を増やす：Task 2で`run_once`入口と実API代替を照合する。
- 新規規約だけで既存test全適合と誤認する：Task 2でtimeout・cleanupの既存差分を明示する。
- 現行リンクを壊す／過去の証跡を書き換える：Task 1で現行参照だけ更新し、Task 2でdocs-checkを実行する。

---

### Task 1: テストを責務別に移動し、実行と現行参照を保つ

**Files:** 設計の配置表にある22ファイルを移動。Create: 移動先各ディレクトリの`__init__.py`と`tests/__init__.py`。Modify: `Makefile`、`docs/development/testing_strategy.md`、`docs/project/architecture.md`、`docs/project/sequence.md`、`tests/AGENTS.md`の既存パスのみ。

**Interfaces:**
- Consumes: 設計の配置表、移動前manifest `/tmp/vmp-issue7/before.json`、収集plugin `/tmp/vmp-issue7/collection_manifest.py`。
- Produces: 新配置の22ファイルとqualified import。Task 2が文書例の参照先として使う。

- [ ] 設計の配置表をJSON対応表としてSDD workspaceへ保存する。
- [ ] `git mv`で22ファイルを移動し、空の`__init__.py`、共有module import、root算出、現行参照を更新する。
- [ ] 移動後manifestを同じpluginで採取し、対応表でパスを正規化した前後の全レコードを比較する。期待値は210件・差分0。fixtureを供給するmoduleの同一性もimport差分で確認する。
- [ ] 全collectionに加え、共有importを使う新配置の`test_minutes_rendering.py`・`test_cutover.py`・`test_minutes_build.py`を単独ファイル指定で実行する。`make architecture`と`tests/packaging/test_packaging.py`も実行し、全成功を確認する。
- [ ] 差分を自己レビューし、対象ファイルのみcommitする。移動は振る舞い変更を伴わないため、新たな失敗テストや規約をなぞるテストを追加しない。

### Task 2: 分類・実I/O境界とテストの選び方を正本へ記載する

**Files:** Modify: `tests/AGENTS.md`、`docs/development/testing_strategy.md`（分類規約の案内と#7の未対応記載だけ）。

**Interfaces:**
- Consumes: Task 1の配置。実I/Oの根拠は既存testのassert・起動処理で確認する。
- Produces: tests/AGENTSを分類・配置・安全条件の正本にし、検証戦略との分担を保つ。

- [ ] Unit・Integration・E2Eの定義と、配置・保証水準との違いを記載する。
- [ ] process/thread/network/file・SQLite/時間の分類別ルール、代替、隔離、timeout、成功失敗時cleanupを記載する。ファイルやSQLiteを使う既存試験はIntegrationとし、公開入口を通らない一連フローをE2Eとしない。
- [ ] ソース責務・補助script・配布・architectureの配置と変更時の選び方、JPR・代替Minutes実process・FakeNotion応答断再開・Darwinの具体例を記載する。
- [ ] 自動marker/guard/分類別入口の未導入と、既存packagingの個別timeout・thread試験の異常時cleanupの不足を確認箇所・撤去条件付きで示す。通常の規約例外として固定しない。
- [ ] `make docs-check`と記述の根拠を確認し、自己レビュー後commitする。文書だけをなぞる新規テストは追加しない。

## 統合と最終検証

両taskに独立した仕様・品質レビューを行い、最後にbranch全体を別のreviewerが確認する。Critical / Importantだけをblockingとする。最終treeをcommitし、cleanであることを確認してから`make check`、`make architecture`、`git diff --check b6d7c7f8dc5e64c49f829d0db04e261e0aee4ec5 HEAD`を各1回実行する。全pytestにはwheel試験を含むため、追加の`make build`は不要。最終HEADと時刻・結果・未実施範囲をPRへ記録し、branchへpushして`Closes #7`付きPRを作成・読み戻しする。

自己レビュー：設計の全受入条件を2 taskと最終検証へ対応させた。アプリの振る舞い変更はなく、新規TDD対象はない。配置と規約は独立して評価できるため2 taskに分け、22ファイルの移動は一つの同形taskとしてまとめた。
