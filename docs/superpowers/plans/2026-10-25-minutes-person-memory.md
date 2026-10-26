# Minutes人物記憶・用語補正 Implementation Plan

> **状態: 廃止（2026-10-26）**。利用者の承認により、確認・訂正・学習・訂正後の再生成を運用から外します。本書は過去の設計記録です。現行の戻し先は[基本パイプラインへの復帰](../../work/specs/2026-10-26-issue-unassigned-basic-pipeline-rollback-design.md)を参照してください。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 一度確認した人物と用語を次の録音で再利用し、Notionの横断確認待ちへの回答が同じ議事録ページの訂正までつながる状態を作る。

**Architecture:** 既存PythonワーカーとWhisperの経路を保ち、Minutesコアを呼ぶ小さなRust連携で話者区間・声の品質判定・保存・照合を得る。人物・用語・確認・更新ジョブは既存SQLite、声サンプルはMinutes APIが管理する専用DBに保持する。Notionは読み取り用の人物・用語ページと、回答する確認待ち一覧を提供する。

**Tech Stack:** Python >=3.11、既存のunittest/jsonschema/SQLite、Rust/Cargo、Minutes v0.30.10のコア、既存Minutes CLI/ffmpeg、Notion API `2026-03-11`、既存のChatGPT認証Codex整理経路。

**Spec:** `docs/superpowers/specs/2026-10-25-minutes-person-memory-redesign.md`（2026-10-25設計承認済み）

## Global Constraints

- 「人が振り返る本文へ、内部ID・音響ラベル・機械的な時刻や根拠番号を並べない。」
- 「Notionの『確認待ち』を会話横断の一覧にまとめるB案を採用する。」
- 「専用の製品Web画面や音声プレーヤーを初期版に新設しない。」
- 通常の名前・用語訂正でWhisperを再実行しない。原音・元ASR・原文IDと文字範囲を保持する。
- 確認行の代表発言だけを人が確認した範囲とし、他の発言や他録音へ人による確認状態を複製しない。
- AIの推測を確認済み属性・声見本へ昇格させない。人物の所属等には根拠と時点を持たせる。
- 通常とlocal-onlyの人物・声・用語・索引を分け、後者は外部AI・Notionへ出さない。
- 過去の広い更新は明示対象だけ。完了ジョブとNotion URLを保ち、訂正ジョブを別に持つ。
- 既存サービスの登録、Whisper large-v3、元の議事録は、導入検証前に切り替えない。
- Minutes依存はcommit `8f4aa2fbeea7e7563341c334949d016053403d33`（v0.30.10のpeeled commit）へ固定する。Rust依存は `default-features=false, features=["diarize"]`。Whisperを連携バイナリへ二重に組み込まない。
- 追加の有料APIを契約しない。声の再識別を初期版から外して完了扱いにしない。

## Review Focus

1. 長いASR区間が複数人・重なり・30分境界をまたぐ場合、最初の話者へ全体を帰属させない（Task 3）。
2. 質問を作った後に解析版や適用条件が変わった場合、古いチェックを別の発言へ適用しない（Tasks 2, 6）。
3. Notionの応答断と処理再起動、同時の人の編集でも、二重作成や手入力消去をしない（Task 7）。
4. local-onlyの意思が解析・AI整理・発行の途中で到着しても、人物情報や候補を通常領域へ持ち出さない（Tasks 2, 5, 8）。
5. 誤った声見本・辞書規則を取り消すと、依存した自動判定は再評価し、人が確認した対応は残す（Tasks 1, 2, 4, 8）。

## Files and Responsibilities

