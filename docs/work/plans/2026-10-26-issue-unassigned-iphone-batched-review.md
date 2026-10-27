# iPhoneで確認し、訂正をまとめて反映する Implementation Plan

> **状態: 廃止（2026-10-26）**。利用者の承認により、確認・訂正・学習・訂正後の再生成を運用から外します。本書は過去の設計記録です。現行の戻し先は[基本パイプラインへの復帰](../specs/2026-10-26-issue-unassigned-basic-pipeline-rollback-design.md)を参照してください。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** iPhoneの標準ショートカットで声・用語・文章の訂正を下書きに貯め、確認終了後だけMinutesへ登録し、各議事録を一度生成して同じNotionページへ反映する。

**Architecture:** JPR取り込み、既存RecordBuilder、同一ページ更新のマニフェストを残し、名前・辞書・声の正本はMinutesへ寄せる。iCloudでは表示資料、未送信の下書き、全内容を含む確定依頼、Macの結果を分ける。確定依頼の上位台帳で全件検証→全件生成→Minutes登録→Notion発行を直列管理し、既存の録音単位キューへ後続依頼を先行投入しない。

**Tech Stack:** Python >=3.11、unittest、jsonschema、SQLite、既存Rust bridge／固定Minutes core、ffmpeg、iCloud Drive、iOS標準ショートカット、既存Codex整理経路とNotion発行処理。新しい有料API契約・Webサービス・人物プロフィールDBは追加しない。

**Spec:** 以下3文書は2026-10-26に利用者が「全体合意」と回答済み。反映の時機は最新のまとめて反映設計を優先する。

- [まとめて反映](../specs/2026-10-26-issue-unassigned-batched-review-design.md)
- [iPhoneの操作・辞書・声](../specs/2026-10-26-issue-unassigned-iphone-review-workflow-design.md)
- [Minutes再利用・旧Notion確認処理の退役](../specs/2026-10-26-issue-unassigned-minutes-native-review-design.md)

## Global Constraints

- 「利用者の普段の操作はiPhoneのみ。MacのCLIやデスクトップアプリの操作を要求しない。」
- 「録音は既存のJust Press Record → iCloud → Mac常駐処理を維持する。」
- 「議事録は既存の『まとめ＋詳しい会話記録』をNotionへ自動保存する。人の回答を待たない。Notionに質問や回答欄を作らない。」
- 「相手に登録用の発話を依頼しない。」普段の録音から明瞭な単独発話を切り出し、iPhoneで名前を確認する。
- 「下書きの到着では後者を一切開始しない。」声登録・辞書更新・生成・Notion更新は、完成した反映依頼の受理後に限る。
- 「通常の録音訂正は、明示的な『確認を終えてまとめて反映』でのみ開始する。無操作の時間では完了と判定しない。」300秒のデバウンスは新経路の完了条件にしない。
- 「辞書の整理だけなら、過去の議事録生成・Notion更新は0回。」通常の名前・本文訂正ではASRを再実行しない。
- 「全件を作成できるまで実ストアとNotionの更新へ進まない。」生成済み出力は再開に使う。複数ページが同時確定するとは扱わない。
- 「送信済み内容へ後から混ぜない。」追加訂正は次の下書きに保存し、実行中の処理を打ち切らない。
- 「入力中の一文字ごとの自動保存は約束しない。」保存成功した確定済みの一件までを復旧範囲とする。
- Minutes coreはcommit `8f4aa2fbeea7e7563341c334949d016053403d33`へ固定する。`confirm --save-voice`を使わず既存voice APIで品質判定する。
- canonical／aliases／misspellingsを分け、正しい呼び名を残す。辞書の誤認識をASRの正しい表記ヒントにしない。
- 特徴量・モデル・原音をiCloudの確認資料へ入れない。normalのみiCloudへ投影し、local-only、cloud_enabled=false、生成根拠の公開可否を出力直前にも検証する。
- 稼働worktreeを編集・削除しない。原音・旧台帳・更新途中のマニフェスト・人のNotionメモを消さない。今回の計画作成では製品コード・実設定・実データを変更しない。

## Review Focus

1. 絵文字、改行、引用符を含む入力と同期途中のファイル: 保存値を壊さず、全内容・ハッシュが一致する依頼だけ受理する（Task 3）。
2. 送信ファイル作成後・送信済み印の前に停止: 同じ依頼IDで復旧し、二回目の登録や生成を起こさない（Tasks 3, 6）。
3. 確認開始後の資料更新・二台編集・同じ文字列の複数箇所: 元の版・発言範囲を検証し、別の箇所へ勝手に適用しない（Tasks 3, 5）。
4. 生成中・キャッシュ再利用時・iCloud書込直前のlocal-only変更: 保存済みの候補・辞書由来も含め外部出力を停止する（Tasks 4, 5, 7）。
5. 確認用音声の期限切れと長期の未完了依頼: 入力した下書きと再開台帳を失わず、資料だけ再発行する（Tasks 4, 8）。

## 作業順と基準となるコード

