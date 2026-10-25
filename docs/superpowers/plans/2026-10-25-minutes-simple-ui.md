# Simple Notion Memory UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 承認済みの少ない情報量と人物選択を、既存Notion・常駐ワーカーで実際に使えるようにする。

**Architecture:** Notionの既存ホームに「確認する」ページと人物・用語のカード一覧を置く。質問は一件だけを管理するページに表示し、チェック式の回答を既存の版付きフィードバックへ渡す。人物選択と新規追加は別ページにし、内部の人物IDと表示中の質問版を固定して扱う。

**Tech Stack:** Python 3.11+, unittest, SQLite, existing Notion REST client and public Views/Blocks APIs; native Notion pages, to-do controls, gallery and toggle blocks.

**Spec:** `docs/superpowers/specs/2026-10-25-minutes-simple-ui-design.md`

## Global Constraints

- 入口を「確認する」「人物」「用語」の三つだけにする。
- 一画面で扱う質問は一件。詳細は開いたときだけ表示する。
- 登録済みの人物は人物IDで選択する。同名を理由に自動で統合しない。
- 表示を減らしても、未解決の質問・原文・証跡・履歴を削除しない。
- 既存のMacとNotionを使う。新しい製品Webアプリ・有料サービスを追加しない。
- 通常の名前・用語の訂正でWhisperを再実行しない。
- 人物の確認、声の採用、会話ページへの反映はそれぞれの状態を維持する。
- 通常領域の許可された記録のみNotionへ出す。声の特徴量やlocal-onlyの情報を送らない。

## Review Focus

1. 同じ名前の登録が複数あるとき、選択したIDだけを適用する。Task 1で固定。
2. 質問版が変わった後の古い画面からの回答を、別の発言へ適用しない。Task 2で固定。
3. 二つの回答が同時にチェックされた場合、任意に一方を採用しない。Task 2で固定。
4. Notion更新の途中で通信が切れても、次の表示更新で再開でき、二重の回答を作らない。Task 2で固定。
5. 保留後の再開、再起動、非公開への変更でも、質問の消失や情報の外部送信を起こさない。Task 3で固定。

## Files

- Modify `voice_minutes/memory_types.py`, `memory_store.py`: explicit person selection and new-person intent in the immutable snapshot.
- Create `voice_minutes/notion_ui.py`: native one-question projection, bound checkboxes, person picker, new-name page, progressive details and gallery configuration.
- Modify `voice_minutes/notion_memory.py`: optional UI delegation and readable person/term page bodies.
- Modify `voice_minutes/memory_worker.py`, `cli.py`: refresh after answers, explicit `memory ui` migration, continued background processing.
- Modify `tests/test_memory_store.py`, `tests/test_notion_memory.py`; create `tests/test_notion_ui.py`: real-store and stateful HTTP-boundary tests.

### Task 1: Resolve explicit person selections safely

**Files:** `memory_types.py`, `memory_store.py`, `tests/test_memory_store.py`.

**Interfaces:**
- Extend `FeedbackSnapshot` with defaulted `person_id: str | None = None` and `new_person: bool = False`.
- `_resolve_answer(question, answer, feedback_id, *, person_id=None, new_person=False)` returns an existing or newly confirmed local identity. Old snapshots remain readable and old positional arguments keep their meaning.

- [ ] **Step 1: Add failing tests** `test_explicit_person_id_selects_one_of_same_named_people`, `test_explicit_person_id_rejects_unconfirmed_or_unknown_person`, `test_explicit_new_person_does_not_merge_a_known_name`. Assert exact decision person IDs, no unintended profile changes, and one outbox item on repeated input.
- [ ] **Step 2: Run** `.venv/bin/python -m unittest discover -s tests -p test_memory_store.py -q`.
  Expected: new tests fail because the snapshot does not accept explicit person selection.
- [ ] **Step 3: Implement** explicit ID validation and new-person intent, preserving question-version, source, scope and feedback-history checks.
- [ ] **Step 4: Run** the Task 1 command, then `.venv/bin/python -m unittest discover -s tests -q`.
  Expected: PASS.
- [ ] **Step 5: Commit** the three Task 1 files with `feat: select remembered people by identity`.

### Task 2: Implement the native one-question UI