| ファイル | 責任 |
| --- | --- |
| `native/minutes-bridge/{Cargo.toml,Cargo.lock,src/main.rs,src/protocol.rs,src/analysis.rs,src/voices.rs}` | 固定Minutesコアの呼び出しとJSON契約。通常／localの声DBを明示パスで管理 |
| `scripts/build_minutes_bridge.py` | 分離したビルド・ツールチェーン確認・固定リビジョンと実行ファイルの記録 |
| `voice_minutes/memory_types.py` / `memory_store.py` | スコープ、原文・解析・質問・回答・人物・用語・更新依頼の型と永続化 |
| `voice_minutes/speakers.py` | 音声区間と原文の対応、人物候補、確認の必要性、プロフィールの候補抽出 |
| `voice_minutes/vocabulary.py` | 文脈付き用語規則、対象原文の検索、補正と取り消し |
| `voice_minutes/memory_worker.py` | 音声後の記憶処理、回答の適用、声採用のoutbox、訂正ジョブの実行 |
| `voice_minutes/notion_memory.py` | 確認待ち・人物・用語のNotionスキーマ、受信・投影・再照合 |
| `voice_minutes/revisions.py` | 同じNotionページの版更新、旧版と手入力の保持、途中再開 |
| `voice_minutes/{pipeline.py,integrations.py,records.py,prompts.py,rendering.py,cli.py}` | 既存の呼び出し口と生成・発行へ小さく接続する |
| `scripts/evaluate_memory.py` / `docs/verification.md` / `docs/operations.md` | 実音声の評価、導入・停止・復旧手順。個人データはGitへ入れない |

## Shared Contracts

`memory_types.py` に以下を定義し、後のTaskは同じ型名を使う。

- `Scope = Literal["normal", "local"]`。各Storeは構築時にscopeを必須とし、全検索をその範囲へ限定する。
- `SourceRef(recording_id: str, asr_hash: str, source_ids: tuple[str, ...])`。source_idsは既存の不変原文単位。
- `AnalysisRef(recording_id: str, analysis_hash: str, model_id: str, relative_path: str)`。
- `AudioEvidence(analysis: AnalysisRef, track_id: str, spans: tuple[tuple[float,float], ...])`。
- `SpeakerDecision(source_id: str, person_id: str|None, display_name: str, state: Literal["confirmed","matched","candidate","unresolved"], evidence_refs: tuple[str,...])`。
- `TextCorrection(source_id: str, start: int, end: int, before: str, after: str, rule_id: str)`。範囲は元ASRに対する文字位置。
- `Enrichment(source_hash: str, speakers: tuple[SpeakerDecision,...], corrections: tuple[TextCorrection,...], knowledge_refs: tuple[str,...])`。音声特徴ベクトルを含めない。
- `FeedbackSnapshot(question_id: str, question_version: str, answer: str, target: Literal["current_future","current","matching_past"], apply: bool)`。質問に含む原文・解析・条件は保存済みの固定版へ結合する。
- `RevisionRequest(recording_id: str, revision_id: str, reason: str, from_stage: Literal["display","attribution","correction","diarization","asr"], dependency_refs: tuple[str,...])`。
- `VoicePolicy(threshold: float, min_margin: float, version: str)`。試験値を本番の較正結果と混同しない。本番値と採用理由はTask 8の評価記録へ保存する。

既存の `State.db` の同一トランザクションで回答・知識更新・outboxを保存する。voice DBへの書き込みとNotion発行は再開可能なoutboxの仕事とし、SQLiteをまたぐ原子性を仮定しない。

---

### Task 1: Minutesコア連携をローカルで通す

**Files:** Create `native/minutes-bridge/`、`scripts/build_minutes_bridge.py`、`voice_minutes/memory_types.py`、`voice_minutes/minutes_bridge.py`、`tests/test_minutes_bridge.py`; Modify `.gitignore`、`scripts/install.py`。

**Interfaces:** `MinutesBridge(cfg).analyze(audio: Path, *, recording_id: str, scope: Scope) -> AnalysisRef`; `enroll(person_id: str, name: str, source: SourceRef, evidence: AudioEvidence, *, feedback_id: str, scope: Scope) -> dict`; `matches(analysis: AnalysisRef, *, policy: VoicePolicy, scope: Scope) -> list[dict]`; `revoke(sample_id: str, *, scope: Scope) -> dict`。

