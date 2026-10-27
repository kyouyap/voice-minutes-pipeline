# 全文一括方式の本番実装計画

> **For agentic workers:** `superpowers:subagent-driven-development`を使い、実装・タスクレビュー・全体レビューを分ける。役割はプロジェクトの`sdd_implementer`・`sdd_reviewer`・`sdd_final_reviewer`に従う。

**Goal:** 承認済みの全文一括生成・名前付き話者・日本語の完成表示を、既存の録音処理とNotion公開へ接続する。

**Architecture:** Minutesの既存agent生成・Frontmatter・処理警告を拡張し、Pythonは新旧成果物の検査と表示を担当する。入力上限超過は既存の`Permanent`と`blocked`へ接続する。新しい生成サービス・キュー・配布系は追加しない。

**Tech Stack:** Rust / Cargo、Python 3.11+ / uv / Ruff / mypy / pytest、既存MarkdownIt・FakeNotion・native patch/build/install。

**Spec:** [承認済み設計](../specs/2026-10-27-issue-unassigned-whole-input-production-design.md)。2026-10-27の会話で利用者が設計と実装・テストへの着手を承認。

## 共通条件（実装・合成検証段階）

- 文字起こし256,000 bytes、Notes10,000 bytes、モデルの生返答256,000 bytes。UTF-8で数え、上限ちょうどは許可する。
- 新方式は外部生成1回。入力・Notes超過時は0回、分割や統合へ戻らず保留する。
- モデル・並列数・時間制限・Whisper・話者分離を変更しない。実録音を再処理せず、Notionや本番workerへ操作しない。
- 実会話、話者由来、認証をGit・fixture・通常ログ・stdout/stderrへ出さない。実データの確認は私有領域のみ。
- 新方式の人物一覧を、既存の確認済み`attendees`や`speaker_map`へ流し込まない。旧成果物と固定投稿manifestは保持する。
- 担当外の変更を戻さない。実装者は担当ファイルだけを編集し、commit・pushは親が統合時に行う。

## 接続する契約

- 正式テンプレートは既存の`MEETING_RECORD_V1`に加え、`MEETING_RECORD_WHOLE_NAMED_V1`を持つ。新しい識別子のある経路だけを厳密な全文一括にする。
- 新native Frontmatter: `meeting_record: {format: "whole-named-v1", speakers: [呼び名, ...]}`。人物一覧は空・重複・不正な要素を許可しない。旧ファイルは欄なしで読む。
- 新方式の非適用preview: `data.meeting_record`で同じ値を取得できる。元Markdownを変更しない。
- 上限失敗は既存の構造化警告へ`step="summarize"`と次の`reason`を渡す: `meeting_input_limit_exceeded`、`meeting_notes_limit_exceeded`、`meeting_response_limit_exceeded`。Pythonはこれらを`Permanent`へ対応付ける。
- その他の未完成・解析失敗は成功や投稿へ進めず、既存の回数制限付き再試行を維持する。任意のstderr文字列から理由を推測しない。

## レビュー重点

1. 上限失敗後に話者対応・タイトルの外部生成を続けず、同じ音声の自動再処理を繰り返さない。
2. 名前付き太字を許可する変更で、未宣言名・未知形式・無話者の本文まで許可しない。
3. 推定した名前を既存の確認済み情報に昇格させず、Notionで元IDへ戻したり再匿名化したりしない。
4. 投稿再開で同じ保存済み成果物・固定した投稿計画を再利用し、CLI再生成と重複投稿を起こさない。
5. 非適用previewで旧Frontmatterを変更せず、新しいメタデータの取得と明示的な適用を区別する。

## Task 1: Minutesの全文一括・新形式・保留理由

**Files:**
- Create: `patches/minutes/0004-whole-input-named-record.patch`。
- Modify: `patches/minutes/upstream.json`。
- Native private source: `crates/core/src/summarize.rs`、`pipeline.rs`、`markdown.rs`、`resummarize.rs`と必要なCLI JSON返却部・同ファイルの既存テスト。

**Interfaces:** 上記のFrontmatter/preview/固定警告を出力する。新識別子のない既存方式は従来通り。sourceは固定upstream+既存3patchを基準に別の私有作業先へ用意する。

- [x] 架空入力で、新識別子の256,000 bytes入力と10,000 bytes Notesが全量1回で渡り、各上限+1 byteは外部呼び出し0回になるRedを確認する。
- [x] 返答の256,000 bytesを保持し、+1 byteは切り捨てず固定理由で失敗するRedを確認する。
- [x] 必要節・終端・人物一覧・呼び名に不正がある場合に未完成とするケースを追加する。
- [x] 既存のrunner、処理警告、Markdown保存、get/previewを最小差分で接続する。上限失敗後は後続の外部話者推定とタイトル生成を止める。
- [x] 新メタデータの保存/get、preview非適用の元ファイル不変、旧ファイル読取りのGreenを確認する。
- [x] 関連Rustテストとfmtを実行し、固定元への追加patchとdigestを生成・適用確認する。
- [x] タスクレビューで重大指摘を解消する。