```mermaid
flowchart LR
    A[1 作業領域と生成・発行の分離] --> B[2 Minutes接続]
    B --> C[3 下書き・依頼の台帳]
    C --> D[4 確認資料と初回議事録]
    D --> E[5 まとめて反映]
    E --> F[6 iPhoneショートカット]
    F --> G[7 常駐へ接続]
    G --> H[8 移行・退役の準備]
    H --> I[9 実機確認・移行・切替]
```

確認時の稼働コードは別worktreeのdetached HEAD `16c5c438ed83ff4b550943e33dde1da4e4c13c8a`。現在のmainは設計文書を積んだ別系統で、mainの古い製品コードから実装を始めない。実行開始時に稼働先とHEADを再取得し、変化があれば差分を読む。変化がない場合は上記HEADを指定して管理worktreeを作り、mainのこの計画と3仕様書だけを取り込む。稼働側とmainを無条件にマージしない。

実行用worktree、テスト用dataルート、実データのバックアップ先は開始時の台帳に絶対パスを記録する。以降のコマンドは実行用worktree内で行う。実サービスの切替はTask 9まで行わない。

## ファイルの責任

| ファイル | 責任 |
| --- | --- |
| `voice_minutes/revision_preparation.py` | 明示された入力から議事録を生成・検証し、発行せず成果物を保存 |
| `native/minutes-bridge/src/review.rs` / `transcription.rs` | Minutes公開コアの辞書・確認・辞書付きASRへの薄い接続 |
| `voice_minutes/minutes_native.py` | native辞書・immutableな元資料・確認・登録をPythonから操作 |
| `voice_minutes/review_protocol.py` / `review-envelope.schema.json` / `review-payload.schema.json` | 下書き・確定依頼・判断・訂正の通信契約と検証 |
| `voice_minutes/review_store.py` | 下書きの版、確定依頼、効果ごとの結果、生成・発行進捗。人物の正本は持たない |
| `voice_minutes/review_files.py` | iCloudの完成ファイルだけを取込・結果を投影 |
| `voice_minutes/review_catalog.py` / `review_audio.py` | 会話・発言・確認項目の表示資料と確認用音声 |
| `voice_minutes/minutes_workflow.py` | Minutes情報を既存Enrichmentに変換し、初回生成へ渡す |
| `voice_minutes/review_worker.py` | 確定依頼の検証・全件準備・native登録・Notion発行を再開 |
| `scripts/build_review_shortcut.py` / `shortcuts/review-actions.json` | 標準アクションで「会話を確認」を生成するための定義と検査 |
| `voice_minutes/{pipeline,cli,integrations}.py` | モード別の接続、実行順、既存ASRの差替え口 |
| `scripts/migrate_review.py` / `scripts/verify_review.py` | 旧受理済み処理の退役と、実動作の証跡確認 |
| `docs/{iphone,operations,verification}.md` | 初回iPhone設定、移行・復旧、実機確認の結果 |

既存の`records.py`、`rendering.py`、`publishing.py`、`revisions.py`、bridgeの声登録・照合、speakersの区間対応、vocabularyの範囲検証を再利用する。既存memoryファイルは、呼出し元を切り離したことと旧処理の退役が確認できたものから削除する。

## 共通インターフェース

以下は実装時に追加する契約。既存APIであるとの主張ではない。

- `PreparedRecord(recording_id: str, revision_id: str, inputs_sha256: str, record_path: Path, record_sha256: str)`。生成入力は`transcript`, `enrichment`, `knowledge_context`, `origin_refs`を持つ辞書。省略可能な後二者の既定値は空。
- `NativeSource(recording_id: str, asr_hash: str, analysis_hash: str, relative_path: str, source_sha256: str)`。Minutes形式の元資料はASR・解析版ごとに一度だけ作る。本文訂正や生成結果でこのファイルを更新しない。
- draft payloadは`work_id`, `device_id`, `revision`, `parent_revision`, `base_catalog_revision`, `tasks`, `decisions`, `operations`, `submission`を持つ。revisionはUUID、親なしはnull、submissionは未送信ならnull、送信開始後は`request_id`, `payload_b64`, `sha256`, `state`を保持する。送信開始した版から操作を変更しない。DraftとCommitの型・schemaを`review_protocol.py`へ、PreparedRecordを`revision_preparation.py`へ、NativeSourceを`minutes_native.py`へ定義する。
- `CommitRequest(request_id: str, work_id: str, draft_revision: str, tasks: tuple[dict,...], decisions: tuple[dict,...], operations: tuple[dict,...], supersedes_request_id: str | None=None)`。要再確認で副作用未実行の依頼を訂正し直す場合だけ、旧IDをsupersedesに指定できる。
- 操作は`operation_id`, `kind`, `target`, `before`, `after`を持つ。`kind`は`speaker`, `text`, `vocabulary_add`, `vocabulary_update`, `vocabulary_delete`。targetにはMac発行の対象IDと元の版を必須とし、本文ではsource_idと文字範囲も必須とする。複数目的の単語訂正はtextとvocabulary操作を同じ依頼に入れる。
- 判断は`task_id`, `state`を持ち、stateは`corrected`, `unchanged`, `held`。新しい録音が今回のtasksへ勝手に追加されることはない。
- `BatchResult`は辞書で、`request_id`, `phase`, `prepared_recordings`, `published_recordings`, `effect_results`, `issues`, `updated_at`を必須とする。phaseは`received`, `waiting`, `validating`, `needs_review`, `replaced`, `preparing`, `applying`, `publishing`, `retry_wait`, `done`。replacedは副作用未実行の要再確認依頼を修正版で置き換えた終端状態。
- `mode`は`legacy`, `draining`, `iphone`。既存設定の互換既定値はlegacy。drainingは新しいNotion回答取得を止め、受理済みだけ処理する。iphoneでは新旧の回答取込を同時実行しない。

