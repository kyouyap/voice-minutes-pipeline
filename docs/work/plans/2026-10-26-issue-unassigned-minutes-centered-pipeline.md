# Minutes中心の議事録生成への移行 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development。親が計画・統合・最終検証を担当し、各タスクをimplementerが実装、read-only reviewerが確認する。Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 同期済みの録音から、Minutesでまとめと話者付きの整文した逐語録を作り、既存の復旧機能でNotionへ保存・照合する。

**Architecture:** Minutesの既存生成・分割・話者対応付けを拡張し、このリポジトリは取り込み、成果物の保管、Notion表示・公開、処理状態を担当する。生成済みの旧議事録は作り直さず公開を再開し、未生成の録音から新方式を使う。

**Tech Stack:** Python >=3.11、uv、SQLite、Minutes v0.30.10のRustコード、Codex CLI、Notion API、macOS arm64、launchd。Markdown解析には既存ライブラリ`markdown-it-py`を使う案とする。

**Spec:** [アーキテクチャ](../../project/architecture.md)、[処理シーケンス](../../project/sequence.md)、[業務フロー](../../project/business_flow.md)、[実装規約](../../../src/AGENTS.md)。

状態: **2026-10-26の会話で内容承認済み、2026-10-27に6タスクの実装・独立レビュー・合成検証を完了し、mainへ統合・push、新worker起動確認済み**。最終統合レビューの4指摘を`5549d94`で修正し、限定再レビューで全件解消を確認した。統合先で判明したSQLite復元互換性も`9b7c3a0`で修正・レビューし、全210テストを確認した。実録音の一連処理は未確認。検証結果と未実施の範囲は[検証記録](../../verification.md)を参照する。

## Global Constraints

- 新規録音は「取り込み → Minutesで議事録生成 → Notion保存・読み戻し確認」へ進める。文字起こしだけで完了する分岐や録音ごとの確認回答は追加しない。
- 全実質発言、話者、原順、否定・条件・数値を保持する。応答は最大3段。分割境界の字下げの補正は行わず、逐語録は再要約せず連結する。
- 名前はMinutesの対応表から表示へ適用する。本文・参加者・ToDo担当者に推定注記を付けず、元のラベルと由来情報は内部に保持する。
- 原音、生の文字起こし、既存議事録、既存Notionページ、SQLiteの旧表・未反映データを保持する。旧非公開指定は自動公開へ変更しない。
- 独自の後段LLM、人物記憶、登録・訂正画面、分割境界を解析し直す処理、新しい部分生成キャッシュは追加しない。
- 既存の重複防止、投稿前の永続化、成否不明時の照合、子プロセス停止、メモリ圧迫時の待機、専用Codex環境を維持する。
- 会話本文・認証情報をGit、fixture、通常ログ、標準出力へ出さない。検証は架空の文章、代替CLI、代替Notionを使う。認識・話者推定・発言保持の精度評価は行わない。
- Pythonの公開型は3.11互換とし、新規・変更関数は英語ASCIIの名前、日本語Google Style docstringを使う。テストの説明はGiven / When / Thenに従う。
- ソース移行時に他者の未コミット変更を保存する。特に既に変更されている`docs/development/python_conventions.md`を上書き・復元しない。
- 本書の作成・確認は、実装、常駐サービスの切替、実録音の再処理、Notionへの試験投稿の実施承認にはしない。

## Review Focus

1. 原文中の`佐藤`への言及は置換せず、発言者・担当者のラベルだけを対応表で表示する。Task 4で本文と担当者の合成テストを置く。
2. Minutes内で途中失敗・上限超過が起きた録音を、部分的な逐語録のまま完成扱いにしない。Task 1・3で代替生成器と不完全な成果物を試す。
3. 投稿成功後、録音全体の完了保存前に停止しても再投稿しない。Task 5で停止・再起動を試す。
4. 旧形式の投稿途中で変換規則・fingerprintが変わり、再開不能にならない。Task 4・5で既存manifestをそのまま読む。
5. 複数のCodex呼び出し、音声処理、専用workerを含む子プロセスを停止時に残さず、会話由来の命令でツールを起動しない。Task 2・3で引数・環境・プロセス群を確認する。

## 作業の順序と保存先

Task 1 → 2 → 3 → 4 → 5 → 6の順で進める。Task 1・2はMinutesの既存コードへの差分、Task 3以降はこのリポジトリの連携である。タスクごとに対象テスト・自己レビュー・独立レビューを通し、担当範囲だけをコミットする。稼働サービスは作業中に切り替えない。

