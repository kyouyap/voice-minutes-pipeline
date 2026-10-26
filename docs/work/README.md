# 作業記録

| 作業 | 状態 | 根拠・現行正本 |
| --- | --- | --- |
| Minutes中心の議事録生成への移行計画 | main統合・push済み、新worker起動確認済み | 2026-10-26の会話で内容承認。[実装計画](plans/2026-10-26-issue-unassigned-minutes-centered-pipeline.md)の6タスクを2026-10-27に完了。最終4指摘を`5549d94`、SQLite復元互換性を`9b7c3a0`で修正・独立レビュー済み。mainの全210テスト成功。利用者の依頼でpush・起動し、実行先とheartbeatを確認。[検証記録](../verification.md)を根拠とし、実録音の一連処理は未確認。 |
| 既存データから新方式への切替 | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の会話で、完成済みページは維持し、生成済み議事録は保存・確認を再開、未生成の録音から新方式を使う方針を利用者が確認。[切替方針の正本](../project/architecture.md#既存データからの切替)。録音日ではなく生成・公開状態で判断。2026-10-27にworkerを切り替え、既存12件のdoneを維持。互換処理は旧未完了ジョブと既存backupの復旧で不要と確認するまで残す。 |
| Componentの入出力と成果物の受け渡し | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の会話で、Minutesの標準出力を基本に逐語録を加えてローカル保存し、参照先をNotion公開へ渡す方式を利用者が確認。契約の正本は[実装規約](../../src/AGENTS.md#componentの入力処理出力)。投稿再開は保存済みの同じ生成結果を使用。native get JSONのsnapshotとArtifactRefで接続。 |
| 逐語録への話者名の適用と表示 | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の会話で、話者ラベルを保持しMinutesの対応表を表示変換時に適用する方式を確認。利用者の指定により読者向けの推定注記を廃し、由来情報は内部に保持。[方式の正本](../project/architecture.md#逐語録への話者名の適用)・[表示の正本](../project/business_flow.md#話者の表示)。発言保持・整文・決定とToDoの基準は維持。表示変換を合成検証。既存Notionページは未変更。 |
| 長い録音の分割と逐語録の連結 | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の会話で最長約2時間を想定し、既存分割を利用、逐語録は再要約せず連結、境界の応答の字下げは補正しない方針を確認。[方式の正本](../project/architecture.md#長い録音の分割と連結)。複雑化する場合は再検討。上限とnative再試行契約は正本に記載。2時間の実録音・精度評価は未実施。 |
| Minutesでのまとめ・逐語録の生成と保存 | 実装・ローカル検証済み（本版worker起動確認済み） | 2026-10-26の会話で、既存生成経路の拡張、逐語録を保持する読み取り・保存、記載ルールのプロジェクト内管理を利用者が承認。[方式の正本](../project/architecture.md#まとめと逐語録の生成保存)・[出力の正本](../project/business_flow.md#逐語録の記載基準)。native get JSON/Markdownとdigest固定archiveを実装。実録音処理・精度評価は未実施。 |
| ソース構成と実装規約の整理 | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の追加の認識合わせで層別の責務・`src/voice_minutes/`の主要配置・全録音をNotion保存まで進める方針を確認。利用者の指定により[実装規約](../../src/AGENTS.md)を構成と依存の正本とした。src移行・依存AST検査・worker接続を実装。2026-10-27に主checkoutのworkerを起動済み。 |
| Minutes中心の構成への整理 | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の会話で責務分担・処理順序・業務フロー・調整範囲を利用者が確認。継続参照する正本として[アーキテクチャ](../project/architecture.md)・[処理シーケンス](../project/sequence.md)・[業務フロー](../project/business_flow.md)に記載。コード変更・合成検証済み。worker起動を確認済み。実録音の一連処理・精度検証は未実施。 |
| 基本パイプラインへの復帰 | 実施済み（新規実録音E2Eは未実施） | 2026-10-26の会話で利用者が承認。[設計](specs/2026-10-26-issue-unassigned-basic-pipeline-rollback-design.md)・[計画](plans/2026-10-26-issue-unassigned-basic-pipeline-rollback.md)。運用の入口は[README](../../README.md)、検証結果は[検証記録](../verification.md)。 |

本版の検証根拠は[2026-10-27検証記録](../verification.md)、切替とrollbackの正本は[切替手順](../operations/minutes-cutover.md)。独立レビュー後にmainへ統合し、利用者の依頼でpush・新worker起動を実施した。実行先とheartbeatを確認済み。実録音・実生成・実Notion書込みは未確認である。

Issueは未作成のため、今回のファイル名では`issue-unassigned`と表記する。