通信ファイルは`schema=1`, `kind=draft|commit`, `payload_b64`, `sha256`のJSON envelope。SHA256は改行なしBase64文字列のASCIIバイトを対象とし、中のJSONのキー順を端末間で正規化する必要をなくす。中身はUTF-8 JSON。outerは最大8 MiB、operationsは最大1000件とする設計上の上限を設け、音声は別ファイルにする。本文は勝手にUnicode正規化しない。署名・ハッシュを利用者認証と混同せず、Mac発行対象・許可操作・元版へ照合する。

「生成1回」の測定単位は、その確定依頼で一つの議事録成果物を作る処理。RecordBuilder内部の詳細生成・要約などのAPI呼出し数とは分けて記録する。途中で失敗した生成の再試行はあり得るが、完成した成果物をNotionの再送のために作り直さない。

---

### Task 1: 稼働版を保ち、議事録の作成を発行から分離する

**Files:** Create `voice_minutes/revision_preparation.py`, `tests/test_revision_preparation.py`; Modify `voice_minutes/memory_worker.py`, `docs/verification.md`。

**Interfaces:** Produces `prepare_revision(cfg, request: RevisionRequest, inputs: dict, generate, *, guard) -> PreparedRecord`; `load_prepared(cfg, request: RevisionRequest, *, inputs_sha256: str) -> PreparedRecord | None`。発行処理は既存`publish_revision(client, request, record, *, resume=False)`を維持する。

- [ ] **Step 1: 作業領域と復旧元を記録。** using-git-worktrees手順で稼働HEADから隔離し、mainの計画・3仕様書をコピーする。既存サービスの実行先・設定・進行中revisionのphaseを読み取りで記録する。SQLiteはbackup APIで整合したコピーを取り、コピーを開いて原本と件数を照合する。音声・モデル・資格情報をGitへ入れない。
- [ ] **Step 2: 失敗する試験を書く。** `test_prepare_has_no_notion_or_native_writes`: `self.assertEqual(notion.calls, [])`, `self.assertEqual(native.writes, [])`。`test_prepare_cache_is_bound_to_full_input_and_record_hash`: 入力変更／成果物破損はキャッシュ不採用、同じ入力は`self.assertEqual(record_builder.calls, 1)`。`test_legacy_revision_still_publishes_same_page`: URL・人のメモ・再開動作は不変。
- [ ] **Step 3: 失敗を確認。** `uv run --locked python -m unittest discover -s tests -p 'test_revision_preparation.py' -v`。新しい分離APIがないためのFAILを確認する。
- [ ] **Step 4: 最小限の分離を実装。** `run_one_revision`内の既存入力固定とRecordBuilder呼出しを抽出する。準備関数で`after_asr`や人物・辞書更新を呼ばず、引数の入力だけで作る。入力・成果物ハッシュとガードをキャッシュ再利用時にも検証する。既存legacy経路は準備後に従来どおり発行して互換性を保つ。
- [ ] **Step 5: 通過確認とコミット。** 上記と`test_revisions.py`, `test_memory_flow.py`を実行しPASSを確認。`refactor: separate revision preparation from Notion publication`でこのTaskの変更だけコミットする。

### Task 2: Minutesの辞書・話者確認・辞書付きASRを既存bridgeへ接続する

**Files:** Create `native/minutes-bridge/src/{review,transcription}.rs`, `native/minutes-bridge/tests/review.rs`, `voice_minutes/minutes_native.py`, `tests/test_minutes_native.py`; Modify bridgeの`{Cargo.toml,Cargo.lock,src/main.rs,src/protocol.rs}`, `voice_minutes/minutes_bridge.py`, `scripts/build_minutes_bridge.py`。

**Interfaces:** `NativeMinutes(cfg, bridge).vocabulary(*, scope: Scope) -> dict` returns revisionとentries; `people(*, scope: Scope) -> tuple[dict,...]`はnative辞書と声profileの読取投影; `ensure_source(recording_id: str, transcript: dict, analysis: AnalysisRef, *, scope: Scope) -> NativeSource`; `confirmations(source: NativeSource, *, scope: Scope) -> tuple[SpeakerDecision,...]`; `review_candidates(source: NativeSource, *, scope: Scope) -> list[dict]`; `validate_operations(operations: tuple[dict,...], *, scope: Scope) -> dict`; `apply_effect(effect: dict, *, operation_key: str, scope: Scope) -> dict`。`MinutesBridge.transcribe(audio: Path, *, recording_id: str, scope: Scope) -> dict`は既存のtext/segments契約を返す。

