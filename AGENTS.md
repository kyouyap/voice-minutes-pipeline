# プロジェクト共通指示

MoneyForward から家計・資産データを取得し、カテゴリ補完・ラベル品質管理と BigQuery 同期を行う。Python 3.11+、uv、Ruff、mypy、pytest を使用する。依存と開発設定の正本は `pyproject.toml` と `uv.lock` である。

## プロジェクト目的と正本

- 業務ルールと情報の管理場所は [プロジェクトコンテキスト](docs/project/project_context.md)、モジュール構成と依存は [アーキテクチャ](docs/project/architecture.md) を正本とする。
- 利用者向けのセットアップ、実行方法、環境変数は `README.md`、進捗と未着手項目は GitHub Issue、Pull Request を正本とし、設計・計画の記録は `docs/work/` の状態索引から読む。
- 詳細な設計・運用手順は対象機能の正本へ置き、このファイルと `README.md` には判断に必要な案内だけを置く。

## 作業対象別の読込経路

- 作業前に [プロジェクトコンテキスト](docs/project/project_context.md) と [アーキテクチャ](docs/project/architecture.md) を読む。
- 設計・実装・レビュー前に[設計判断の索引](docs/project/decisions/README.md)を読み、対象領域の判断理由・採否と現行正本を確認する。判断変更・正本との矛盾・承認は同索引の更新手順に従い、AIは自己承認しない。
- Python コード（`src/`、`test/`、`bin/`、`notebook/category_data_audit/`、`notebook/category_classifier_comparison/`）は [Python共通規約](docs/development/python_conventions.md) を読む。
- `src/` は [実装規約](src/AGENTS.md)、`test/` は [テスト規約](test/AGENTS.md)、`terraform/` は [Terraform規約](terraform/AGENTS.md) を読む。テスト変更では対象機能の実装規約も読む。
- Python 以外を含む検証手段は [成果物横断の検証戦略](docs/development/testing_strategy.md) を読む。対象ディレクトリの親にある `AGENTS.md` も確認する。

## 共通の安全・検証原則