| 保存するもの | 提案する配置・扱い |
| --- | --- |
| upstreamの基準 | `patches/minutes/upstream.json`にrepository、v0.30.10のcommit、パッチ識別子を記録 |
| Minutes側の変更 | `patches/minutes/0001-meeting-output.patch`、`0002-restricted-codex.patch`。upstreamソース全体はGitへ複製しない |
| 具体的な記載指示 | `templates/minutes/meeting-record.md`。実行時にmy_infoや外部スキルを読まない |
| ビルド用ソースと成果物 | Git外の`.runtime/minutes-build/`。通常の録音処理や通常インストールのたびにはビルドしない |
| 原音・旧成果物 | 既存の`data/audio/`、`transcripts/`、`summaries/`を維持 |
| 新方式の保存済み成果物 | `data/summaries/<job_id>.minutes.json`にMinutesの`get --json`結果を原形で保存。`job_id`は既存の音声SHA-256 |
| Notion投稿状態 | 既存の`data/summaries/<job_id>.publish.json`。旧形式の既存内容を変更せず引き継ぐ |

`data`は起動時に確定した既存設定のパスを指す。新しいNotionのDB、公開用Webサーバー、CI、クラウドの成果物置場は作らない。

## Task 1: Minutesでまとめ・逐語録を保存できるようにする

**Files:**
- Create: `patches/minutes/upstream.json`, `patches/minutes/0001-meeting-output.patch`, `templates/minutes/meeting-record.md`
- Patch対象: upstream `crates/core/src/summarize.rs`, `crates/core/src/pipeline.rs`, `crates/core/src/markdown.rs`, `crates/core/src/resummarize.rs`, `crates/core/src/diarize.rs`と各ファイル内の既存ユニットテスト

**Interfaces:**
- Consumes: v0.30.10の`Summary`, `parse_summary_response`, `format_summary`, `summarize_agent_with_runner`と`Frontmatter.speaker_map`。
- Produces: `Summary.edited_transcript: String`、`Summary.category: Option<ConversationCategory>`、`Summary.uncertainties: Vec<String>`。カテゴリは`打ち合わせ / 家族 / アイデア / 雑談`の4値。既存`text`を概要、`key_points`をカテゴリに応じた要点として併記する。
- 保存形式: 既存のMarkdown＋frontmatterを維持し、frontmatterに任意の`category`、本文に`## Edited Transcript`、`## Uncertainties`を追加。既存`## Transcript`は生の文字起こしとして保持する。`get --json`の既存frontmatter/body契約を使う。
- 逐語録の構文: 話題はH3、発言は`- 元の話者ラベル: 発言`、応答は最大3段の箇条書き。元のラベルは名前へ置き換えず、話者不明の場合だけ`話者不明`を使う。

- [x] **1. 合成した返答のparse・format・再読込テストを書く。** 要点と概要が両方残り、逐語録の話者・日本語・3段の字下げが保持されること。`## Transcript`と`## Edited Transcript`を取り違えず、同名節の重複は不正とすること。
- [x] **2. 長文用の代替runnerテストを書く。** 部分A・Bの逐語録がその順で一度ずつ残り、reduceへ送る入力には逐語録が含まれないこと。map/reduceの失敗、空の逐語録、出力切断時は完成結果を返さないこと。
- [x] **3. upstreamの対象テストを実行し、追加契約で失敗することを確認する。** `cargo test -p minutes-core summarize::tests`と`cargo test -p minutes-core markdown::tests`。既存テスト失敗と新しい失敗を分けて記録する。
- [x] **4. 既存の生成・parse・formatを拡張する。** 全実質発言を残す具体的な指示をテンプレートへ記載し、概要・要点・決定・ToDo・未決・不確実な情報と逐語録を区別する。旧独自JSONを移植しない。名前の推定は既存話者対応付けを使い、逐語録の元ラベルは保持する。
- [x] **5. 既存分割を調整する。** 初期値案はsource chunkを16,000 bytes、単一返答上限を64,000 bytesとし、既存の最大32 source chunks・全64 callsを保つ。部分逐語録はparsed結果から原順に連結し、まとめだけを既存reduceへ渡す。生成全体が失敗した場合は次回に生成を再試行し、新しい部分生成キャッシュは作らない。
- [x] **6. 既存の保存・再要約経路へ新項目を通す。** `pipeline.rs`からcategoryをfrontmatterへ渡す。`resummarize::render_ai_body`と`AI_SECTIONS`にも専用節を加え、既存APIで再要約しても旧逐語録が重複・残留しないようにする。このリポジトリの通常業務に再要約工程は追加しない。
- [x] **7. 対象テストとRust全体の検査を実行する。** `cargo test -p minutes-core`、`cargo fmt --all -- --check`、対象featureを指定した`cargo check -p minutes-cli --features parakeet,metal,engine-sherpa`。パッチを元の固定commitへ適用し直しても同じ検査が通ることを確認する。
- [x] **8. 差分と自己レビュー結果を独立reviewerへ渡し、修正後にTask 1だけをコミットする。** レビューでは指示文の網羅、構造保持、部分結果の拒否を確認する。モデルの発言保持精度が確認済みとは報告しない。