- [ ] **Step 1: 失敗する契約試験を書く。** `test_confirmation_requires_exact_source_bytes`: 同じパスでも内容変更後は確認0件。`test_native_vocab_keeps_other_aliases_and_rejects_conflict`: 未編集の別名保持と同名競合拒否。`test_decode_hints_exclude_misspellings`: `self.assertNotIn('ノーショーン', hints)`。`test_effect_recovery_after_write_before_receipt`: 同じoperation_keyで声や辞書を重複登録しない。`test_scope_and_model_do_not_cross`: normal/local・モデルの混在拒否。
- [ ] **Step 2: 失敗を確認。** `uv run --locked python -m unittest discover -s tests -p 'test_minutes_native.py' -v`と、専用Rust 1.99.1で`cargo test --locked --manifest-path native/minutes-bridge/Cargo.toml --test review`。
- [ ] **Step 3: 公開コアと既存CLIで接続。** 辞書は`load_at`/`save_at`/`normalized`、確認は`write_speaker_confirmation_at`/`load_speaker_confirmations_for_source_at`、声は既存enroll/matchesを使う。normal/localの既存`memory/<scope>/`配下にnative辞書とoverlayを置き、ユーザー全体のMinutes既定保存先と混ぜない。元資料はupstream Markdownの型・serializerで作り、source unitとnative speaker labelの対応を保持する。候補は同じscopeのMINUTES_HOMEで`minutes vocabulary suggest <meeting> --json`を内部実行して取得し、日本語未知語の網羅検出とは扱わない。人物キーはnativeの不変IDと既存声profileの対応で保持し、表示名だけで統合しない。同名で識別できない場合は会話内の名前確定までとし、声の永続登録を見送る。登録効果のorigin_refsを返し、台帳でnative項目の版との対応を保存する。
- [ ] **Step 4: 辞書付きASRを接続。** 既存CLI transcribeは空ヒントなので、公開`transcribe_with_hints`をbridgeから一度だけ呼ぶ。bridgeの依存にwhisperとmacOS向けmetalを明示して同じ固定coreを利用し、既存モデルのパス・認識言語・30分分割／checkpointを保つ。CLIとbridgeのASRを両方実行しない。既存bridgeの声用configとASR用configを分け、ASRだけの呼出しにdiarizationモデルを必須としない。
- [ ] **Step 5: 単独の互換性ゲートを通す。** 上記試験、`test_minutes_bridge.py`, `test_bridge_build.py`、Rustの既存試験をPASSさせる。Git外の一時native領域で「元資料→名前確認→読取」「辞書→正しいヒント」「切り出し→声登録→別区間照合」を実行し、呼出し・返値を記録する。ビルド・ASR互換性が成立しなければ後続へ進まず、上流forkや別ASRを勝手に追加しない。
- [ ] **Step 6: コミット。** `feat: reuse Minutes vocabulary confirmations and hinted transcription`。モデル、実名、音声、native DB、ビルド成果物は含めない。

### Task 3: 下書きと確定依頼を分離し、再起動しても二重実行しない

**Files:** Create `voice_minutes/{review_protocol,review_store,review_files}.py`, `voice_minutes/{review-envelope,review-payload}.schema.json`, `tests/test_review_protocol.py`, `tests/test_review_store.py`, `tests/test_review_files.py`。

**Interfaces:** `decode_envelope(raw: bytes) -> dict`; `ReviewStore(db, *, scope).save_draft(payload: dict) -> dict`; `receive_commit(request: CommitRequest) -> BatchResult`; `next_commit(now: float) -> CommitRequest | None`; `save_phase(request_id: str, phase: str, result: dict) -> None`; `save_effect(request_id: str, operation_key: str, result: dict) -> None`; `effects(request_id: str) -> dict`; `ReviewFiles(cfg, store).receive() -> int`; `write_result(result: dict) -> None`。

