# account_meとの文書・規約比較（2026-10-27）

voice-minutes-pipelineの既存の合意と実装に合わせて、移植された規約・文書の不整合を整理した。録音処理の仕様、Pythonの処理動作、常駐worker、利用者の設定、Notionは変更対象に含めない。インストーラー・CLI・worker・旧Shortcuts生成スクリプトの文書案内5箇所（4ファイル）だけは正しい参照先へ更新した。

## 比較の基準

両リポジトリで`origin/main`をfetchし、比較開始時のローカルHEADと一致を確認した。account_meは`5b94688f60aefa0715b14cf5b8144bf27b581ac3`、voice-minutes-pipelineは`5b7ec4fb60d8650bf9b04cf9aa8af7b71b5e603d`。account_meは参照のみとした。

比較対象は両方の`AGENTS.md`、`CLAUDE.md`、`docs/README.md`、`docs/work/README.md`、開発・設計判断の文書、スキル、Makefileとworkflow。account_meの規模や家計処理を複製せず、正本の分離・必要時の読込・根拠付き状態表示・native toolによる検証を取り入れた。

## 不足・不整合と対応

| 比較で確認したこと | 整理した内容 |
| --- | --- |
| rootに家計・Jev・Langfuse/GCS・Notebook例外が残り、不存在の設計やスクリプトを参照 | 音声・会話本文・認証情報の保護と、実データ保存・送信の既存境界へ修正。家計固有の例外は除去 |
| 必読の設計判断索引・検証戦略が未作成、tests/scripts規約も未配置 | [判断索引](../../project/decisions/README.md)、[検証戦略](../../development/testing_strategy.md)、[テスト](../../../tests/AGENTS.md)・[スクリプト](../../../scripts/AGENTS.md)規約とCLAUDE取込を追加 |
| Python規約が存在しない`test/`・`bin/`・規約検査器・CI groupを前提 | `tests/`・`scripts/`と現行のpyproject設定へ修正。日本語説明や分割の規則は保持し、レビュー規則と未導入の自動検査を区別 |
| 文書一覧に切替前の状態が残り、現行手順と旧設計・引継ぎが混在 | [文書一覧](../../README.md)を用途別の入口へ整理。運用は`docs/operations/`、過去記録は`docs/work/`へ集約し、状態・後継・相対リンクを更新 |
| 文書リンク検査とCIがなく、スキルの前提・RTK hookも実体と不一致 | [Makefile](../../../Makefile)と[CI](../../../.github/workflows/checks.yml)を追加。スキルの対象名とリンクを修正し、Claude用symlinkを作成。不存在のRTK実行ファイルを指すhookは削除 |

開始時から編集済みだったPython規約は、対象を「Pythonコード」に一般化する意図を保持した。暫定とされた未導入の検査器について、現在のレビュー規則と混同しない記述へ整理した。

## 検証と境界

`make check build`をmacOS / Python 3.13.0で実行し、Ruff成功、mypy 48 source files成功、pytest 210 passed、Markdownのローカルリンク・見出し参照エラー0、actionlint・shell構文検査成功、wheelとsource distributionの作成成功を確認した。変更した2スキルの`quick_validate.py`、4組のAGENTS/CLAUDE取込、Claude用symlinkの参照先も確認した。

独立レビューで、移動18件の本文・承認履歴保持、検査失敗のMakeへの伝播、CIのactionと配布ツールの固定値を確認し、重要な不具合は検出されなかった。旧Shortcuts記録のリンクを修正した。初回認証の手順を現行の[セットアップ](../../operations/setup.md)へ整理した。追加レビューで挙がったNotion必須プロパティの案内不足と、削除した文書への実行時の案内5箇所を修正し、再レビューで両方の解消を確認した。リモートCIはpush前のため未実行で、Linux / Python 3.11の成功は今回のローカル結果から断定しない。文書リンク検査はofflineであり、外部URLの到達性は対象外。実録音、実生成、実Notion書込み、worker切替は実施していない。

account_meにある専用規約検査器、pre-commit、Terraform・Cloud Run・家計データの検証、複数CI groupは追加していない。専用規約検査器とdoctest一括実行の未導入状態は[Python共通規約](../../development/python_conventions.md)と[検証戦略](../../development/testing_strategy.md)に明記した。