- [ ] **Step 1: Add meaningful failing tests.** `test_rejects_changed_audio_hash_and_outside_root` は出力・DB変更なし、`test_wrong_model_cannot_match` は accepted=false、`test_enroll_retry_reuses_sample` は同じfeedback_idを再送してサンプルが一つ、`test_revoke_removes_sample_from_active_profile` は再照合から除外することをassertする。Rust単体試験では合成ベクトルと一時DBを使い、実音声の本人識別を証明した扱いにしない。
- [ ] **Step 2: Verify failure.** `uv run --locked python -m unittest discover -s tests -p test_minutes_bridge.py -v` と `cargo test --manifest-path native/minutes-bridge/Cargo.toml`。未実装APIによるFAILを確認する。
- [ ] **Step 3: Implement the bridge contract.** 1リクエスト＝1プロセスのstdin JSON、stdout JSONを定義し、ASRは呼ばない。Minutesの `diarize` / `embed_solo_clip` / `insert_voice_sample` / `list_active_profiles` / `match_active_profiles` / `revoke_voice_sample` と明示パスのDBを使う。raw tracksと特徴量はprivateファイルへ、Python側のAI入力へは参照だけを渡す。source hashと解析版・対象範囲を登録前に検証し、重なりや混在区間を見本にしない。
  冪等キーはscope・feedback版・原音と対象範囲・modelから作り、native sampleのcapture_sourceへ保存する。専用声DB単位のプロセス間ロックを取得し、同じキーの既存sampleを読取検索して再利用する。保存済みの人物・model・原音範囲の指紋が違えば拒否する。声sampleとactive profileの更新はnative API自身のtransactionへ委ね、外側に別transactionを重ねない。返答前の停止でもsampleにキーが残るため、次回の読取で復旧する。専用DBを読む連携だけを追加し、native sampleへのINSERT/UPDATEを独自実装しない。
  ビルドはMinutesの依存を固定し、通常のHomebrew RustやシステムPATHを置き換えない。観測したRust 1.84.0で不足する場合は、専用のrustupツールチェーンを使い、解決した完全なバージョンとCargo.lockをビルド記録へ固定する。モデルは既存フォルダを参照し、比較対象はcommunity-1とlegacy。モデルのライセンス表記を保持する。
- [ ] **Step 4: Verify passing and run the capability gate.** 上記試験をPASSさせ、専用一時DBで「解析→確認済み区間の登録→別区間／別録音の照合→失効」を確認する。音声モデルの追加は `minutes setup --diarization --model community-1 --download-only` を専用設定で行い、large-v3設定を変えない。ビルドや必要な公開APIが成立しない場合は、機能が接続済みと報告せず、追加のforkやサービスへ進む前に差分を設計へ戻す。
- [ ] **Step 5: Commit only the task's sources and lockfiles.** 個人音声・モデル・DB・ビルド成果物を含めない。Message: `feat: bridge Minutes diarization and confirmed voice samples`。

### Task 2: 人物・回答・更新依頼を一つの永続化契約にする

**Files:** Create `voice_minutes/memory_store.py`、`tests/test_memory_store.py`; Modify `voice_minutes/pipeline.py` のState初期化。

**Interfaces:** `MemoryStore(db: sqlite3.Connection, *, scope: Scope)`; `ensure_owner(name: str) -> str`; `put_person_candidate(source: SourceRef, data: dict) -> str`; `freeze_question(data: dict) -> str`; `accept_feedback(snapshot: FeedbackSnapshot) -> dict`; `pending_outbox(now: float) -> list[dict]`; `finish_outbox(outbox_id: str, result: dict) -> None`; `dependent_recordings(refs: tuple[str,...]) -> list[str]`。