録音時間は約2時間を想定するが、Minutesのdiarizationには現状7,200秒の上限がある。実装では秒数の端数を含む約2時間の入力を扱う案として上限7,500秒を提案し、割当てを伴わない境界テストを追加する。既存の資源保護を外して上限を広げない。対応に新しい音声分割・統合方式が必要と分かった場合は、正本の複雑化時の再検討条件に従う。

新規テスト名は`parse_and_format_preserve_edited_transcript`、`agent_reduce_excludes_edited_transcript`、`agent_partial_output_is_not_complete`とする。最初のテストは`assert_eq!(parsed.edited_transcript, expected_notes)`、分割テストは`assert_eq!(final_summary.edited_transcript, [part_a, part_b].join("\n\n"))`を含める。

## Task 2: 制限付きCodex実行と変更版Minutesの導入手段を用意する

**Files:**
- Create: `patches/minutes/0002-restricted-codex.patch`, `scripts/build_minutes.py`, `tests/test_minutes_build.py`
- Modify: `scripts/install.py`, `tests/test_install.py`
- Patch対象: upstream `crates/core/src/summarize.rs`, `crates/core/src/config.rs`のCodex起動・設定型と対応ユニットテスト

**Interfaces:**
- Consumes: Task 1の固定upstream＋パッチ、既存`unpack_minutes(archive, target, expected_sha)`、現在の`codex_command`の実行制限。
- Produces: `python scripts/build_minutes.py --output <archive>`。ソースcommitとパッチSHA、archive SHAを併記したローカル成果物を返す。
- Installer: `--minutes-only --minutes-archive PATH --minutes-sha256 HEX`で検証済みのローカルarchiveだけを取り込む。通常の公式Release導入を維持し、変更版を未指定の公式binaryで代用しない。
- 追加設定: `SummarizationConfig.agent_model: Option<String>`を既定値`None`で追加し、VMPから現在の`codex_model`を設定する。共通の`prepare_agent_invocation`が要約・話者推定の両方でCodexへ`--model`を渡す。

- [x] **1. fake download/buildを使うテストを書く。** commit・パッチ不一致、archive SHA不一致、symlink・外部パス混入を拒否し、既存の稼働用binaryとdylibを壊さないこと。ビルド失敗では既存インストールを変更しないこと。
- [x] **2. Codex起動テストを書く。** 要約生成と話者対応付けの両方で、model、read-only、ルール・ユーザー設定・ツール類の無効化を共通の引数生成が適用すること。入力はstdinとする。環境allowlistと認証検査は親プロセス境界を持つTask 3で確認する。
- [x] **3. 追加テストが現行コードで失敗することを確認する。** Pythonは対象unittest、upstreamは変更するagent runnerのユニットテストを実行する。実Codexへの送信は行わない。
- [x] **4. Minutesの既存Codex起動へ必要な制限を加える。** `prepare_agent_invocation`のCodex分岐へ既存VMPの制限と明示modelを適用する。独立した後段生成器や専用名のラッパーは作らない。任意名ラッパーはMinutesのCodex判定を通らないため、共通の起動処理を拡張する。
- [x] **5. 固定ソースからローカルarchiveを作れるようにする。** 基準commitは`8f4aa2fbeea7e7563341c334949d016053403d33`。公式`release-cli.yml`のarm64ビルドと同じfeature・sherpaの共有ライブラリ構成を使う。4ファイルを`minutes-macos-arm64-sherpa/`へまとめる。Apple署名や新しいCI・公開先の用意を必須にしない。
- [x] **6. Installerに明示archive入力を追加する。** 既存の安全な展開処理を再利用し、変更版は公式`0.30.10`と別の`0.30.10-vmp.<patch_digest>`ディレクトリへ置く。導入だけで既存設定やLaunchAgentを変更しない。
- [x] **7. 対象テストとローカルビルドを確認する。** archive内の4ファイル、実行時ライブラリ、`--version`、`process --help`、`get --help`を確認する。パッチ識別子を確認できる情報をbinaryへ持たせ、公式binaryを誤用した場合は新方式の起動前に拒否する。
- [x] **8. 独立レビュー後にTask 2をコミットする。** ソース・パッチ・toolchain・archiveの来歴はローカルビルド記録へ残す。再ビルドでarchiveのバイト列が同一になる保証とは区別する。

