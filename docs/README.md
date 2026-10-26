# 文書一覧

プロジェクトの変更設計は`docs/project/`の正本を参照する。以下のMinutes中心の構成は**隔離worktreeで実装・合成検証済み、稼働未切替**であり、現在稼働している構成とは区別する。

| 正本 | 参照する内容 |
| --- | --- |
| [実装規約](../src/AGENTS.md) | 合意したソース配置・責務・依存方向・状態管理と失敗処理の責任 |
| [コードアーキテクチャ](project/architecture.md) | 責務分担、再利用・カスタム調整の境界、設計判断 |
| [処理シーケンス](project/sequence.md) | 呼び出し順序、保存・再開、失敗時の処理 |
| [業務フローと完成する議事録](project/business_flow.md) | 利用者の操作、詳細記録と話者表示の要件 |

## 現在の利用と運用

- [README](../README.md): 本版の導入条件・実行の入口。
- [Minutes切替手順](operations/minutes-cutover.md): 新規導入も変更版binary・設定・モデルを準備してから起動。
- [初期設定](setup.md): 切替前の環境準備の記録。[iPhone設定](iphone.md): 入力設定。
- [運用手順](operations.md): 障害復旧・バックアップ。
- [検証記録](verification.md): 実施した検証とその範囲。

## 過去の判断と作業記録

- [作業記録索引](work/README.md): 設計・実装の状態と根拠。
- [初期設計](design.md)・[詳細記録の設計](superpowers/specs/2026-10-24-detailed-conversation-records-design.md): 切替前の方式の成立経緯。Minutes中心化の判断は`docs/project/`を優先する。
- [調査資料](research.md): 初期の技術調査。

正本の内容は作業用specへ複製せず、その作業で変更する正本を参照する。実装・運用反映を確認した際は、正本の状態表示と利用者向け手順を合わせて更新する。