- [ ] **Step 1: Add failing store tests.** 同じ回答の再取得でoutbox数が1、回答変更は別版、解析版や条件の違う古い質問は `reconfirm`、normalからlocal人物・用語・抜粋が取得できないことをassert。声見本や規則の失効で依存する自動判定だけが再評価対象となり、人の確認済み対応は残る試験も置く。
- [ ] **Step 2: Run** `uv run --locked python -m unittest discover -s tests -p test_memory_store.py -v`; 未実装によるFAILを確認。
- [ ] **Step 3: Implement `MemoryStore`.** additive migrationで人物・属性・原文索引・質問・回答版・依存関係・outbox・revision_jobs・Notion object mappingsを作る。人物には変更しないIDを使い、呼び名だけで統合しない。回答と更新依頼の保存は既存Stateと同じtransaction。既知の本人表記「緒方」を声未登録の本人情報として初期化する。規則やサンプルは削除で履歴を失わず失効として扱う。
- [ ] **Step 4: Re-run to PASS**, 途中の例外で回答とoutboxが片方だけ保存されないこと、および既存 `tests/test_pipeline.py` の取り込み・再開試験を確認。
- [ ] **Step 5: Commit** `feat: persist scoped conversation memory and feedback outbox`。

### Task 3: 人物を会話から育て、既知の声を聞き直さない

**Files:** Create `voice_minutes/speakers.py`、`voice_minutes/person-memory.schema.json`、`tests/test_speakers.py`; Modify `voice_minutes/prompts.py` の人物候補用プロンプト。

**Interfaces:** `align_units(transcript: dict, analysis: dict) -> dict[str, AudioEvidence|None]`; `resolve_speakers(units: list[dict], matches: list[dict], people: list[dict], *, policy: VoicePolicy) -> tuple[SpeakerDecision,...]`; `PersonMemoryExtractor(generate).extract(transcript: dict, decisions: tuple[SpeakerDecision,...], context: dict) -> list[dict]`; `person_questions(source: SourceRef, decisions: tuple[SpeakerDecision,...], units: list[dict], context: dict) -> list[dict]` は表示する代表発言と固定SourceRefを返す。

- [ ] **Step 1: Add failing tests.** fixtureのpolicyは threshold=.80 / min_margin=.10 とし、.93/.60の既知声は自動表示・質問0、.93/.90は確認待ち。同じ話題だけの別録音は統合しない。「兄が言っていた」は兄の参加を確定しない。複数話者をまたぐASR区間、重なり、30分境界の同名track、時刻のない原文は、根拠なく一人へ寄せないことをassertする。
- [ ] **Step 2: Run** `uv run --locked python -m unittest discover -s tests -p test_speakers.py -v`; FAILを確認。
- [ ] **Step 3: Implement alignment, resolver and grounded candidate extraction.** 文字範囲・原音範囲・録音と解析版で結合する。threshold通過に加えて次点との差と人物情報の矛盾を判定する。採用済みのnative evidenceだけを既知声として使い、AI出力はプロフィール候補として保存する。出典・有効時点を要求し、候補は確認済み属性を上書きしない。確認行には複数の短い代表発言を置き、その範囲からだけ見本を採る。保留した質問は新しい根拠が増えた場合だけ再検討する。
- [ ] **Step 4: Re-run to PASS.** 人物の確認から音声見本が作れない場合も人物情報が残ること、所属の変化が過去属性を消さないこと、未確定話者をすべて同じ表示にしないことを追加確認する。
- [ ] **Step 5: Commit** `feat: resolve recurring speakers with persistent person context`。

### Task 4: 日常語・人名・会社用語の文脈付き補正

**Files:** Create `voice_minutes/vocabulary.py`、`voice_minutes/word-corrections.schema.json`、`tests/test_vocabulary.py`; Modify `voice_minutes/prompts.py` の補正候補用プロンプト。

**Interfaces:** `Vocabulary(store).candidates(source: SourceRef, text: str, context: dict) -> list[dict]`; `propose(source: SourceRef, rules: list[dict], generate) -> tuple[TextCorrection,...]`; `apply_to_units(units: list[dict], corrections: tuple[TextCorrection,...]) -> list[dict]`; `invalidate(rule_id: str) -> list[str]`。