新規テスト`test_invalid_patch_digest_preserves_installed_minutes`は`assert installed_binary.read_bytes() == original_binary`、`test_archive_only_install_preserves_configuration`は`assert config_path.read_bytes() == original_config`を含める。ネットワーク取得とcargoは代替実装で検査する。

## Task 3: ソース配置とMinutes連携の公開契約を整える

**Files:**
- Move: `voice_minutes/` → `src/voice_minutes/`。規約は`src/AGENTS.md`、取込は`src/CLAUDE.md`へ移す
- Create: `src/voice_minutes/models/{recording,minutes,job}.py`, `src/voice_minutes/config/settings.py`, `src/voice_minutes/clients/{files,processes,minutes}.py`, `src/voice_minutes/components/minutes_processing.py`
- Modify: `pyproject.toml`, `uv.lock`, `AGENTS.md`, `README.md`, `scripts/install.py`、移動したモジュールのimport・既存テストのpatch先
- Create: `tests/test_minutes_client.py`, `tests/test_minutes_processing.py`, `tests/test_packaging.py`
- Modify: `tests/test_resource_policy.py`, `tests/test_integrations.py`, `tests/test_install.py`

**Interfaces:**
- `Recording(job_id: str, audio_path: Path, recorded_at: datetime)`。
- `ArtifactRef(job_id: str, path: Path, kind: Literal['minutes', 'legacy_summary', 'legacy_record'])`。受け渡す値だけを表し、Minutes全体の代替JSONを定義しない。
- `MinutesProcessing.process(recording: Recording) -> ArtifactRef`。設定は初期化時に受け取り、生成済みなら再利用する。
- `MinutesClient.process(audio_path: Path) -> Path`、`MinutesClient.get(meeting_path: Path) -> dict[str, object]`。`process`が常時返すstdout JSONの`status`と`file`を読み、返された保存先を`get <file> --json`へ渡す。Serviceから直接使わせない。
- `GenerationPending`、既存の`Retryable`・`Uncertain`・`Permanent`相当の公開例外は`models/job.py`へ置く。本文・秘密を例外へ含めない。

生成完了は`process`の成功だけでは判定しない。`get --json`の本文と既存`frontmatter.status`・`processing_warnings`を確認する。`complete`で必要な節がある場合と、`degraded`でも警告が次の話者関連だけの場合に限り、公開用の参照を返す。`summarize_failed`・`summary_coverage_incomplete`、音声ソース欠落、未知の警告、`transcript-only`・`no-speech`は未完成として保留する。これは構造・処理状態の判定であり、内容の正確性の採点ではない。

- 許可する完全一致のstep/reason: `diarize/engine_unresolved`, `diarize/engine_failed`, `diarize/system_stem_only_failed`, `diarize/worker_busy`, `diarize/worker_timed_out`, `diarize/worker_panicked`, `diarize/capability_rejected`, `attribution/diarization_collapsed`。
- 話者名が見つからないだけなら保留しない。`diarization_collapsed`の場合は名前を適用せず`話者不明`へ表示し、内部の警告と元ラベルを保持する。