- 新しいコードの前に既存の実装とテストを確認し、変更対象に対応する正本と native tool を選んで必要な検証を実行する。
- Python を変更したときは Ruff、mypy、pytest を実行する。配置・依存を変更したときはアーキテクチャテストも実行する。
- 型の検査範囲と実行方法は [Python共通規約](docs/development/python_conventions.md#型ヒントと検査範囲) に従う。
- 認証情報、Webhook secretは形式を問わず Git、コンテナイメージ、ログ、fixture、標準出力へ持ち込まない。家計データも同様とし、検証目的、対象Issue、許可・禁止項目、保持条件を明記した`notebook/**/*.ipynb`だけは最小項目の例外にできる。実取引をJSON/JSONL/CSV/Parquet、fixture、通常ログ、標準出力へ追跡記録しない。
- [#248](https://github.com/kyouyap/account_me/issues/248)の任意Jev履歴だけは、本人が明示した専用Langfuse Cloud・専用GCS保存先・明示起動したローカル復元先への限定保存を許可する。許可schema、本人のみの初期アクセス、保持・削除と連携廃止時の撤去条件は[承認済み設計](docs/work/specs/2026-10-07-issue-248-langfuse-dual-write-design.md#3-分類履歴と運用記録)を読む。通常ログ・Git・fixture・stdout/stderr・CI成果物への保存は許可しない。Notebookの例外は維持する。
- 実データを保持できるのは`notebook/jev_shadow_evaluation.ipynb`だけである。目的は[Jev読取専用評価](https://github.com/kyouyap/account_me/issues/135)に限定する。
  許可項目は摘要、金額、対象月、分類結果・確率差、利用者評価と妥当カテゴリだけとする。
  日付、取引ID・case ID、金融機関、既存メモ、credentialは含めない。
  保持は[通常カテゴリ補完への導入判断](https://github.com/kyouyap/account_me/issues/136)までとし、継続が不要なら削除する。
  このNotebook以外の追跡Notebookはexecution countを`null`、outputを空に保つ。
- 実データを含み得るNotebookをwheel、source distribution、Docker image、Cloud Run成果物へ含めない。`bin/verify_jev_shadow_notebook.py`を実行してGit追跡前に境界を確認する。
- 新規・変更する関数、テスト、fixture は英語 ASCII `snake_case`、説明は日本語の Google Style docstring と Given / When / Then に従う。無関係な一括移行はしない。

## 文書追加規則

- 現行文書は用途に応じて `docs/project/`、`docs/development/`、`docs/operations/`、`docs/features/` に置く。入口は[文書一覧](docs/README.md)とする。
- 新規設計は `docs/work/specs/YYYY-MM-DD-issue-<番号>-<topic>-design.md`、実行計画は `docs/work/plans/YYYY-MM-DD-issue-<番号>-<topic>.md` に保存する。外部スキルの既定保存先よりこの契約を優先する。
- 設計・計画は作業記録として本文を保持し、[作業記録索引](docs/work/README.md)へ状態、Issue/PRまたは実施記録の根拠、現行正本を記載する。根拠が不足する場合は作業中（確認待ち）とし、置き換え済みには後継へのリンクを付ける。

- 説明を追加する前に、対象読者と情報の正本を決める。利用者向け手順は `README.md`、作業規約は該当する `AGENTS.md`、設計・運用・検証の詳細は対応する正本へ置く。
- `README.md` や `AGENTS.md` に正本の詳細を複製せず、目的と読込条件を案内する。構造、依存、仕様、規約が変わるときは対応する正本を更新する。
- Claude Code は `CLAUDE.md` がある場所の `AGENTS.md` を自動で読まないため、root の `CLAUDE.md` と規約対象ディレクトリの `CLAUDE.md` が `@` 取込で正本を読み込む。`AGENTS.md` の追加・移動や規約対象ディレクトリの変更では、同じディレクトリの `CLAUDE.md` の取込行も更新し、`CLAUDE.md` と `.claude/rules/` へ規約本文を書かない。
- 新しい説明が既存の説明を置き換えるときは、古い説明を削除する。現行でない配置、入口、手順を現行として残さない。
- 一時的な例外は対象、所有Issue、削除条件（撤去条件）を記録し、恒久的な利用手順や規約として扱わない。

## エージェント役割分担

- Ponytailプラグインは実装判断の補助に限定し、ルート・配下の`AGENTS.md`と指定正本を優先する。コード削減を理由に安全対策・validation・error handling・必須検証を省略せず、日本語の説明規約も維持する。導入・無効化・更新は[開発手順](README.md#codexのponytail)を参照する。

- 親は要件整理・設計・計画、統合と最終検証を担当する。既存実装の探索は `explorer`、実装とTDDは `implementer`、仕様・コード品質のレビューは `reviewer` が担当する。`explorer` と `reviewer` は read-only とし、担当者は変更範囲と検証結果を共有する。
- SDD は `sdd_implementer`、`sdd_reviewer`、`sdd_final_reviewer` を使い、最終レビューを分離する。
- 解決順は `implementer`、`difficult_debugger`、`astra_escalation` とする。`astra_escalation` は read-only とし、前段で解決できなかった例外的な難問だけに使い、通常工程では使わない。モデル名、推論強度、同時実行数は設定の正本に従う。

## GitHub の規則

| 変更種別 | ブランチ名 | ラベル名 |
| --- | --- | --- |
| 機能追加 | `feature/...` | `enhancement` |
| バグ修正 | `fix/...` | `bug` |
| リファクタリング | `refactor/...` | `refactor` |
| ドキュメント | `docs/...` | `documentation` |
| テスト | `test/...` | `test` |

ラベルはリポジトリに実在するものを使う。

## コミュニケーション・出力スタイル

- PR本文・PRレビューコメント・ドキュメントの作成、更新、レビューでは、開始時に[文章と根拠の確認スキル](.agents/skills/reader-oriented-writing/SKILL.md)を必ず読み込み、保存・公開前の完成稿にも適用する。文章の整え方と論理確認の詳細は同スキルを正本とする。
- 回答・コメント・ドキュメントは日本語で書く。
- 結論または具体的な次の行動から始め、重要な情報を先に、詳細を後に置く。
- 前置きや「これから〜します」という作業予告を省く。
- 複数手順は番号付きリストにし、原則として1ステップ1アクションにする。
- 不要な専門用語・略語・内輪語・抽象語を避け、必要な用語は初出で平易に説明する。「つまり何か」が伝わる具体的な表現を使う。
- 同じ内容の言い換え、不要な背景・補足・余談を省く。箇条書きは重要なものを優先し、増やしすぎない。
- コード変更・調査・デバッグでは、必要に応じて現在地と次の作業を短く示す。例：「3/5: データ取得部分の分離が完了。次は保存部分の分離。」
- 複数ターンにまたがる作業では、前のやり取りをユーザーが覚えている前提にせず、各回答で現在地を短く再提示する。例：「3/5: API層の分離まで完了。次はService層。」
- 作業が完了した場合は、何が完了し、現在何が動く状態なのかを短く明示する。例：「完了: 認証処理をService層へ分離。既存テストはすべて成功。」
- ユーザー側の作業が残っている場合は、回答の最後に次に行う具体的な1アクションだけを示す。作業が完了している場合は無理に次の行動を作らない。
- 一度に提示する論点や候補を増やしすぎない。原則として重要度の高い5項目程度までを先に表示し、それ以上は必要になった段階で展開する。ただし網羅性が求められる成果物では省略しない。
- 問題は事象→原因→対応の順に、誇張せず事実で説明する。原因が未確定なら断定しない。
- 「詳しく説明して」「なぜ？」「仕組みを説明して」「調査して」「比較して」「レビューして」と求められたら完全性を優先し、結論→理由→詳細の順に説明する。
- 破壊的操作の安全確認、実装結果を大きく左右する曖昧な要件、詳細な調査・レビュー成果物、網羅的なテスト・変更報告では、簡潔さを機械的に適用せず必要な情報を削らない。

@RTK.md