- [ ] **Step 1: Add failing tests.** 本人を指す「尾形」は緒方へ、別人の尾形は不変。「機能の使用」を仕様と確認した文脈を補正しても「使用する」は不変。仕事のACEと一般語エースを区別。同音語の複数候補は保留、数値・否定・期限を語彙規則で変えない。無効化すると元ASRから再計算し、以前の補正へ重ね掛けしないことをassertする。
- [ ] **Step 2: Run** `uv run --locked python -m unittest discover -s tests -p test_vocabulary.py -v`; FAILを確認。
- [ ] **Step 3: Implement scoped rules and validated edits.** 正式表記、読み・正当な略称、誤認識、文脈条件、根拠、確認状態を保存する。AIは候補となる原文範囲と有効なrule_idだけを返す。範囲の元文字列・適用条件・競合を検証し、意味の判定が揺れるものは確認待ちへ。既知の本人表記を毎回尋ねない。ASRヒントやMinutesのグローバル辞書を直接更新せず、初期版は後段補正を使う。
- [ ] **Step 4: Re-run to PASS**, 元ASRと原文ID・文字範囲が不変で、scope=currentの訂正が将来の自動規則へ昇格しないことを確認。
- [ ] **Step 5: Commit** `feat: correct vocabulary with confirmed contextual rules`。

### Task 5: 原文を保った人物・用語レイヤーを議事録へ接続

**Files:** Create `voice_minutes/record-enrichment.schema.json`、`tests/test_enriched_records.py`; Modify `voice_minutes/{records.py,record-part.schema.json,record-summary.schema.json,prompts.py,rendering.py,integrations.py}`。

**Interfaces:** `RecordBuilder.__call__(transcript: dict, *, enrichment: Enrichment|None=None) -> dict`; `CodexSummarizer.detailed(transcript: dict, *, enrichment: Enrichment|None=None) -> dict`; `validate_summary` は既存形式と拡張形式を受け付ける。拡張生成物はversion=3とし、raw `sources` と `source_hash` を保ち、別の `annotations` に補正・人物対応・参照を保存する。`record_blocks` はv2/v3を描画する。

- [ ] **Step 1: Add failing tests.** 元ASRのhash・source_idsと全文網羅性が保持されつつ、名前と補正語が完成本文へ出ることをassertする。許可した人物以外の名前、出典のない担当・受諾は拒否し、本文にSPEAKER/原文ID/時刻が出ないことを確認。enrichmentなしの既存v2は同じ結果で通す。
- [ ] **Step 2: Run** `uv run --locked python -m unittest discover -s tests -p 'test_*records.py' -v`; 新しい試験のFAILを確認。
- [ ] **Step 3: Implement the optional enrichment layer.** raw sourceとAIへ渡す表示用の作業単位を分ける。許可する話者は確認済み／基準を満たす音声照合＋既存の明示ラベルから作る。キャッシュキーは当該部分のEnrichmentと知識参照も含める。本文の引用・数値・留保・順序の既存検証を弱めない。人物情報・過去発言の必要部分だけを既存のAI整理へ渡し、特徴ベクトルは渡さない。
- [ ] **Step 4: Run to PASS** 新規試験と `tests/test_records.py`、`tests/test_rendering.py`、`tests/test_integrations.py`。local-only変更時にAIへ渡すcontextが空であること、v2の既存キャッシュと発行再開を壊さないことを検証する。
- [ ] **Step 5: Commit** `feat: enrich detailed records without changing source evidence`。

### Task 6: Notionの横断確認待ち・人物・用語の入口

**Files:** Create `voice_minutes/notion_memory.py`、`tests/test_notion_memory.py`; Modify `voice_minutes/{cli.py,pipeline.py,integrations.py}`、`config.example.toml`。

**Interfaces:** `NotionMemory(client, store).bootstrap(parent_page_id: str) -> dict`; `project_pending(limit: int=100) -> dict`; `poll_answers(now: float) -> list[FeedbackSnapshot]`; `project_people_and_terms(refs: tuple[str,...]) -> dict`; `set_result(question_id: str, result: dict) -> None`。親は現在の「会話ログ」と同じ `5b9ab2f4-281a-4cc7-a25a-29b20994fa7b` を導入時の候補とし、実際のクライアントの読取・書込権限を事前確認する。