- [x] **1. 配置・package data・公開入口のテストを書く。** clean wheelを別の一時環境へ入れ、リポジトリ外から`python -m voice_minutes --help`と`vmp --help`を実行できること。旧成果物の読取に必要なschemaを同梱すること。
- [x] **2. fake Minutes CLIのテストを書く。** `process <audio> --content-type meeting --language ja --template meeting-record`へ渡し、stdout JSONの`status='done'`と`file`から保存先を取得し、`get <file> --json`へ渡すこと。`process --json`という存在しないオプションを追加せず、stderrの表示や最新ファイル探索へ依存しないこと。非成功status・保存先不正なら保存・公開しないこと。
- [x] **3. 成果物の保存・再利用テストを書く。** 正常なnative JSONをatomicに`<job_id>.minutes.json`へ保存してから参照を返すこと。不完全JSON、必要なまとめ・逐語録節の欠落、重複節、元ラベルとの不整合を完成扱いにしないこと。`process`成功でも要約未完成なら保留し、話者関連警告だけなら匿名で公開へ進めること。再利用可能な既存ファイルがあれば生成を呼び直さないこと。
- [x] **4. 停止・資源待ちと認証のテストを新経路へ接続する。** 現行の子プロセス群停止テストを再利用し、Minutesからさらに起動された子も終了すること。メモリ圧迫・資源状態不明でattemptsを増やさず、中断時点から300秒以上先へ待機すること。専用`CODEX_HOME`、環境変数allowlist、API key非継承・API key認証拒否を確認し、stderrや本文を通常ログへ出さないこと。
- [x] **5. 失敗を確認してからsrcへ移し、公開型とClient・Componentを実装する。** Configの読込は入口1回、ClientはCLI・ファイル・プロセスだけを扱う。Minutesの親環境に専用Codex環境と`MINUTES_CONFIG_PATH`・`MINUTES_DATA_DIR`を明示し、要約と話者推定の双方へ継承させる。modelとテンプレートを設定し、話者分離とagent生成を有効にする。timeout初期案は生成agent全体1,800秒、音声処理を含む外側10,800秒とし、両者を区別する。無制限待機にはしない。
- [x] **6. 依存・検証設定を固定する。** `markdown-it-py`を実行依存へ追加する。Ruff、mypy、pytest、types-jsonschemaを開発用dependency groupへ固定し、lockを更新する。型の厳格検査はまず追加モジュールへ適用し、Task 5完了時には`src/voice_minutes/`全域を対象にする。全体ignoreは追加しない。
- [x] **7. 対象テスト、Ruff、型検査、wheel検査を実行する。** editable installだけで動く状態を完了としない。`src/AGENTS.md`と`CLAUDE.md`の取込、rootと正本文書の相対リンクも追随させる。
- [x] **8. 独立レビュー後にTask 3をコミットする。** この時点では新Componentの検証までとし、既存workerの生成経路を切り替えない。

`test_saved_minutes_artifact_is_reused`は`assert process_calls == 1`と`assert second_ref == first_ref`、`test_speaker_warning_does_not_block_publication`は`assert artifact.kind == 'minutes'`を含める。`test_successful_process_with_incomplete_summary_is_pending`では`pytest.raises(GenerationPending)`を確認する。

## Task 4: Minutes成果物をNotionへ表示・公開する

**Files:**
- Create: `src/voice_minutes/components/notion_publishing.py`, `src/voice_minutes/components/notion_rendering.py`, `src/voice_minutes/components/legacy_records.py`, `src/voice_minutes/clients/notion.py`
- Move/refactor: 既存`publishing.py`の操作計画・manifest・照合、`rendering.py`の旧表示、`integrations.py`のNotion HTTP部分
- Create: `tests/test_minutes_rendering.py`, `tests/test_legacy_publication.py`
- Modify: `tests/test_publishing.py`, `tests/test_rendering.py`, `tests/test_integrations.py`

**Interfaces:**
- `NotionPublishing.publish(recording: Recording, artifact: ArtifactRef, *, resume: bool = False) -> PublishResult`。
- `PublishResult(status: Literal['complete', 'waiting', 'reconcile', 'blocked'], page_id: str | None, page_url: str | None, error_code: str | None)`。
- 表示変換はnative bodyと`frontmatter.speaker_map`からNotionブロック・ページ属性を作る。元JSONを書き換えて保存し直さない。
- 旧v1・v2は旧読取・検証・表示を専用互換処理へ置き、旧fingerprint・操作順・manifest versionを維持する。生成機能は含めない。