- [ ] **Step 1: 失敗する試験を書く。** `test_draft_receipt_does_not_apply_or_enqueue`: `self.assertEqual(native.writes, [])`, `self.assertEqual(revision_rows, [])`。`test_commit_before_draft_has_all_operations`: `self.assertEqual(received_count, 5)`。`test_same_request_is_idempotent_but_changed_payload_is_rejected`: 同ID同内容は台帳1件、同ID別内容は拒否。`test_unicode_quotes_newlines_and_partial_files`: 入力の往復一致、壊れた／途中のファイルは受理0件。`test_restart_and_branching_drafts`: reconnect後の依頼ID維持、親版が分岐した下書きをmtimeで上書きしない。
- [ ] **Step 2: 失敗を確認。** `uv run --locked python -m unittest discover -s tests -p 'test_review_*.py' -v`。新しい契約・台帳がないためのFAILを確認する。
- [ ] **Step 3: 台帳と通信を実装。** 既存state.sqlite3へadditive migrationする。draft head、確定payload、phase、effect、prepared、publishedをscopeとrequest_idで一意化する。辞書・人物の値の正本をここに作らない。`drafts/<work_id>/<revision>.json`, `commits/<request_id>.json`, `results/<request_id>.json`を分け、完全性検証後にだけcommitを実行待ちへ置く。任意パス／コマンドはpayloadから実行しない。
- [ ] **Step 4: 再起動・順不同を検証。** SQLiteを閉じて開き直し、同じファイル再取込、commit先着、破損後に同名ファイルが完成、二台編集の分岐、同一箇所の最新版、原文へ戻す操作、辞書のみ、全件変更なしを試験する。`test_replacement_requires_effect_free_needs_review`でsupersedesが安全な要再確認依頼だけを置換することを確認する。最後に受信したファイルが完成済みとは仮定しない。
- [ ] **Step 5: PASSとコミット。** 追加3試験ファイルをPASSさせ、`feat: persist review drafts and self contained commit requests`でコミットする。

### Task 4: 初回議事録とiPhone用の確認資料をMinutesから作る

**Files:** Create `voice_minutes/{minutes_workflow,review_catalog,review_audio}.py`, `tests/test_minutes_workflow.py`, `tests/test_review_catalog.py`, `tests/test_review_audio.py`; Modify `voice_minutes/{integrations,speakers,vocabulary}.py`の必要な接続だけ。

**Interfaces:** `MinutesWorkflow(cfg, native, bridge).after_asr(row: dict, transcript: dict, *, staged_operations: tuple[dict,...]=()) -> Enrichment`; `ReviewCatalog(cfg, store, native).publish_recording(row: dict, transcript: dict, enrichment: Enrichment) -> dict`; `publish_dictionary() -> dict`; `select_clip(transcript: dict, analysis: dict, task: dict) -> AudioEvidence | None`; `write_clip(cfg, evidence: AudioEvidence, destination: Path) -> dict`。

- [ ] **Step 1: 失敗する試験を書く。** `test_unconfirmed_speakers_are_distinct_without_guessing_names`、`test_name_mentions_are_not_speaker_identity`、`test_correct_alias_is_preserved_and_wrong_form_is_range_checked`、`test_no_clean_clip_keeps_text_confirmation_available`。`test_private_change_before_catalog_write_leaks_nothing`: `self.assertEqual(exported_files, [])`。`test_native_dictionary_origin_becoming_private_is_not_exported_or_hinted`: 非公開へ変わった根拠由来だけを除外。`test_clip_expiry_preserves_draft_and_reissues_assets`: 下書き不変、資料だけ新規発行。
- [ ] **Step 2: 失敗を確認。** `uv run --locked python -m unittest discover -s tests -p 'test_minutes_workflow.py' -v`と`test_review_catalog.py`, `test_review_audio.py`。
- [ ] **Step 3: 初回生成用の変換を実装。** Minutesの有効な名前確認と確認済み声だけを根拠にし、既存align_units・文字範囲検証を再利用する。native辞書と既存訂正履歴を入力にし、正しい呼び名と引用・別人・曖昧語を無条件置換しない。旧PersonMemoryExtractorや旧人物台帳を新経路の名前の正本へ戻さない。自動照合の閾値は既存の較正記録を使い、未較正なら名前候補のままにする。
- [ ] **Step 4: 確認資料とclipを実装。** 日時・短いタイトル、原文、発言範囲、元資料の版、native辞書の表示コピーを発行する。非重複・単独・対応が立証できる区間だけffmpegで切り出す。音声を先に確定し一覧を最後にatomic保存。確認資料は生成が成功した時点で用意でき、Notionの一時障害だけでは永久停止しない。未登録話者とnative候補に加え、任意の発言を手動訂正できる一覧を出す。
- [ ] **Step 5: PASSとコミット。** 新規試験と`test_speakers.py`, `test_vocabulary.py`, `test_enriched_records.py`を実行。`feat: project Minutes based review tasks and ordinary conversation clips`でコミットする。

### Task 5: 全件準備してからまとめて反映し、失敗箇所から再開する

**Files:** Create `voice_minutes/review_worker.py`, `tests/test_review_worker.py`; Modify `voice_minutes/review_store.py`の対象別進捗、`voice_minutes/revisions.py`の必要なガード接続だけ。

**Interfaces:** `ReviewWorker(cfg, state, store, native, workflow, generate, client).tick(now: float) -> bool`; `validate_commit(request: CommitRequest) -> dict`; `prepare_commit(request: CommitRequest) -> tuple[PreparedRecord,...]`; `apply_commit(request: CommitRequest, prepared: tuple[PreparedRecord,...]) -> BatchResult`。Task 1のprepare_revision、Task 2のnative、Task 3の台帳を使う。