- [ ] **Step 1: Add failing client tests.** DB作成応答断後の再実行で重複しない、質問の同じ管理キーは同じ行、apply=falseは取り込まない、古い質問版は再確認、300秒より前の空pollは省略、localはNotionへ投影しないことをassertする。人が編集中の新回答を、前の処理の完了通知が消さない試験も置く。
- [ ] **Step 2: Run** `uv run --locked python -m unittest discover -s tests -p test_notion_memory.py -v`; FAILを確認。
- [ ] **Step 3: Implement the schema and receiver.** 同じ親に「会話の記憶」を作り、その配下へ標準DB「確認待ち」「人物」「用語」。確認待ちの表示は、確認内容(title)、種類(select)、対象の会話(relation)、抜粋・候補・理由(rich_text)、回答(rich_text)、反映先(select: 今回と今後／今回のみ／該当する過去も)、反映する(checkbox)、状態(select: 未回答／保留／回答受付／反映中／反映済み／一部保留／再確認)。人物・用語へのrelationは存在する場合だけ付ける。管理キーと版は通常ビューから隠し、厳密な対象はローカルの固定質問へ結合する。
  作成前の検索・ローカルintent・応答後の読戻しを使ってbootstrapを再開可能にする。既存 `NotionClient.request` とバージョンを利用し、APIキーやOAuthを新設しない。標準ビューの非表示項目はサポートされるAPIまたは初回だけ接続済みNotionツールで設定する。ページの手編集を自動的な知識更新と解釈せず、「訂正を依頼する」から同じ確認行を作れる入口を置く。
- [ ] **Step 4: Re-run to PASS**, 回答受付・人物反映・声採用・ページ反映の状態が独立して表示されることを確認。fake HTTPで権限不足・pagination・429・タイムアウトを検証し、実データの作成はTask 8で行う。
- [ ] **Step 5: Commit** `feat: add Notion memory and cross-conversation feedback tables`。

### Task 7: 同じNotionページへ訂正版を再開可能に発行

**Files:** Create `voice_minutes/revisions.py`、`tests/test_revisions.py`; Modify `voice_minutes/{publishing.py,integrations.py}`。

**Interfaces:** `publish_revision(client, request: RevisionRequest, record: dict, *, resume: bool=False) -> dict`; 返却値は元と同じ `id` / `url`、および `revision_id` / `complete`。新規発行manifestと別ファイルへ、対象ページ・旧生成root IDs・旧canonical内容・新operations・properties・進行phaseを凍結する。

- [ ] **Step 1: Add failing revision tests.** 途中停止からの再開でpage POST=0、同じURL、旧生成物の読戻し前にarchiveしないことをassert。追記やarchiveの応答断、途中のプロパティ不一致、生成領域の人による変更、新回答の到着を試し、未照合の版を完了扱いにしない。人の追加メモは残す。
- [ ] **Step 2: Run** `uv run --locked python -m unittest discover -s tests -p test_revisions.py -v`; FAILを確認。
- [ ] **Step 3: Implement staged revision publication.** 元の発行記録とページを照合し、変更対象の生成rootだけを特定する。「記録を更新中」の短い表示と新版を追記し、新版全体を読戻してから、旧生成rootと更新中表示を整理する。旧rootをarchiveする直前にも人の変更を検証する。応答不明は現状態と凍結operationsを照合して続け、無条件再送しない。すべての本文・summary propertiesを照合後にcompleteを保存する。
- [ ] **Step 4: Re-run to PASS** 新規試験と `tests/test_publishing.py`。新規発行中のv2へrevisionを割り込ませないこと、更新時のAPI上限・paginationが既存と同じ制約を満たすことを確認。
- [ ] **Step 5: Commit** `feat: revise existing Notion minutes with resumable readback`。

### Task 8: ワーカーへ接続し、初期2会話から評価して導入

**Files:** Create `voice_minutes/memory_worker.py`、`tests/test_memory_flow.py`、`scripts/evaluate_memory.py`; Modify `voice_minutes/{pipeline.py,cli.py,integrations.py}`、`scripts/install.py`、`config.example.toml`、`docs/{operations.md,verification.md}`。