- [x] **1. 架空のnative成果物で表示テストを書く。** 3段の発言、同一話題への後戻り、聞き取り不明、匿名話者、名前あり話者を含め、原順・本文・階層が残ること。概要・要点・決定・ToDo・未決・不確実な情報とカテゴリ属性を確認する。
- [x] **2. 名前の適用範囲をテストする。** `SPEAKER_0`を`佐藤`へ対応させても、発言内容の別人への言及は変わらないこと。本文・参加者・ToDo担当者に同じ表示名を使い、推定注記・confidence・機械時刻・発言IDを表示しないこと。元speaker_mapは保持すること。
- [x] **3. 旧成果物の互換テストを書く。** v1・v2の保存済みJSONを読み、旧表示が変化しないこと。v2の既存manifestは同じfingerprintとoperationsで再開できること。v1の既存ページが見つかった場合も、未完了ジョブでは旧予定内容を読み戻してから完了へ進めること。
- [x] **4. 既存の公開失敗テストを新Component経由で動かして失敗を確認する。** `test_saved_append_with_lost_response_is_not_repeated`、`test_unsaved_sent_append_remains_uncertain_without_retry`、`test_changed_content_or_lost_manifest_is_not_adopted`、`test_mismatching_remote_content_is_not_overwritten`を維持する。
- [x] **5. 表示変換と公開Componentを実装する。** CommonMarkの見出し・段落・箇条書きの解析には`markdown-it-py`を使う。rawの`## Transcript`は公開対象にせず、整文逐語録節を変換する。未知の構文・深すぎる階層で本文を黙って捨てず、内容を保つ変換ができない場合は公開前に保留する。
- [x] **6. 既存公開処理を再利用する。** 1録音1ページ、分割送信、親子ブロックの順序、ページ・全ブロック・属性の読み戻しを維持する。既存のmanifestがある場合は保存済み予定内容を固定し、表示規則の変更で再生成・上書きしない。
- [x] **7. 対象テスト、Ruff、型検査を実行する。** 日本語の長文と100件を超える階層ブロックを代替Notionで保存・照合し、API実送信は行わない。
- [x] **8. 独立レビュー後にTask 4をコミットする。** 表示変換に推定・再要約処理が紛れていないこと、Clientに公開可否判断が漏れていないことを確認する。

`test_speaker_map_does_not_replace_names_inside_utterances`は、`SPEAKER_0`の表示名を`佐藤`にしても別人への発言`田中さんへ聞きます`が変化しないことをassertする。`test_legacy_manifest_keeps_original_fingerprint`は`assert actual_manifest['fingerprint'] == original_manifest['fingerprint']`を含める。

## Task 5: 全体手順を接続し、旧ジョブを引き継ぐ

**Files:**
- Create: `src/voice_minutes/commands/cli.py`, `src/voice_minutes/services/recording_pipeline.py`, `src/voice_minutes/services/maintenance.py`, `src/voice_minutes/components/{recording_intake,job_tracking,maintenance}.py`, `src/voice_minutes/clients/{recordings,sqlite}.py`
- Modify: `src/voice_minutes/__main__.py`, `src/voice_minutes/config/settings.py`, `src/voice_minutes/models/job.py`, `scripts/install.py`, `config.example.toml`, `pyproject.toml`
- Remove after replacement: 旧`pipeline.py`, `integrations.py`, `records.py`, `prompts.py`の生成経路。旧形式の読取に必要なschema・検証・表示はTask 4へ残す
- Modify: `tests/test_pipeline.py`, `tests/test_cli.py`, `tests/test_jpr.py`, `tests/test_service.py`, `tests/test_basic_pipeline_rollback.py`
- Create: `tests/test_architecture.py`, `tests/test_cutover.py`

**Interfaces:**
- `RecordingIntake.scan(now: float | None = None) -> list[Recording]`。
- `JobTracking.list_ready(now: float) -> list[Job]`、`JobTracking.save(job: Job) -> None`。Component内でSQLite Clientを準備し、生の接続を上位へ返さない。
- `JobTracking.register(recording: Recording) -> None`は既存idを重複登録しない。Serviceが取り込み結果を登録し、取り込みComponentから状態管理Componentを直接呼ばせない。`Job`は現行jobs行の状態・再試行・公開先を表す値型で、列名と保存値を維持する。
- `RecordingPipeline.run_once(now: float | None = None) -> None`。ServiceがComponentを準備し、状態から次工程と再試行を決める。
- 管理操作は`services/maintenance.py`から対応Componentへ委譲し、CommandからClient・SQL・APIへ直接依存しない。`status`はDBを読取専用で開き、初期化・権限変更をしない。

