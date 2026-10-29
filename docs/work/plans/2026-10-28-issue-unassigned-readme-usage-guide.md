# READMEの使い始め方の再調整計画

**目的:** 途中参加したコラボレーターが、準備から録音・結果確認までをREADMEから順に理解できるようにする。

**設計:** [承認済みの設計](../specs/2026-10-28-issue-unassigned-readme-usage-guide-design.md)。2026-10-28の会話で利用者が承認した。

**対象:** [README](../../../README.md)、本計画、設計の状態、[作業記録索引](../README.md)。親が文書を調整し、reviewerが読み取り専用で確認する。

## 制約とレビューの観点

機能・設定・稼働環境・Notionページは変更しない。導入の詳細を複製せず、既存手順の該当節へリンクする。文章はaccount_meのreader-oriented-writingの基準とこのリポジトリの文書規約に従う。

初回導入と既存環境の更新、公式Minutesと変更版、送信許可前後の操作順、保存途中と完了、文書検査と実録音での確認を混同していないか確認する。文書変更の検証には[検証戦略](../../development/testing_strategy.md)に従いリンク検査と内容レビューを使う。

## 作業

1. [x] READMEに初回設定の5段階と各手順への直接リンクを追加する。
2. [x] 録音開始・停止からNotionでの閲覧、保存途中の表示、`status`の`done`までつなぐ。
3. [x] 送信先・既存データの保持・変更版Minutesの必須条件・実録音での未確認範囲を完成稿で照合する。
4. [x] reviewerの指摘を確認し、必要な修正を反映する。
5. [x] `make docs-check`と`git diff --check`の終了コード0を確認し、索引へ結果を記録する。

## 実施結果

2026-10-28、主チェックアウトのローカル文書へ反映した。READMEの初回設定5段階を各手順の該当節へつなぎ、Notionの保存先・保存途中の表示・`status`の`done`による結果確認をまとめた。独立したreviewerは両リポジトリのreader-oriented-writingと運用の正本を照合し、内容上の指摘はなかった。

`make docs-check`はリンク・見出し参照576件を検査し、Errors 0、終了コード0。`git diff --check`も終了コード0。これは文書の参照と説明内容の確認であり、実録音処理・認証更新・稼働サービス操作・Notion投稿は行っていない。この時点ではcommit・pushは実施していない。

2026-10-29、利用者のPR作成依頼を受け、`docs/readme-usage-guide`ブランチへcommit・pushし、main向けの[PR #15](https://github.com/kyouyap/voice-minutes-pipeline/pull/15)を作成した。作成前にも文書検査と差分検査を再実行して成功を確認した。CIの結果とmerge状態はPRを正本とする。