**Interfaces:** `MemoryWorker(cfg, state, bridge, generator, notion_memory)`; `after_asr(row: dict, transcript: dict) -> Enrichment`; `poll_feedback(now: float) -> None`; `run_one_outbox(now: float) -> bool`; `run_one_revision(now: float) -> bool`; `seed(recording_ids: list[str]) -> dict`。CLIは `memory setup` / `memory status` / `memory seed <recording-id...>` / `memory evaluate <private-fixture-path>` を運用者向けに追加する。

- [ ] **Step 1: Add failing end-to-end fixture tests.** 原音→ASR1回→仮人物→Notion回答→人物確定→声採用→別録音の照合→確認行を増やさず自動表示、までfake bridge/HTTPで通す。quality拒否なら人物は残り声だけ保留、用語訂正ならASR呼出し回数不変、matching_pastは条件に合う指定対象のみ。private intentが途中で届いた場合、後続のcontext投影・AI・Notionが止まることをassertする。
- [ ] **Step 2: Run** `uv run --locked python -m unittest discover -s tests -p test_memory_flow.py -v`; FAILを確認。
- [ ] **Step 3: Integrate the worker.** feature flag `memory_enabled=false` を既定にし、明示scopeとprivate intentを全送信直前に再確認する。既存WorkerLockの下で重い子プロセスは一つずつ。回答のpollは300秒を初期値とする軽量仕事として切り離し、長い音声処理中でも回答をローカルへ受け付けられるよう、専用SQLite接続・APIレート制御の共有を実装する。声採用と再生成は順に実行し、古いrevisionを新しい回答へ置き換える。既存v2は引き続き再開可能、新しいmemory-enabled生成にv3を使う。
  seedは既存の兄・家族の二つのジョブから有効なASRを再利用し、人物候補と確認待ちを作る。本人の声や兄の実名を推定で確定しない。人の確認なしに全既存ページの書き換えや声登録を開始しない。Statusは機能の接続状況・未処理数・声の登録状態を示し、個人の発言や秘密を通常ログへ出さない。
- [ ] **Step 4: Verify all required behavior.** `uv run --locked python -m unittest discover -s tests -v` と `cargo test --manifest-path native/minutes-bridge/Cargo.toml` をPASSさせる。実音声はGit外の評価定義で、見本・調整・評価を録音単位で分け、誤名付け・識別率・確認回数・誤補正・時間・メモリ圧力・スワップを記録する。利用可能な評価材料が不足すれば未検証範囲として報告し、精度保証を作らない。Task 1で選んだモデルと実測に基づくVoicePolicyを記録してから有効化する。
  専用領域とバックアップでNotion bootstrap・一行の回答・同じページの読み返しまで確認し、ワーカーの実行先を更新する。既存サービスは処理中でないことを確認して再起動し、登録・プロセス復帰・新録音→Notionを別々に確かめる。初期の人物確認は利用者の回答を待ち、自己回答で登録しない。
- [ ] **Step 5: Commit** `feat: connect persistent memory feedback to the recording pipeline`。全体レビューで仕様との対応・送信境界・再開・誤学習を確認し、結果と未検証箇所を報告する。

## Self-Review and Handoff

仕様1–5はGlobal ConstraintsとTasks 1/5/8、仕様6はTask 1、仕様7–8はTasks 2/3、仕様9はTask 4、仕様10はTask 6、仕様11–13はTasks 2/6/7/8、仕様14の評価・導入はTask 8で扱う。Review Focusの各行は該当タスクの試験へ含めた。共有型名と後続TaskのInterfacesを統一し、判断を決めないTBDや全実装の写経を置かない。

実行方法の推奨はNative（同じセッションで順に実装し、最後に全体を別担当がレビュー）。音声・人物・原文・更新の契約が密に結びついており、現行コードと調査結果の文脈を保つ方が、タスクごとに実装者を入れ替えるより利用枠を抑えやすい。計画の確認と実行方法の選択後に、対応する実行スキルへ進む。