- [x] **1. 既存SQLiteの状態別切替テストを書く。** `done`は何も送信せず、未公開の生成済みv1・v2はMinutesを呼ばず再開すること。`queued`・`transcribed`でも再利用できる成果物がなければ、録音日によらず新方式へ進むこと。stageだけを根拠に保存済み成果物を捨てないこと。旧・新成果物の両方がある場合は既存manifestとの対応を確認し、対応不明なら選び直さず保留すること。
- [x] **2. 停止位置と禁止境界のテストを書く。** 公開完了直後・全体完了保存前の停止、`publishing`の成否不明、旧`visibility=local`・`private_intents`・`local_done`、システム全体の送信停止を含める。旧非公開・送信停止ではCodexもNotionも呼ばず、旧表・成果物を変更しないこと。
- [x] **3. 依存と資源寿命のテストを書く。** stdlibのASTで合意済みの層間importを検査する。Serviceが参照先を渡すだけでファイルを開かないこと、ComponentがClientを閉じること、全体の状態と公開のcheckpointが別に保存されることも代替部品で確認する。
- [x] **4. 追加テストの失敗を確認し、既存取り込み・状態・CLIを責務に沿って移す。** JPRの同期確認、原音コピー、symlink拒否、hash重複、worker lock、heartbeat、429待機を再利用する。現行のjob ID・DB列・stage値を維持し、新方式でも生成完了は`summarized`へ進める。新しいDB状態機械は追加しない。
- [x] **5. Serviceを接続する。** 再利用可能なnativeまたは旧成果物があれば公開へ、なければMinutes生成へ進める。`publishing`なのに必要な成果物・manifestが見つからない場合は生成や新規投稿へ戻さず、照合・復旧待ちにする。公開Componentの結果から全体状態と次回予定を保存する。
- [x] **6. 旧独自生成を新規経路から撤去する。** `RecordBuilder`、独自Codex生成、旧プロンプト、旧生成専用分割・統合を実行可能な代替経路として残さない。旧生成専用テストは新契約のテストへ置き換え、旧読取・表示・再開の回帰テストは保持する。評価スクリプトは新方式を呼ぶ経路へ接続せず、廃止する旧生成APIへの参照を除く。
- [x] **7. CLI・installerを新入口へ対応させる。** `vmp = 'voice_minutes.commands.cli:entry'`、`python -m voice_minutes`と既存管理コマンドを維持する。新規のlocal-only指定を通常経路として案内せず、旧非公開データの保護とは分ける。既存ユーザーの設定・モデル・認証・Notion先を初期値で上書きしない。
- [x] **8. 全Pythonテスト、Ruff、src全域のstrict mypy、アーキテクチャテストを実行する。** 旧memory表の不変と未使用も既存rollbackテストで確認する。独立レビューと修正を終えてTask 5をコミットする。

`test_pending_legacy_artifact_resumes_without_minutes_process`は`assert minutes_process_calls == 0`、`test_completed_job_preserves_existing_notion_page`は`assert notion_write_calls == 0`、`test_legacy_local_job_never_enters_cloud_or_notion`は`assert (codex_calls, notion_write_calls) == (0, 0)`を含める。

## Task 6: 一連の動作と切替手順を確認する

**Files:**
- Modify: `tests/test_process_flow.py`, `tests/test_cli.py`, `README.md`, `docs/operations.md`, `docs/verification.md`, `docs/work/README.md`
- Create: `tests/test_backup.py`, `docs/operations/minutes-cutover.md`
- Modify only when the corresponding implementation is verified: `docs/project/architecture.md`, `sequence.md`, `business_flow.md`, `src/AGENTS.md`

**Interfaces:**
- 代替Minutesは`process/get --json`を提供し、代替Notionは既存`FakeNotion`のページ・階層・成否不明動作を再利用する。
- `backup`は既存音声・文字起こし・summaries・整合性のあるSQLite・設定に加え、Minutesのnative保存先、使用binaryとパッチの識別情報、Minutes設定とテンプレートを対象とする。専用Codex認証の内容を通常の検証成果物へコピーしない。