- [ ] **Step 1: 失敗する試験を書く。** `test_five_edits_build_one_record_only_after_commit`: `self.assertEqual(asr.calls, 0)`, `self.assertEqual(record_builder.calls, 1)`。`test_all_records_prepared_before_first_native_or_notion_write`: 二件目の生成失敗時に`self.assertEqual(notion.writes, [])`, `self.assertEqual(native.writes, [])`。`test_new_commit_cannot_supersede_active_revision`: 後続は上位待機列だけに存在。`test_dictionary_only_and_noop_have_zero_generation`: `self.assertEqual(record_builder.calls, 0)`。
- [ ] **Step 2: 失敗を確認。** `uv run --locked python -m unittest discover -s tests -p 'test_review_worker.py' -v`。
- [ ] **Step 3: 検証・準備段階を実装。** 一つの確定依頼を取得し、全対象の元版、原文範囲、同一対象の最終値、重なる編集、辞書別名競合、公開可否を最初に検証する。全体をneeds_reviewにする場合も正常な入力を残しissuesへ問題箇所だけ返す。staged_operationsを一時生成入力へ合成し、録音ごとに一つの成果物を準備する。tick一回で一つの段階／録音を進め、全件準備完了の条件と入力を台帳に保持して初回処理とも交互に進行できるようにする。本文に前回の明示訂正を重ね忘れず、生成文から元ASRを作らない。
- [ ] **Step 4: 登録・発行段階を実装。** 全準備成功後にnative効果を実行し台帳へ記録する。同一辞書への複数変更はnativeの最新revisionとの比較を含め一つの差分にまとめ、未編集別名を失わない。声は既存品質判定で不合格なら名前だけ反映する。登録成功後は既存publish_revisionを対象ごとに呼び、同じページへ更新する。
- [ ] **Step 5: 再開と競合を試験。** `test_native_write_ack_loss_reconciles_effect`、`test_second_page_failure_keeps_first_and_does_not_regenerate`、`test_source_changed_before_apply_requires_reconfirmation`、`test_identical_text_in_other_utterance_is_not_changed`、`test_private_origin_on_cached_inputs_stops_egress`、`test_archive_recovery_finishes_before_next_commit`を追加する。未完了の発行中は次の依頼を低位キューへ投入しない。既存guardを全体で無効化せず、legacyと新経路の所有を区別する。Notion読返し前はdoneにしない。
- [ ] **Step 6: PASSとコミット。** 新規試験と`test_revision_preparation.py`, `test_revision_queue.py`, `test_revisions.py`を実行し、`feat: apply sealed review batches with resumable publication`でコミットする。

### Task 6: 標準ショートカットで下書き・再開・最後の反映を操作する

**Files:** Create `scripts/build_review_shortcut.py`, `shortcuts/review-actions.json`, `tests/test_review_shortcut.py`; Modify `docs/iphone.md`。成果物の`会話を確認.shortcut`は実在の署名・exportを検証してから提供する。

**Interfaces:** `build_review_shortcut() -> dict`は編集可能なworkflow辞書; `validate_review_shortcut(workflow: dict) -> None`は制御経路・必要な入出力を検査する。Task 3のschema=1 envelopeを読み書きし、表示文言は承認済み画面案に合わせる。

- [ ] **Step 1: 通信と制御の失敗試験を書く。** `test_completed_item_saves_before_next_prompt`、`test_only_final_menu_path_writes_commit`、`test_relaunch_reuses_submission_id_and_payload`、`test_dictionary_entry_does_not_force_unrelated_tasks`。フィクスチャの入出力をTask 3で復号して、引用符・改行・絵文字も正確に往復することを検証する。単にアクション数を固定する試験にはしない。
- [ ] **Step 2: 失敗を確認。** `uv run --locked python -m unittest discover -s tests -p 'test_review_shortcut.py' -v`。
- [ ] **Step 3: 標準アクションを組む。** Menu/List/Quick Look/Ask for Input/Show Alert/Dictionary/Base64/Hash/Save Fileとループで構成する。音声と入力は別画面。保存後は「次を確認／下書きを見直す／確認を終える／保存して終了」。未確認が残るときは「残りを確認／今回は保留／保存して終了」。最終メニューの文言は「確認を終えてまとめて反映」。
- [ ] **Step 4: 保存・再開を組む。** 各一件を確定してから版別ファイルへ保存する。送信開始時にIDと固定payloadを先に保存し、その後commitファイル、最後に送信済み状態を保存する。起動時は送信中のIDと既存commitを照合して同じ内容を再利用する。二台編集の分岐は、版をリストから選び内容確認してから続け、mtimeで片方を捨てない。キャンセルで遡って未保存値を保存できるとは扱わない。下書き内の既知名・native既存用語を選択候補にして再入力を減らす。反映状況はMacの結果を読んだ時点の値を表示する。needs_reviewでは正常な訂正を残し、issuesの項目だけ現在版で再確認し、修正版を新ID・supersedes付きで送る。登録や発行の一部成功後は置換できず、元の依頼IDの進捗から再開する。
- [ ] **Step 5: import可能な成果物を検証。** 生成plistの署名だけで実行可能としない。既存wflow署名失敗を踏まえ、必要なアクションはMacのShortcutsアプリで正規作成・exportし、その形式を定義へ反映する。端末のbookmarkを偽造せず、iPhoneで一度だけ専用iCloudフォルダを選ぶ手順を付ける。Mac側の構造・通信確認とiPhoneの表示・再生・入力確認を別の証跡にする。
- [ ] **Step 6: PASSとコミット。** 契約試験を通し、`feat: add native iPhone review shortcut with draft resume`でコードと架空fixtureだけコミットする。iPhone未実施の操作はdocsに未確認と残し、Task 9で完了させる。

