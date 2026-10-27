# 全文一括方式の本番実装計画

> **For agentic workers:** `superpowers:subagent-driven-development`を使い、実装・タスクレビュー・全体レビューを分ける。役割はプロジェクトの`sdd_implementer`・`sdd_reviewer`・`sdd_final_reviewer`に従う。

**Goal:** 承認済みの全文一括生成・名前付き話者・日本語の完成表示を、既存の録音処理とNotion公開へ接続する。

**Architecture:** Minutesの既存agent生成・Frontmatter・処理警告を拡張し、Pythonは新旧成果物の検査と表示を担当する。入力上限超過は既存の`Permanent`と`blocked`へ接続する。新しい生成サービス・キュー・配布系は追加しない。

**Tech Stack:** Rust / Cargo、Python 3.11+ / uv / Ruff / mypy / pytest、既存MarkdownIt・FakeNotion・native patch/build/install。

**Spec:** [承認済み設計](../specs/2026-10-27-issue-unassigned-whole-input-production-design.md)。2026-10-27の会話で利用者が設計と実装・テストへの着手を承認。

## 共通条件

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

- [ ] 架空入力で、新識別子の256,000 bytes入力と10,000 bytes Notesが全量1回で渡り、各上限+1 byteは外部呼び出し0回になるRedを確認する。
- [ ] 返答の256,000 bytesを保持し、+1 byteは切り捨てず固定理由で失敗するRedを確認する。
- [ ] 必要節・終端・人物一覧・呼び名に不正がある場合に未完成とするケースを追加する。
- [ ] 既存のrunner、処理警告、Markdown保存、get/previewを最小差分で接続する。上限失敗後は後続の外部話者推定とタイトル生成を止める。
- [ ] 新メタデータの保存/get、preview非適用の元ファイル不変、旧ファイル読取りのGreenを確認する。
- [ ] 関連Rustテストとfmtを実行し、固定元への追加patchとdigestを生成・適用確認する。
- [ ] タスクレビューで重大指摘を解消する。

## Task 2: Python受入・正式プロンプト・Notion表示

**Files:**
- Modify: `src/voice_minutes/models/minutes_validation.py`、必要に応じて同責務のMarkdown検査補助。
- Modify: `src/voice_minutes/components/notion_rendering.py`、`minutes_processing.py`、`src/voice_minutes/clients/minutes.py`の必要箇所。
- Modify: `src/voice_minutes/templates/minutes/meeting-record.md`。
- Test: `tests/voice_minutes/components/test_minutes_processing.py`、`test_minutes_rendering.py`、`tests/voice_minutes/services/test_process_flow.py`と既存fixtureの担当範囲。

**Interfaces:** Task 1の新メタデータ・固定警告を消費する。既存の`validate_minutes(value: dict[str, object]) -> None`と`render_minutes(...)`の呼出契約は維持する。

- [ ] 新メタデータと架空の名前付き太字発言が受入・表示されるRedを確認する。
- [ ] 未宣言名、空・重複一覧、未知形式、無話者本文を拒否するケースを追加する。
- [ ] 既知の上限理由が即`blocked=1`となり、次回pollでCLI・Notionを呼ばないRedを確認する。
- [ ] 実験0.2.0を正式テンプレートへ反映し、新識別子と人物一覧の契約を明記する。実名や実会話を例へ追加しない。
- [ ] 完成検査で新旧を分け、名前を推定し直さずに新方式を受け付ける。固定理由を任意の例外文の解析なしで既存Permanentへ接続する。
- [ ] 新方式を`決定事項`・`TODO`・`議事メモ`の順で表示し、空欄時の不在表示、担当者・期限、話者名の太字・最大3段・発言順を保つ。根拠のない目的を作らない。
- [ ] 非公開の内部一覧・Transcript・coverageを出さず、旧形式と固定投稿manifestの表示は維持する。
- [ ] 保存済み成果物からの再開がCLI0回・Notion同一ページとなるケースを既存FakeNotionで確認する。
- [ ] 担当pytest、Ruff、mypyを実行し、タスクレビューで重大指摘を解消する。

## Task 3: 境界間の統合・正本更新・最終確認

**Files:**
- Modify: `docs/project/architecture.md`、`business_flow.md`、`sequence.md`、`decisions/README.md`、`src/AGENTS.md`の関係する正本。
- Modify: `docs/operations/minutes-cutover.md`、`minutes-preview.md`、本計画と作業記録索引。
- Test: 既存Client・processing・publishing・サービス一連処理・packaging/native buildの関連テスト。

**Interfaces:** native新形式→get JSON→保存→Python検査→Notion表示→再開を同じ契約で確認する。差分の段階で本番を切り替えない。

- [ ] nativeとPythonのキー・固定理由・旧形式の判定が一致することを照合する。
- [ ] 架空データで通常入口からNotion保存・読み戻しまでの合成確認を行う。上限失敗では生成後の外部呼出しと投稿がないことも確認する。
- [ ] 実出力を使う必要がある確認は保存済みキャッシュから私有領域で行い、実音声再処理・試験投稿と混同しない。
- [ ] 正本の古い分割生成・元ラベルのみの前提を新仕様へ更新し、導入前・導入後を区別する。
- [ ] 最終コードで`make check build`を実行し、nativeの関連・回帰検査と本番featureのrelease buildを確認する。
- [ ] 全体レビューを分離し、重大指摘があれば修正と対象再検証を行う。
- [ ] code・検証結果・配布物・保留状態・切替差分を提示する。本番停止・設定切替・Notion書込みは、このレビュー可能な結果の確認後に扱う。

## 実行順と所有範囲

Task 1とTask 2は上記の接続契約を固定し、Rust/patch群とPython/template群の所有範囲を分けて進める。親がTask 3の統合・文書・最終検証を担当する。実装者は互いの担当ファイルを変更せず、契約の変更が必要なら親へ共有する。