- [x] **1. 一連の合成テストを書く。** JPR相当の到着 → ローカル原音 → Minutes成果物保存 → Notionの分割投稿・読み戻し → 全体完了を実プロセス境界で通す。途中停止後に生成と投稿が重複せず、1録音1ページのまま完了すること。
- [x] **2. バックアップ・復元テストを書く。** 別の一時領域へ復元し、旧manifest、native成果物、元音声、SQLiteと参照先が一致すること。元データを変更せず、復元先の`status`だけでDBが書き換わらないこと。
- [x] **3. 対象コードを最小限修正し、以下の検査を実行する。** 新たな変更・失敗がない限り、同じ広い検査を繰り返さない。

```text
uv sync --locked
uv run --locked python -m pytest tests
uv run --locked python -m unittest discover -s tests -v
uv run --locked ruff check src scripts tests
uv run --locked mypy --strict src/voice_minutes
uv run --locked python -m pytest tests/test_architecture.py tests/test_packaging.py
uv build
git diff --check
```

- [x] **4. 入口・正本と運用手順を更新する。** 設計の各事項は対応する実装・検査根拠があるものだけ実装済みへ変更する。`docs/verification.md`では合成検証・ローカルbuild・実録音未検証・稼働未切替を分ける。別プロジェクト由来の不存在Make/CIを今回の完了条件として扱わない。
- [x] **5. 切替手順を具体化する。** 変更版binary、設定差分、実行checkout、バックアップ対象、未完了ジョブの扱いを示す。単一worker停止後に整合したSQLiteとファイルを退避し、切替後はlaunchd実行先・PID・heartbeat・DB・保存先・新旧成果物を確認する手順とする。これは手順書の作成であり、このタスクで常駐サービスは操作しない。
- [x] **6. ロールバックの条件を明記する。** 新方式で既に保存・投稿したジョブがある場合、古いコードと過去DBへ戻すだけでは重複を防げない。停止後に現在の公開状態を保全し、影響するジョブを保留してから戻す。切替後の状態を消す復元はしない。
- [x] **7. 親がブランチ全体を確認し、別reviewerが統合レビューする。** 未解決指摘を修正し、計画との対応、生成責務の集約、旧成果物の互換、安全境界、実施済みと未実施の区別を確認する。
- [x] **8. 実装結果と切替差分を利用者へ提示する。** コードの完成と稼働反映を分ける。実録音処理・Notion実書込み・サービス切替が必要な場合は、その具体的な対象を示して別途扱う。

`test_minutes_process_restart_publishes_once`は`assert (process_calls, created_pages) == (1, 1)`と元順の全文一致を確認する。`test_backup_restores_native_and_legacy_artifacts`は各artifactの復元前後のSHA-256一致を確認する。

## 調査根拠と計画の適用条件

調査は現checkoutとMinutes v0.30.10を読み取って行った。テスト・ビルド・実録音処理の実行結果ではない。

- 現行の`pipeline.py`にjob状態・原音保全・旧生成経路、`publishing.py`に投稿manifest・分割追記・読み戻し、`integrations.py`に制限付きCodex・Minutes・Notion呼び出しがある。上記タスクはそれらの責務を移し、復旧処理を再利用する。
- [Minutesの生成・分割・parse](https://github.com/silverstein/minutes/blob/v0.30.10/crates/core/src/summarize.rs)と[Markdown保存](https://github.com/silverstein/minutes/blob/v0.30.10/crates/core/src/markdown.rs)には既存契約がある。独自全文JSONを後段で組み立て直す方式は採用しない。
- [再要約の節の置換](https://github.com/silverstein/minutes/blob/v0.30.10/crates/core/src/resummarize.rs)も専用節追加の影響を受ける。生の文字起こしの節は保持する。
- [公式release workflow](https://github.com/silverstein/minutes/blob/v0.30.10/.github/workflows/release-cli.yml)のfeature・共有ライブラリ構成を再利用する。現行installerにはローカルarchive入力がないためTask 2で追加する。
- [markdown-it-pyの公式API](https://markdown-it-py.readthedocs.io/en/latest/using.html)はCommonMarkをtokenへ解析できる。Notionへの対応付けのみこのリポジトリが担う。

`docs/project/project_context.md`、`docs/project/decisions/README.md`、`docs/development/testing_strategy.md`、Make/CI設定は現checkoutでは確認できなかった。実在する正本と会話の承認を根拠とし、架空のADR承認や未実施の検証結果で補わない。

旧形式の互換処理は、公開途中・未公開の旧ジョブがなく、既存バックアップの復旧でその処理を必要としないことを確認するまで残す。撤去は別変更として扱い、現時点で削除期限や自動削除は設定しない。