### Task 7: 常駐処理へ接続し、新経路でNotion回答を取得しない

**Files:** Modify `voice_minutes/{pipeline,cli,integrations,memory_worker}.py`, `config.example.toml`; Create `tests/test_review_flow.py`; Modify `tests/test_cli.py`, `tests/test_pipeline.py`。

**Interfaces:** Configへ`review_mode: str='legacy'`, `review_folder: str=''`を追加し`[review].mode/folder`から読む。`Pipeline(..., memory=None, review=None)`はiphone時にreviewだけを使用。`ReviewRuntime`を`review_worker.py`へ追加し、`receive_light(now) -> None`, `tick(now) -> bool`, `after_asr(row, transcript) -> Enrichment`, `build_record(row, transcript, enrichment) -> dict`, `after_publication(row) -> None`を既存段階へ接続する。重い処理はworker lock下で一件ずつ行う。

- [ ] **Step 1: 失敗する通し試験を書く。** `test_jpr_initial_publication_does_not_wait_for_review`、`test_iphone_mode_never_polls_or_projects_notion_questions`、`test_draft_sync_and_long_pause_have_zero_side_effects`、`test_initial_publication_retry_does_not_hide_review_materials`、`test_private_toggle_before_export_or_publish_stops_egress`。
- [ ] **Step 2: 失敗を確認。** `uv run --locked python -m unittest discover -s tests -p 'test_review_flow.py' -v`。
- [ ] **Step 3: モード別に接続。** 初回ASR→native enrichment→既存RecordBuilder→初回publishingは従来の段階を残す。軽量取込は独立SQLite接続で下書きを保存できるようにし、重い生成・声登録・発行は直接呼ばない。同期スレッドは受信専用であり、native／Notionの共有状態を変更しない。停止時はスレッドと接続を閉じる。private意図を先に取り込み、effect台帳のorigin_refsから該当native項目・声を共有出力と認識ヒントの候補から除外する。既存の声quarantineの条件を再利用し、無関係な確認済み情報を巻き込まない。
- [ ] **Step 4: 新旧境界を実装。** iphoneでは旧poll_feedback/start_feedback_poller、Notion人物・用語・質問投影、旧PersonMemoryExtractorの呼出しを行わない。drainingでは新しい回答の受付と質問生成・投影を止め、受理済みoutbox/revisionの再開だけ可能にする。既存memory設定を勝手に変換しない。通常のNotion発行・更新は残す。
- [ ] **Step 5: PASSとコミット。** 新規flow、`test_pipeline.py`, `test_jpr.py`, `test_process_flow.py`, `test_service.py`, `test_cli.py`を通し、`feat: run iPhone review independently of Notion feedback`でコミットする。

### Task 8: 確認済み情報の移行と、旧Notion確認ロジックの退役を準備する

**Files:** Create `scripts/migrate_review.py`, `voice_minutes/review_migration.py`, `tests/test_review_migration.py`; Modify `docs/operations.md`。本番データへの適用と旧コードの削除は、Task 9で実機確認後に行う。このTaskでは移行・退役条件を一時DBで検証する。

**Interfaces:** `plan_migration(cfg, state, native) -> dict`; `apply_migration(cfg, state, native, plan: dict) -> dict`。CLIは`--dry-run`を既定、`--apply --plan <file>`で固定計画を適用し、計画元の台帳・native版のハッシュ不一致なら中止する。`retire_legacy(cfg, state, plan: dict) -> dict`は未完了と保留履歴の保存済みを検査する。

- [ ] **Step 1: 失敗する移行試験を書く。** `test_only_human_confirmed_data_is_migrated`、`test_accepted_feedback_and_archiving_are_not_dropped`、`test_blocked_legacy_history_is_preserved_without_blocking_new_intake`、`test_migration_retry_does_not_duplicate_native_samples`、`test_unfinished_draft_and_request_survive_retention`。
- [ ] **Step 2: 失敗を確認。** `uv run --locked python -m unittest discover -s tests -p 'test_review_migration.py' -v`。
- [ ] **Step 3: 固定した移行計画を作る。** 既存の確認済み正式名・正しい別名・確認済み誤認識・有効な声sampleだけを列挙する。既存voice DBのsampleを再録音・再登録せず参照を維持する。同名衝突や曖昧な旧規則は自動統合せず要再確認へ。人物の推測属性や未確認候補を新辞書に流し込まない。
- [ ] **Step 4: 退役条件を実装。** 回答取得停止境界を記録し、安全に完了できる受理済みジョブを既存マニフェストで完了する。archiving中を破棄しない。blockedは根拠・回答・対象版・停止理由をGit外の退役記録へ保存して照合する。新経路を止めず再確認できる参照を残す。退役判定が真になる条件を検査し、削除対象と残す共有処理を列挙する。既存のNotionページ／DBは自動削除しない。
- [ ] **Step 5: 保持と復旧を実装。** 確認資料は完了後7日、未回答資料は30日で再発行対象、完了回答・結果は30日を既定とする。ただし未送信下書き・未完了依頼・重複防止台帳・再開に必要な内容は消さない。原音とnative登録はこの整理に含めない。移行後データを旧版のライターへ戻して二重処理しない復旧手順も記す。
- [ ] **Step 6: PASSとコミット。** 一時環境で移行試験、nativeの再読取、復旧コピーでの件数・参照一致を確認し、`feat: prepare migration and retirement of Notion review`でコミットする。稼働worktreeや本番台帳へはまだ適用しない。

