# 成果物横断の検証戦略

変更した成果物を、その形式に合う検査手段で確認する。Pythonの振る舞いはpytest、Markdownのリンクはlychee、GitHub Actionsの構文はactionlintを使う。検査成功は対象範囲の根拠とし、実録音・外部サービス・稼働workerの成功まで示すものとは扱わない。

依存とPython検査設定の正本は [pyproject.toml](../../pyproject.toml) と [uv.lock](../../uv.lock)。命名・docstring・型の適用方針は [Python共通規約](python_conventions.md)、テストの安全条件は [tests/AGENTS.md](../../tests/AGENTS.md)、スクリプトの変更時は [scripts/AGENTS.md](../../scripts/AGENTS.md) を読む。

## 変更対象と実行する検査

| 変更対象 | 検査 | 確認すること |
| --- | --- | --- |
| Python（`src/`、`scripts/`、`tests/`） | `make lint`、`make typecheck`、`make test` | Ruffの静的検査、mypy設定範囲の型、既存テストの回帰 |
| ソースの配置・依存方向 | 上記に加えて `make architecture` | 層間依存、ServiceのI/O境界、別工程のComponentへの依存 |
| package設定・同梱ファイル | `make build` と関連pytest | wheel・source distributionの作成と必要ファイルの同梱 |
| Markdown・文書の移動 | `make docs-check` と文章レビュー | ローカルリンク・見出し参照、正本との整合、説明の根拠 |
| GitHub Actions | `make workflow-check` | workflow構文と式。実行成否はCIの結果で別途確認 |
| shell・plist・Shortcuts等 | 形式に合う構文検査と関連pytest | 生成形式と安全条件。実機で必要な確認は別途行う |

Pythonを変更した場合は、対象を絞ったpytestに加え、上表のRuff・mypy・全体pytestを実行する。文書だけの変更で、同じ文言があることだけを確かめるpytestは追加しない。配置の検査は [tests/test_architecture.py](../../tests/test_architecture.py) を使用する。

## ローカルとCIの入口

開発用依存は `uv sync --locked` で導入する。lycheeとactionlintはPython依存に含まれないため、ローカルでは別途用意する。実行定義は [Makefile](../../Makefile)、CIの定義は [checks.yml](../../.github/workflows/checks.yml) を参照する。

| Make target | 実行内容 |
| --- | --- |
| `make check` | `lint`、`typecheck`、`test`、`docs-check`、`workflow-check`、`shell-check` |
| `make lint` | `uv run --locked ruff check src scripts tests` |
| `make typecheck` | `uv run --locked mypy` |
| `make test` | `uv run --locked python -m pytest tests` |
| `make architecture` | `uv run --locked python -m pytest tests/test_architecture.py` |
| `make build` | `uv build` |
| `make docs-check` | Git追跡対象と未追跡（ignore対象外）の全Markdownへ `lychee --offline --include-fragments --no-progress` |
| `make workflow-check` | `actionlint` |
| `make shell-check` | `bash -n scripts/vmp`（構文検査） |

mypyへ追加の対象パスを渡さず、`files = ["src"]`、`strict = true` を適用する。`tests/`と`scripts/`の型は現在のmypy検査対象外であり、Ruffとpytestだけで型検査まで完了したとは報告しない。

文書の追加・移動直後も、存在するファイルを検査対象とする。ignore対象の一時ファイルなどを確認する場合はlycheeへ明示して同じオプションで検査する。外部URLの到達性はoffline検査の対象外。説明の意味・日本語docstring・Given / When / Then・分割判断はレビューで確認する。規約専用の自動検査器やdoctest一括実行は未導入である。

## Python対応範囲の検証

対応下限はPython 3.11。CIはUbuntu上のPython 3.11の単一jobで `make check` と `make build` を実行する。これはLinuxで実行できるテストとpackage作成の確認であり、macOS専用の挙動は別に確認する。

[tests/test_macos.py](../../tests/test_macos.py) はDarwin以外でskipし、Darwinでは子プロセスから実際のカーネルI/O policy APIを呼ぶ。ユーザーのiCloudデータをダウンロードするテストではない。LinuxでのskipをmacOSの動作確認として数えず、macOSでのテスト結果は実行環境とともに記録する。

## 外部操作と実機確認の境界

通常のテストは架空データ、一時ディレクトリ、FakeNotionや代替CLIを使い、Notion・Codex・Minutesの実サービスを呼ばない。失敗・再開・成否不明の照合は代替応答で確認する。実際のAPIやCLIを使った検証が必要な場合は、通常テストと分けて対象・保存先・副作用を明示する。

インストーラー、worker起動、モデル取得、Notion投稿、実録音の生成を検査のつもりで実行しない。稼働環境の変更は [運用手順](../operations/README.md)、Minutes切替は [切替手順](../operations/minutes-cutover.md) に従う。合成検証・worker起動・実録音の一連処理は別の結果として [検証記録](../work/verification.md) に記録する。認識・話者推定の精度評価は、保存・再開・表示形式の検証とは区別する。

検証結果には実行したコマンド、対象、成功・失敗・skip、未確認範囲を残す。ツール未導入や実行環境の制約で検査できない場合は、その状態を成功に含めない。
