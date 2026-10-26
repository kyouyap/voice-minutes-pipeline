# CodexでRTKを利用する


## 対応版とインストール

project hookには、未リリースだが検証済みの固定commitを使います。正式リリースv0.49.0の`rtk init --codex`は`.codex/hooks.json`を生成しないため、この要件を満たしません。

```bash
rustup toolchain install stable
cargo +stable install --git https://github.com/rtk-ai/rtk \
  --rev b748a5f75563f410103551689097650be7210d99 --locked rtk
rtk --version
rtk gain
```

## Project hookを有効にする

初回はリポジトリrootで`rtk init --codex`を実行して`RTK.md`と`AGENTS.md`の参照を生成します。その後、Git管理する`.codex/hooks.json`を本リポジトリの`bin/rtk_codex_hook.py`へ戻します。このwrapperは`git rev-parse --show-toplevel`で得たrootから起動します。

wrapperは、通常の読取り形だけを`rtk hook codex`へ委譲します。`git status`は無指定・`--short`・`--branch`、`git diff`は無指定、表示option、revision、相対path、`rg`は通常のpattern/pathと表示・match optionです。`grep`は自動rewrite対象外です。wrapperはRTKへ渡すpayloadのcommandだけを正規化し、`git diff`には`--no-ext-diff --no-textconv`、`rg`には`--no-config`を追加します。`default`、`acceptEdits`、`bypassPermissions`、`dontAsk`、`plan`のpermission modeは同じ安全grammarで扱います。`~`とglob、未知flag、危険flag、flagの値、環境変数prefix、compound、redirect、substitution、heredoc、`RTK_DISABLED`付き、不正・未知のhook入力、RTK不在・失敗はstdoutを返さず、元commandをCodexに残します。Codexを再起動し、表示されたwrapper commandを確認してtrustします。

```bash
python -m json.tool .codex/hooks.json >/dev/null
rtk init --show --codex
```

`rtk init --codex`を再実行すると、upstreamが直接の広い`rtk hook codex` entryを再生成し得ます。生成物を更新した後は、必ず`.codex/hooks.json`をwrapper commandへ戻し、対象pytestとJSON parserで検証してください。

## 通常利用と安全境界

上の通常形だけが透過的に`rtk <command>`へrewriteされます。例えば`git diff --output=...`、`git diff --ext-diff`、`git diff --no-index`、`rg --pre`、`rg --type-add`は対象外です。pytest、`python -m pytest`、`python3 -m pytest`、`uv run pytest`は、test/conftest/pluginが任意の副作用を持ち得るため自動rewriteしません。明示的な`rtk pytest ...`はwrapper対象外のopt-inであり、安全性を保証しません。`git push`を含む変更系commandもwrapperが必ず元commandのまま残します。`RTK_DISABLED=1`は安全性の前提ではなく、一時無効化の明示手段です。実データやsecretを測定に使わず、RTK historyのためだけにsandbox writable rootを広げません。

出力が空、終了コードと矛盾、または読めない場合だけ、元commandを`rtk proxy <command>`で再取得します。時点測定は[RTK CLI出力削減の測定](../benchmarks/rtk-cli-output.md)を参照してください。

## 一時無効化とアンインストール

一回だけ無効化するには`RTK_DISABLED=1 <command>`を使います。

アンインストールでは、まず`rtk init --codex --uninstall`でRTK所有の`RTK.md`と`AGENTS.md`参照を除去します。custom wrapper entryはupstream所有物ではないため、次に`.codex/hooks.json`から`python3 "$(git rev-parse --show-toplevel)/bin/rtk_codex_hook.py"`のBash `PreToolUse` entryを除去します。他のhookがなければ`.codex/hooks.json`も削除します。既存の`.codex/config.toml`と`.codex/agents/*.toml`は変更しません。

## 更新

正式リリースへ移る前に、生成物、wrapper allowlist、hook protocol、安全性、benchmarkを再確認します。`latest`や未固定の`develop`へ自動追従しません。
