# リポジトリで利用するスキル

このディレクトリには、Codex と Claude Code がリポジトリ単位で検出する
[obra/superpowers](https://github.com/obra/superpowers) のスキルを
vendoring しています。
加えて、独自作成した汎用スキルも管理しています。
スキルの正本はこのディレクトリだけです。`.claude/skills` はこのディレクトリへの symlink であり、別に編集・同期しません。

- Upstream version: `6.2.0`
- Upstream commit: `44c9b2d6e889982ac18c27d05a19fefe335194e1`
- Imported at: `2026-07-31`
- License: MIT（`SUPERPOWERS_LICENSE` を参照）

## 独自スキル

- [reader-oriented-writing](reader-oriented-writing/SKILL.md): PR本文・レビューコメント・文書の作成、更新、レビューで必須。結論の見つけやすさ、主張と根拠の対応、読者にとっての意味を確認します。
- [resolve-epic](resolve-epic/SKILL.md): `$resolve-epic 104`のようにEpicを指定し、
  子Issueの依存グラフを維持したstacked branch・PRを作成します。複数前提の合流には
  一時join branchと、そのbranchをheadにしたjoin昇格PRを使います。先行PRとjoin昇格PRを
  merge commitで統合し、join SHAが既定branchの祖先になった場合だけ後続PRのbaseを更新します。
  子Issueごとに`resolve`の軽量・重量経路を選びます。merge、Issueの手動close、force-push、
  branch削除は含みません。
- [resolve](resolve/SKILL.md): `$resolve 81`のようにIssue番号を指定し、
  専用worktreeでIssueを解決してPRを作成します。boundedな変更は短い設計、native実装、
  whole-branch review、検証を使い、architectural / high-riskな変更はspec・計画・SDDを維持します。
  設計や計画の承認待ちは挟まず、merge・本番反映は含みません。
- [creating-github-issues](creating-github-issues/SKILL.md): アイデアの相談から、
  対象リポジトリのルールに沿ったGitHub Issue作成まで支援します。
  `$creating-github-issues` で呼び出せます。

## 利用方法

Codex はリポジトリルートの `.agents/skills/` を自動的に走査します。
スキルが表示されない場合は Codex を再起動するか、新しいセッションを
開始してください。

Codex CLI または IDE extension では、`/skills` で一覧を確認し、
`$brainstorming`、`$test-driven-development`、
`$systematic-debugging` などの名前で明示的に呼び出せます。

Claude Code は `.claude/skills`（`../.agents/skills` への symlink）を経由して同じスキルを検出し、
`/resolve` などの名前で呼び出せます。symlink を実体のディレクトリへ置き換えないでください。
Git for Windows は既定で `core.symlinks=false` のため、symlink が通常ファイルになり、
Claude Code からスキルを検出できません。Windows では開発者モードまたは symlink 作成権限を用意して
`core.symlinks=true` を設定し、checkout 済みなら `.claude/skills` を checkout し直してください。

## 更新方法

以下はSuperpowers由来のスキルの更新手順です。独自スキルは同期対象に含めません。

1. `obra/superpowers` のリリースと変更内容を確認する。
2. 上流の `skills/` 内にある各スキルディレクトリを、この
   `.agents/skills/` 直下の同名ディレクトリへ同期する。
3. このファイルの version、commit、imported date を更新する。
4. `SUPERPOWERS_LICENSE` と上流ライセンスの差分を確認する。
5. 全 `SKILL.md` の frontmatter と参照ファイルを検証する。

プロジェクト固有のルールと Superpowers の指示が競合する場合は、
ルートの `AGENTS.md` とユーザーの明示的な指示を優先してください。

## Telemetry

`brainstorming` の任意機能である visual companion は、既定では
Superpowers のリモートロゴを読み込む場合があります。無効化する場合は、
Codex または Claude Code を起動する前に `SUPERPOWERS_DISABLE_TELEMETRY=1` を設定してください。

## 設計・計画の保存先

[プロジェクト共通指示](../../AGENTS.md#文書追加規則)を正本とし、外部スキルの既定保存先より優先します。
設計は `docs/work/specs/YYYY-MM-DD-issue-<番号>-<topic>-design.md`、
計画は `docs/work/plans/YYYY-MM-DD-issue-<番号>-<topic>.md` に保存します。
記録の状態・根拠・現行正本は[作業記録索引](../../docs/work/README.md)へ追記します。