**Files:** create `notion_ui.py`, `tests/test_notion_ui.py`; extend the stateful HTTP test boundary in `test_notion_memory.py`.

**Interfaces:**
- `SimpleMemoryUI(memory)` uses the existing guarded `_request`, `_list`, durable store mappings, `_ensure_container` and immutable question versions.
- `install()` creates/reuses the native controls and migrates database presentation, preserving existing page/database IDs.
- `refresh()` updates only machine-owned frames when their bound version or projection data changes.
- `poll_answers()` returns `FeedbackSnapshot` values only for a valid, unambiguous bound action; existing IDs use `person_id`, new-name submissions use `new_person=True`.
- `project_person(person, page)` / `project_term(rule, page)` place details under collapsed toggles and preserve user-authored blocks.

- [ ] **Step 1: Add failing tests** for: three home destinations; one pending question; already answered questions disappearing from the pending flow; registered-person choice without text input; new-person-only text entry; multiple checked controls; stale versions; missing/edited action blocks; retry after a lost append; unchanged refresh preserving a checked answer; nested details and preservation of unrelated user content.
- [ ] **Step 2: Run** `.venv/bin/python -m unittest discover -s tests -p test_notion_ui.py -q`.
  Expected: FAIL because `SimpleMemoryUI` is missing.
- [ ] **Step 3: Implement** owned callout frames with durable bindings, recoverable append/rebuild, checked-action parsing, a candidate selector and a separate name-entry page. Native to-do checkboxes submit an answer in one tap. New names are edited in one dedicated paragraph and confirmed by its checkbox. If a managed write is incomplete, disable its binding until readback verifies the rendered blocks.
- [ ] **Step 4: Implement** three root destinations by converting people/terms to full-page galleries, moving the existing pending database under the confirmation page as history, and shortening the root introduction. Do not trash or recreate databases. Gallery cards show only names and, for people, voice state.
- [ ] **Step 5: Run** the Task 2 command and the full unittest suite.
  Expected: PASS; private/scope tests still pass.
- [ ] **Step 6: Commit** Task 2 files with `feat: add focused Notion memory pages`.

### Task 3: Integrate, apply and verify the real Notion workflow

**Files:** `notion_memory.py`, `memory_worker.py`, `cli.py`, `tests/test_notion_ui.py`, applicable existing flow tests and usage documentation.

**Interfaces:**
- `NotionMemory.install_ui()` enables the UI only after setup exists; `refresh_ui()` is a no-op before installation.
- UI answers share `poll_answers` with the existing database inbox. `MemoryWorker.poll_feedback` refreshes the view after the store handles each answer.
- `./scripts/vmp memory ui` applies and rereads the migration without running audio processing. Bootstrap/status expose its confirmation URL after installation.

- [ ] **Step 1: Add failing tests** for optional installation, worker answer/refresh, no duplicate handling across poll cycles, held-question reopening, existing row identity preservation, source privacy change, and re-entrant/restart projection.
- [ ] **Step 2: Run** `.venv/bin/python -m unittest discover -s tests -p test_notion_ui.py -q`.
  Expected: new integration tests FAIL before the hooks exist.
- [ ] **Step 3: Implement** integration hooks, the explicit CLI migration and concise usage text. Keep old database feedback functional for existing rows.
- [ ] **Step 4: Run** `.venv/bin/python -m unittest discover -s tests -q` and `/Users/ogatatakuya/.local/bin/ruff check voice_minutes tests`.
  Expected: all tests and Ruff PASS. Do not reload acoustic models for UI verification.
- [ ] **Step 5: Apply** to the existing authorized Notion root. Reread the real root, gallery settings and a real pending page. Use browser UI to minimize database-page property visibility if needed, then verify mobile width. Preserve evidence screenshots and compare the actual controls with the approved mockups.
- [ ] **Step 6: Verify** choice/new-name/hold flows against isolated test content; do not answer real questions on the user's behalf. Restart the service only after checking that a heavy audio job is not interrupted; otherwise wait for a safe point. Check subsequent polling and page readback.
- [ ] **Step 7: Commit** integration and documentation; perform one fresh whole-change review, fix important findings with failing tests first, and preserve the active worktree and running pipeline.

## Approval and execution

The user explicitly approved the design and requested implementation in this conversation. Execute inline in the already isolated worktree; do not ask for a second plan approval. No push or merge is included in this task.