### Task 9: 実機の一連動作を確かめ、常駐を切り替える

**Files:** Create `scripts/verify_review.py`, `tests/test_review_verification.py`; Modify `docs/{iphone,operations,verification}.md`, `README.md`。

**Interfaces:** `verify_review(cfg, *, request_id: str | None=None) -> dict`はsource→生成入力→native効果→Notion読み返し→iCloud結果の対応を検査する。`checks`を個別に返し、未実施は`not_verified`、失敗は`failed`、確認できたものだけ`passed`。単一のprocess exit=0から全体完了を作らない。

- [ ] **Step 1: 証跡判定の失敗試験を書く。** `test_missing_iphone_receipt_is_not_complete`、`test_notion_readback_pending_is_not_complete`、`test_cached_generation_counts_once_and_partial_publish_is_visible`。`self.assertNotEqual(report['overall'], 'passed')`を未実施・部分失敗で確認する。
- [ ] **Step 2: 自動試験を一度通す。** `uv run --locked python -m unittest discover -s tests -v`と専用ツールチェーンで`cargo test --locked --manifest-path native/minutes-bridge/Cargo.toml`。依存・モデル・資格情報へ接続しない通常試験を先に通し、必要な実試験を別記する。
- [ ] **Step 3: 分離環境で実機確認。** iPhoneでフォルダの初回指定→短い音声を再生→名前選択→本文／用語訂正→下書き保存→中断→再開→見直し→まとめて反映→状態確認を通す。同期だけでは生成0件、同じ録音への複数訂正は成果物1件、辞書だけは0件をMac台帳と突き合わせる。実機操作の確認が得られるまでこの項目を完了にしない。
- [ ] **Step 4: 指定された実録音で品質を確認。** 利用者が確認した正解を使い、話者を区別できた割合・誤名付け・未確定、誤訂正、声採用の可否、処理時間・メモリを別々に記録する。長い録音／30分境界・重なり・日本語別名を含める。十分な較正資料がなければ自動名前確定を有効化せず、iPhoneでの名前確認経路を残す。
- [ ] **Step 5: 移行を適用して切り替える。** 稼働設定と全台帳の復旧点を保存する。旧コードを含む検証済みビルドのdrainingモードで新しい回答の受付を止め、受理済み処理を整理し、固定した移行計画を適用・読み戻す。その後review.mode=iphoneへ切り替える。サービス起動、iCloud取込、ASR、初回Notion読み返し、訂正後の同一ページ読み返しをそれぞれ確認する。新規録音の初回保存を実際に確認し、ラッパーの終了だけで常駐復旧としない。
- [ ] **Step 6: 旧確認コードを撤去。** 退役判定の成立後に`notion_memory.py`, `notion_ui.py`、不要な旧MemoryWorker／人物台帳への呼出し・CLIを削除し、共用の型・区間対応・発行処理だけ残す。旧設定のlegacy/drainingで誤起動しないよう、撤去後はiphoneを必須とし移行案内付きで拒否する。旧コード・設定は復旧点として保全する。専用試験を削除する前に移行・privacy・発行の回帰条件を新試験へ移し、変更した範囲の試験をPASSさせる。`refactor: retire Notion review after verified migration`でコミットする。
- [ ] **Step 7: 撤去後の常駐を確認。** 撤去済みビルドでサービスを再開し、新録音の初回発行と、iPhoneからの訂正反映を再確認する。通常のNotion出力と同一ページ更新の機能が残っていることを記録する。
- [ ] **Step 8: 完了記録とコミット。** 実施・未実施・制約をdocsに分け、`docs: verify iPhone review and native Minutes rollout`で個人データを除いた証跡をコミットする。全項目を満たすまで「実装・導入完了」と報告しない。

## 引き渡し時の状態

この計画は設計の合意を受けて作成したもので、上記Taskは未着手。計画作成時に製品コード・iPhoneショートカット・常駐・Minutes登録・Notionは変更していない。実装方法は、同じチャットで順に実装する方式を推奨する。既存native API、受付台帳、発行処理の接続が連続するため、実装者が文脈を保持しやすい。工程ごとに別の実装者とレビュアーを置く方式も選択できる。