## Task 2: Python受入・正式プロンプト・Notion表示

**Files:**
- Modify: `src/voice_minutes/models/minutes_validation.py`、必要に応じて同責務のMarkdown検査補助。
- Modify: `src/voice_minutes/components/notion_rendering.py`、`minutes_processing.py`、`src/voice_minutes/clients/minutes.py`の必要箇所。
- Modify: `src/voice_minutes/templates/minutes/meeting-record.md`。実験テンプレートは本文の基準を維持し、新方式識別子・版情報だけ必要に応じて同期する。
- Test: `tests/voice_minutes/components/test_minutes_processing.py`、`test_minutes_rendering.py`、`tests/voice_minutes/services/test_process_flow.py`と既存fixtureの担当範囲。

**Interfaces:** Task 1の新メタデータ・固定警告を消費する。既存の`validate_minutes(value: dict[str, object]) -> None`と`render_minutes(...)`の呼出契約は維持する。

- [x] 新メタデータと架空の名前付き太字発言が受入・表示されるRedを確認する。
- [x] 未宣言名、空・重複一覧、未知形式、無話者本文を拒否するケースを追加する。
- [x] 既知の上限理由が即`blocked=1`となり、次回pollでCLI・Notionを呼ばないRedを確認する。
- [x] 実験0.2.0を正式テンプレートへ反映し、新識別子と人物一覧の契約を明記する。実名や実会話を例へ追加しない。
- [x] 完成検査で新旧を分け、名前を推定し直さずに新方式を受け付ける。固定理由を任意の例外文の解析なしで既存Permanentへ接続する。
- [x] 新方式を`決定事項`・`TODO`・`議事メモ`の順で表示し、空欄時の不在表示、担当者・期限、話者名の太字・最大3段・発言順を保つ。根拠のない目的を作らない。
- [x] 非公開の内部一覧・Transcript・coverageを出さず、旧形式と固定投稿manifestの表示は維持する。
- [x] 保存済み成果物からの再開がCLI0回・Notion同一ページとなるケースを既存FakeNotionで確認する。
- [x] 担当pytest、Ruff、mypyを実行し、タスクレビューで重大指摘を解消する。

## Task 3: 境界間の統合・正本更新・最終確認

**Files:**
- Modify: `docs/project/architecture.md`、`business_flow.md`、`sequence.md`、`decisions/README.md`、`src/AGENTS.md`の関係する正本。
- Modify: `docs/operations/minutes-cutover.md`、`minutes-preview.md`、本計画と作業記録索引。
- Test: 既存Client・processing・publishing・サービス一連処理・packaging/native buildの関連テスト。

**Interfaces:** native新形式→get JSON→保存→Python検査→Notion表示→再開を同じ契約で確認する。差分の段階で本番を切り替えない。

- [x] nativeとPythonのキー・固定理由・旧形式の判定が一致することを照合する。
- [x] 架空データで通常入口からNotion保存・読み戻しまでの合成確認を行う。上限失敗では生成後の外部呼出しと投稿がないことも確認する。
- [x] 実出力を使う必要がある確認は保存済みキャッシュから私有領域で行い、実音声再処理・試験投稿と混同しない。
- [x] 正本の古い分割生成・元ラベルのみの前提を新仕様へ更新し、導入前・導入後を区別する。
- [x] 最終コードで`make check build`を実行し、nativeの関連・回帰検査と本番featureのrelease buildを確認する。
- [x] 全体レビューを分離し、重大指摘があれば修正と対象再検証を行う。
- [x] code・検証結果・配布物・保留状態・切替差分を提示する。本番停止・設定切替・Notion書込みは、このレビュー可能な結果の確認後に扱う。

## 実行順と所有範囲

Task 1とTask 2は上記の接続契約を固定し、Rust/patch群とPython/template群の所有範囲を分けて進める。親がTask 3の統合・文書・最終検証を担当する。実装者は互いの担当ファイルを変更せず、契約の変更が必要なら親へ共有する。

## 実施記録

状態: **実装・合成検証・独立レビュー後に本番反映済み**。本番操作の承認・実施と確認範囲は[本番反映記録](../archives/2026-10-27-whole-input-cutover.md)を参照。2026-10-27、変更前の`make check`は259件成功、Ruff・mypy（src 48ファイル）・文書521リンク・workflow・shellの検査が成功した。

### Minutesの配布候補

