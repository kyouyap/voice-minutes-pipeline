# リポジトリで利用するスキル

正本は`.agents/skills/`。Claude Codeは`.claude/skills`のsymlinkから同じファイルを読む。作業規約・役割設定・設計や計画の保存先は[プロジェクト共通指示](../../AGENTS.md)に従う。

## 管理するスキル

| スキル | 用途 |
| --- | --- |
| [reader-oriented-writing](reader-oriented-writing/SKILL.md) | PR本文・レビューコメント・文書の作成、更新、レビューで必須 |
| [creating-github-issues](creating-github-issues/SKILL.md) | 相談や整理済み要件からGitHub Issueを作成する |
| [resolve](resolve/SKILL.md) | 指定Issueを調査・実装・検証し、PRを作成する |
| [resolve-epic](resolve-epic/SKILL.md) | 正式な子Issueと依存関係を確認して、複数PRへ整理する |
| [resolve-pr-feedback](resolve-pr-feedback/SKILL.md) | PRレビューを検証し、必要な修正を反映する |
| [writing-skills](writing-skills/SKILL.md) | スキルの作成・更新・検証。取り込まれた補助資料を同ディレクトリに保持する |

各スキルは本文の適用条件と操作範囲を確認して使う。参照する設計判断は[判断索引](../../docs/project/decisions/README.md)、検査は[検証戦略](../../docs/development/testing_strategy.md)から選ぶ。

## 検出と更新

Codexは`.agents/skills/`、Claude Codeは`.claude/skills/`から検出する。利用できるスキルは実行環境の一覧で確認する。本ディレクトリはSuperpowers一式を含まず、その他のスキルは接続されたプラグインなどの提供元に従う。

スキルを更新するときは、対象のfrontmatter、本文、参照ファイルを確認し、変更した手順に応じて検証する。文書リンクは`make docs-check`の対象。上流の資料を更新するときは[ライセンス](SUPERPOWERS_LICENSE)を保持し、独自スキルへ一括上書きしない。

`.claude/skills`を実体の複製へ置き換えない。symlinkを保持できない環境では、重複編集を始める前に読込方法を確認する。
