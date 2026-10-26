# Claude Code での読替

`AGENTS.md` 群は Codex と共通の正本です。Claude Code では次の案内だけを読み替えます。規約を追加・変更するときは `AGENTS.md` と各正本を編集し、このファイルや `CLAUDE.md` へ規約本文を複製しません。

- `.claude/skills` は `.agents/skills` への symlink であり、`.claude/skills/<名前>/SKILL.md` と `.agents/skills/<名前>/SKILL.md` は同じファイルです。Skill ツールで `<名前>` を呼び出します。スキルの編集は `.agents/skills/` で行います。
- `explorer`・`implementer`・`reviewer` などの役割名は `.codex/agents/` の Codex 定義です。Claude Code では同じ責務のサブエージェントで代替し、read-only の役割には編集させません。
- Ponytail プラグイン、`RTK.md` の `rtk proxy`、`.codex/` の設定は Codex 専用であり、Claude Code では適用しません。