Task 1のcommitは`aa6b7d8`・`2065c1d`。新テスト12件、関連回帰は要約142件・処理185件（既存1件ignored）・Markdown95件が成功した。fmt、固定元へのpatch実適用、同じ本番featureでのrelease build、私有導入先でのinstaller・plugin読込・非適用preview・get確認が成功した。native単体の回帰と代替CLIによる確認であり、実音声・実モデル・Notion・本番workerの確認ではない。独立レビューで未解析の一覧行が黙って落ちる問題を修正し、対象の再レビューで重大指摘は解消した。既存の`knowledge.rs`テスト警告3件は差分外として保持し、警告なしとは扱わない。

| 識別情報 | 値 |
| --- | --- |
| Minutes | `0.30.10-vmp.5b95f2d7a78e6b4d928c1827af9732d1d52bf59518d0fe0e1dad337ec307fa26` |
| binary SHA-256 | `0948201c2fa135cd0f230031b74fbe64288ba41c0904a05fb13baa4c06d528ff` |
| archive SHA-256 | `85be6da107b62e8092b0aaa1bc32d2105359ee73d733a6bec4527e818c92b59b` |
| 配布候補の場所 | 作業checkout内`.runtime/whole-input-production/minutes-macos-arm64-sherpa-shared.tar.gz`と隣接`.build.json` |

同梱3 libraryは既存の検証済みlibraryと同一hash。旧配布物・本番導入先・モデル・設定は変更していない。切替前に本表の値と最終manifestの一致を確認する。

### Pythonと接続の検証

Task 2のcommitは`2b984d9`・`de4db47`。新形式の名前・Markdown構造、3種類の上限理由による即時保留、未知失敗の回数制限付き再試行を検証した。独立レビューで、nativeの決定事項の内部チェック記号がNotionでもTODOになる問題と、期限なしTODOの表示漏れを修正した。新形式は決定事項を通常の箇条書きにし、TODOだけをチェック項目にする。期限不明は`期限: 未定`を表示する。対象の再レビューで重大指摘は解消した。

最終コードで`make check build`が成功。pytestは**291件成功（54.94秒）**、Ruff・mypy（src 48ファイル）・文書529リンク・workflow・shellの検査が成功し、wheelとsdistを作成した。新旧Pipelineの合成試験は、追記応答喪失後の再開で生成1回・同一ページ1件・原順全文・DB完了を確認する。旧固定manifestの再開はrendererを呼ばず、保存済み計画を保持する。

追加の接続確認では、本表の実Minutes binaryと正式テンプレートを使い、架空応答を返す代替CLIで`resummarize --apply`→`get --json`→Python検査→FakeNotion保存・読み戻し→同一ページへの再開を確認した。決定事項のblock型、明示期限の保持、不明期限の表示も確認した。実モデル・実Notion呼出しは0回。記録は作業checkoutの`.runtime/whole-input-production/integration-result.json`と`final-check-build.log`に保持する。

承認済みexperiment 0.2.0の文章基準・架空例は正式テンプレートと一致することを比較確認した。実験版はmarker/versionのみ変更し、本文は維持した。run-003の再生成や実音声の処理、内容・話者の精度採点は行っていない。本番を読み取りで確認した時点では9件完了・3件保留、SQLite正常、PID72780のheartbeat継続。今回の切替・保留解除・Notion操作は未実施である。


### 最終レビューと次の操作

2026-10-27、main `5fe287d`から`7d23409`までの全7commit・29ファイルを、実装担当とは別の`sdd_final_reviewer`がレビューした。**Ready to merge: Yes、Critical / Important 0件**。既存native警告とTOML書式の観測も評価し、今回の統合を妨げる新規問題は認めなかった。詳細は私有作業先の`.runtime/whole-input-production/final-review.md`に保持する。

本番checkoutとremote mainは読み取り確認時に`5fe287d`で一致し、checkoutはcleanだった。LaunchAgentとheartbeatはPID72780で一致し、導入済みMinutesは観測性版`b453e8f4...`のまま。SQLiteは9件完了・3件保留、整合性検査は正常。backup対象と復元確認用コピーのファイルサイズ見積りは計0.55 GiB、空きは3.42 GiBだった。これは実backup・復元確認の代わりではない。

本結果の提示後、利用者がmain統合・push・backup・本番切替を承認し、[本番反映記録](../archives/2026-10-27-whole-input-cutover.md)のとおり実施した。以下は切替時に維持した境界である。切替中は稼働workerが参照するcheckoutを更新せず、停止・保全後に本番のcodeとbinaryを更新する。3件の保留を維持し、既存録音・ページを再生成しない。切替後のworker起動は確認済み。実録音による新方式の生成と実Notionの完成表示は未検証である。

実装では、既存worktreeを再利用し、指定役割で順次実装・レビューした。設計の承認を実装・テストの承認として扱い、内部のタスク分割に再承認を求めなかった。いずれも本番操作の許可へ拡張していない。
