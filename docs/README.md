# 文書一覧

利用・導入は[README](../README.md)、変更作業は[共通指示](../AGENTS.md)から入る。現行の仕様・手順と、過去の判断・検証記録を用途で分ける。稼働反映の確認範囲は[検証記録](work/verification.md)を参照する。

## 仕様と設計判断

| 正本 | 読むとき |
| --- | --- |
| [業務フロー](project/business_flow.md) | 利用者の操作、議事録に残す内容、話者表示を変更する |
| [アーキテクチャ](project/architecture.md) | システムの責務、Minutesとの境界、保存・切替方針を確認する |
| [処理シーケンス](project/sequence.md) | 呼出順序、保存・再開、失敗時の動作を確認する |
| [設計判断の索引](project/decisions/README.md) | 採用理由、過去の案との違い、判断を変える手順を確認する |
| [実装規約](../src/AGENTS.md) | ソース配置、責務、依存方向を変更する |

## 開発と検証

| 正本 | 読むとき |
| --- | --- |
| [Python共通規約](development/python_conventions.md) | Pythonの命名、公開契約、型、説明を作成・レビューする |
| [検証戦略](development/testing_strategy.md) | 変更に対応する検査と、ローカル・CI・実機確認の範囲を選ぶ |
| [テスト規約](../tests/AGENTS.md) | テスト・fixtureを追加・変更する |
| [スクリプト規約](../scripts/AGENTS.md) | 導入・ビルド・評価などの補助処理を変更する |
| [コマンド出力の圧縮](development/rtk.md) | RTKのリポジトリ側の導入範囲を確認する |

## 利用と運用

- [初回セットアップ](operations/setup.md): 環境準備、認証、送信許可、JPR入力と起動。
- [Minutes導入・切替](operations/minutes-cutover.md): 本版のbinary、モデル、認証、設定の準備とrollback。
- [iPhone設定](operations/iphone.md): 現行のJust Press Record入力。
- [運用手順](operations/README.md): 状態確認、復旧、認証更新、バックアップ。
- [工程時間と話者分離の状態](operations/processing-metrics.md): 新規工程ログ、RTF、SQLiteの状態との違い。
- [保存済み文字起こしでプロンプト実験](operations/minutes-preview.md): 音声処理とNotion書込みを伴わない、既存Minutesの再生成preview。

## 作業記録

[作業記録索引](work/README.md)に設計・計画・調査・検証の状態、根拠、現行正本をまとめる。`work/`の過去の手順を現行手順として実行しない。文書の役割・配置・更新規則は[共通指示](../AGENTS.md#文書追加規則)を正本とする。
