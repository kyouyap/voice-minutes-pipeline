# 作業記録

現行の仕様・運用は[文書一覧](../README.md)から選ぶ。本索引は作業時点の状態と根拠を保持し、未確認の採否や実施を完了として補わない。

## 現行構成に関係する記録

| 作業 | 状態 | 根拠・現行正本 |
| --- | --- | --- |
| READMEの使い始め方の再調整 | README更新・独立レビュー・文書検査済み、PR提出済み（未merge） | 2026-10-28の会話で構成1と[設計](specs/2026-10-28-issue-unassigned-readme-usage-guide-design.md)を利用者が承認。2026-10-29の依頼で[PR #15](https://github.com/kyouyap/voice-minutes-pipeline/pull/15)を作成。[実行計画と検証結果](plans/2026-10-28-issue-unassigned-readme-usage-guide.md)。初回設定5段階から録音・完了確認までを案内し、内容レビューは指摘なし。`make docs-check`と`git diff --check`が成功。現行の入口は[README](../../README.md)、導入の詳細は[初回セットアップ](../operations/setup.md)。 |
| 日本語タイトル修正と指定議事録のキャッシュ再生成 | 本番導入・既存ページ更新・worker再開済み | 2026-10-28の利用者による完成稿承認と反映指示。[実行計画](plans/2026-10-28-issue-unassigned-japanese-title-cached-review.md)・[本番反映記録](archives/2026-10-28-japanese-title-and-approved-record-cutover.md)。指定ページの243発言と投稿記録を合わせ、現在残る全3ページの既定タイトルを解消した。全12ジョブは確認時点で11件完了・1件処理中。 |
| 全文一括方式の本番化 | main統合・push・本番反映・単一worker起動確認済み | 利用者が設計・実装を承認し、検証結果の確認後にmain統合・push・backup・本番切替を承認。[設計](specs/2026-10-27-issue-unassigned-whole-input-production-design.md)・[実行計画](plans/2026-10-27-issue-unassigned-whole-input-production.md)・[本番反映記録](archives/2026-10-27-whole-input-cutover.md)。9件完了・3件保留と既存成果物を保持。実録音による新方式の生成・実Notionの完成表示は未検証。 |
| 保存済み文字起こしからのプロンプト実験 | 実生成3回完了・run-003の文章を利用者が概ね了承（本番未反映） | 2026-10-27の本会話で利用者がキャッシュ再利用・既存生成経路・別ファイル比較を承認。[実装計画](plans/2026-10-27-issue-unassigned-cached-minutes-preview.md)は準備時の記録。[実験の正本](../operations/minutes-preview.md)と[指示文](../../src/voice_minutes/templates/minutes/meeting-record-experiment.md)を使用し、run-003は全文入力・生成1回で完了した。実Notionでの新しい最終表示は未検証。本番化は上記設計案で確認する。 |
| 常駐workerのBackground制限による話者分離の期限切れ（#13） | 本番plistのStandardを確認済み | [Issue #13](https://github.com/kyouyap/voice-minutes-pipeline/issues/13)。隔離比較で期限切れを再現し、`Standard`の一時LaunchAgentで成功を確認。[実測・変更範囲](verification.md)と[切替手順](../operations/minutes-cutover.md#設定変更と起動確認)を参照。切替時にも既存plistのStandardとbytes不変を[本番反映記録](archives/2026-10-27-whole-input-cutover.md)で確認。最終検証・レビュー・公開状態は対応PRを正本とする。 |
| 長時間音声の性能調査・工程記録 | main統合・push・本番導入とworker起動を確認済み | 2026-10-27の利用者依頼。[調査・検証結果](archives/2026-10-27-long-audio-performance.md)・[設計](specs/2026-10-27-issue-unassigned-long-audio-observability-design.md)・[計画](plans/2026-10-27-issue-unassigned-long-audio-observability.md)。同音声の隔離計測はASR31分34秒、話者分離1分50秒で終了。[本番反映記録](archives/2026-10-27-observability-cutover.md)で待機3件の保留と既存データの保持を確認。新しい工程記録の正本は[運用手順](../operations/processing-metrics.md)。 |
| テストの責務別配置と分類規約（#7） | 実装・独立レビュー済み（main統合と人間による設計・計画文書の承認は未確認） | [Issue #7](https://github.com/kyouyap/voice-minutes-pipeline/issues/7)と2026-10-27の利用者によるテスト配置追加依頼。[設計](specs/2026-10-27-issue-7-test-source-mapping-design.md)・[計画](plans/2026-10-27-issue-7-test-source-mapping.md)。現行正本は[テスト規約](../../tests/AGENTS.md)・[検証戦略](../development/testing_strategy.md)。実装は`b7ef7b7`・`329f15a`。taskレビュー2件とbranch全体レビューでCritical / Importantなし。最終検証・公開状態は対応PRを根拠とする。 |
| Minutes中心の議事録生成への移行計画 | main統合・push済み、新worker起動確認済み | 2026-10-26の会話で内容承認。[実装計画](plans/2026-10-26-issue-unassigned-minutes-centered-pipeline.md)の6タスクを2026-10-27に完了。最終4指摘を`5549d94`、SQLite復元互換性を`9b7c3a0`で修正・独立レビュー済み。mainの全210テスト成功。利用者の依頼でpush・起動し、実行先とheartbeatを確認。[検証記録](verification.md)を根拠とし、実録音の一連処理は未確認。 |
| 既存データから新方式への切替 | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の会話で、完成済みページは維持し、生成済み議事録は保存・確認を再開、未生成の録音から新方式を使う方針を利用者が確認。[切替方針の正本](../project/architecture.md#既存データからの切替)。録音日ではなく生成・公開状態で判断。初回のMinutes中心方式への移行時（2026-10-27）は[当時の記録](verification.md)のとおり既存12件のdoneを維持した。今回の全文一括方式への切替では、[反映記録](archives/2026-10-27-whole-input-cutover.md)のとおり9件完了・3件保留の全12ジョブを保持した。互換処理は旧未完了ジョブと既存backupの復旧で不要と確認するまで残す。 |
| Componentの入出力と成果物の受け渡し | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の会話で、Minutesの標準出力を基本に逐語録を加えてローカル保存し、参照先をNotion公開へ渡す方式を利用者が確認。契約の正本は[実装規約](../../src/AGENTS.md#componentの入力処理出力)。投稿再開は保存済みの同じ生成結果を使用。native get JSONのsnapshotとArtifactRefで接続。 |
| 逐語録への話者名の適用と表示 | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の会話で、話者ラベルを保持しMinutesの対応表を表示変換時に適用する方式を確認。利用者の指定により読者向けの推定注記を廃し、由来情報は内部に保持。[方式の正本](../project/architecture.md#逐語録への話者名の適用)・[表示の正本](../project/business_flow.md#話者の表示)。発言保持・整文・決定とToDoの基準は維持。表示変換を合成検証。既存Notionページは未変更。 |
| 長い録音の分割と逐語録の連結 | 旧方式の実施記録。全文一括方式へ置換・本番反映済み | 2026-10-26の会話では既存分割と逐語録の連結を採用した。2026-10-27に全文一括方式を承認し、新方式では上限超過を保留する。[現行設計の正本](../project/architecture.md#長い録音の扱い)。新方式の進捗は本表の「全文一括方式の本番化」を参照。旧方式の合成検証とworker起動確認は、新方式の本番確認を意味しない。 |
| Minutesでのまとめ・逐語録の生成と保存 | 実装・ローカル検証済み（本版worker起動確認済み） | 2026-10-26の会話で、既存生成経路の拡張、逐語録を保持する読み取り・保存、記載ルールのプロジェクト内管理を利用者が承認。[方式の正本](../project/architecture.md#まとめと逐語録の生成保存)・[出力の正本](../project/business_flow.md#逐語録の記載基準)。native get JSON/Markdownとdigest固定archiveを実装。実録音処理・精度評価は未実施。 |
| ソース構成と実装規約の整理 | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の追加の認識合わせで層別の責務・`src/voice_minutes/`の主要配置・全録音をNotion保存まで進める方針を確認。利用者の指定により[実装規約](../../src/AGENTS.md)を構成と依存の正本とした。src移行・依存AST検査・worker接続を実装。2026-10-27に主checkoutのworkerを起動済み。 |
| Minutes中心の構成への整理 | 実装・合成検証済み（本版worker起動確認済み） | 2026-10-26の会話で責務分担・処理順序・業務フロー・調整範囲を利用者が確認。継続参照する正本として[アーキテクチャ](../project/architecture.md)・[処理シーケンス](../project/sequence.md)・[業務フロー](../project/business_flow.md)に記載。コード変更・合成検証済み。worker起動を確認済み。実録音の一連処理・精度検証は未実施。 |
| 基本パイプラインへの復帰 | 実施済み（新規実録音E2Eは未実施） | 2026-10-26の会話で利用者が承認。[設計](specs/2026-10-26-issue-unassigned-basic-pipeline-rollback-design.md)・[計画](plans/2026-10-26-issue-unassigned-basic-pipeline-rollback.md)。運用の入口は[README](../../README.md)、検証結果は[検証記録](verification.md)。 |

本版の検証根拠は[2026-10-27検証記録](verification.md)、切替とrollbackの正本は[切替手順](../operations/minutes-cutover.md)。独立レビュー後にmainへ統合し、利用者の依頼でpush・新worker起動を実施した。実行先とheartbeatを確認済み。実録音・実生成・実Notion書込みは未確認である。

Issueを作成せずに進めたMinutes移行以前の記録は、ファイル名で`issue-unassigned`と表記する。

## 置き換え済みの設計・計画

| 作業記録 | 状態と後継 |
| --- | --- |
| [初期設計](specs/2026-10-23-issue-unassigned-initial-pipeline-design.md) | 初期の独自生成方式は[Minutes中心の構成](../project/architecture.md)へ置き換え済み |
| [詳細記録設計](specs/2026-10-24-issue-unassigned-detailed-conversation-records-design.md)・[出力例](specs/2026-10-24-issue-unassigned-detailed-conversation-records-output-examples.md)・[実装計画](plans/2026-10-24-issue-unassigned-detailed-conversation-records.md) | 生成方式・話者ルールは[現行正本](../project/architecture.md)へ置き換え済み。旧成果物の読取り・公開再開は互換処理として保持 |
| [話者・用語の確認設計](specs/2026-10-24-issue-unassigned-speakers-vocabulary-feedback-design.md) | 確認・訂正・学習機能は[復帰設計](specs/2026-10-26-issue-unassigned-basic-pipeline-rollback-design.md)により廃止 |
| [人物記憶設計](specs/2026-10-25-issue-unassigned-minutes-person-memory-redesign.md)・[計画](plans/2026-10-25-issue-unassigned-minutes-person-memory.md) | 同上。独自人物記憶は現行の必須範囲に含めない |
| [Minutes確認設計](specs/2026-10-26-issue-unassigned-minutes-native-review-design.md)・[iPhone確認設計](specs/2026-10-26-issue-unassigned-iphone-review-workflow-design.md)・[まとめて反映設計](specs/2026-10-26-issue-unassigned-batched-review-design.md)・[計画](plans/2026-10-26-issue-unassigned-iphone-batched-review.md) | 同上。旧画面や案を現行機能として案内しない |

## 調査・導入・検証の履歴

| 記録 | 対象・現行の参照先 |
| --- | --- |
| [検証記録](verification.md) | 実装、合成検証、常駐起動、実録音の確認範囲を時点ごとに保持 |
| [初期導入](archives/2026-10-23-initial-setup.md) | 旧方式の初回準備。現行導入は[初回セットアップ](../operations/setup.md) |
| [技術調査](archives/2026-10-23-technology-research.md)・[録音方式調査](archives/2026-10-24-recording-ux-research.md) | 調査当時の候補と根拠。現行判断は[アーキテクチャ](../project/architecture.md) |
| [iPhone旧手順](archives/2026-10-24-iphone-shortcuts.md) | Shortcutsの試験履歴。現行入力は[JPR](../operations/iphone.md) |
| [作業引継ぎ](archives/2026-10-24-handoff.md) | 2026-10-24までの状態。以後の確認は上記検証記録を優先 |
| [account_meとの文書・規約比較](archives/2026-10-27-documentation-audit.md) | 整理・ローカル検証・独立レビュー済み。リモートCIは未実行。比較根拠と検証範囲を保持。現行の入口は[文書一覧](../README.md)、検査は[検証戦略](../development/testing_strategy.md) |
