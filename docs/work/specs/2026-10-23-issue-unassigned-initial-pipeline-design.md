# 設計・実装計画 — 2026-10-23

今後のMinutes中心化の設計判断は[アーキテクチャ](../../project/architecture.md)を正本とする。本書は初期方式の判断記録として保持する。

この文書は初期版の設計記録。2026-10-24の会話記録改定は [詳細記録の設計](2026-10-24-issue-unassigned-detailed-conversation-records-design.md) を優先する。新形式ではNotionにカテゴリ別まとめと詳細会話を保存し、発言参照や時刻は内部だけへ保持する。

ユーザーの詳細仕様と「本人にしかできない操作以外は自律的に進める」指示に基づき、このセッションで直接実装する。

## 採用構成

iPhone Shortcuts → iCloud minutes-inbox（音声＋SHA256完了マーカー）→ 単一Pythonワーカー・SQLite → Minutes `transcribe --json --language ja` → Codex `exec` → Notion Data Source。

Minutesの音声認識のみを利用。独自の音声認識やWebアプリは作らない。キューは内容ハッシュを主キーとし、音声・文字起こし・要約をチェックポイント保存する。

比較した方式：

1. Minutes watch＋Markdown監視：既存監視を再利用できるが、音声ハッシュ、プライバシー分類、投稿状態との対応が間接的。ソースのアーカイブと独立キューが競合する。
2. **小規模キューからMinutes transcribeを呼ぶ（採用）**：監視はポーリングになるが、ハッシュ検証・再処理・クラウド送信禁止を一箇所で扱え、二重の要約・Markdown保存を避けられる。
3. Whisperを独自統合：Minutesが既に提供する処理を重複実装するため不採用。

## 境界

- 音声はApple iCloudに同期される。音声認識APIへは送信しない。
- 通常ログの文字起こしテキストはCodexに送る。Notionには完成した要約のみ。
- `local-only/`の音声は文字起こしまで。CodexにもNotionにも送らない。同じ音声を通常フォルダに再投入しても自動公開へ昇格させない。
- Codexは専用CODEX_HOME、既存認証のコピー、read-only、shell無効、MCP設定なし、ephemeral。APIキーは使わない。
- NotionトークンはKeychain。通常ログへ外部コマンドのstdout/stderrや会話内容を出さない。
- 起動時と定期スキャンで復旧。SQLite＋プロセスロックで単一書き込み。
- iCloud到着判定は安定時間だけで断定せず、完了マーカーのSHA256とローカルコピーが一致することを必須にする。
- Notion作成前に処理ID検索。書き込み成否不明時は検索だけを再試行し、確認できないまま再作成しない。RESTに一意制約がないため、可用性より二重投稿回避を優先する。

## 実装タスク

1. キューと取り込み：SHA256、同期途中、再起動、local-only、同一ファイルの重複をテスト。
2. ASR/Codex/Notion：コマンド境界、JSON Schema、長文分割、API制限、タイムアウト後の照合をテスト。
3. CLIと導入：status/retry/healthcheck/backup、Keychain、専用設定、launchdを用意。
4. iPhone：署名可能なShortcutsテンプレートと手動作成手順、長時間・画面ロック実機試験表。
5. 疑似E2Eと実機E2Eを区別して記録。ネットワークとホーム書き込み制限により実行できない工程は明記。

## 実行環境で確認した制約

Mac M4 / 24GB / macOS 26.6.2。Codex CLI 0.162.1 ChatGPT認証済み。Homebrew、ffmpeg、Python 3.13あり。Minutes未導入。
この実行環境からGitHubへのDNS接続は失敗。Homebrewのホームキャッシュ書き込みも拒否。承認要求による解除は許されていないため、制限を回避せず、導入コマンドをローカル実行用に用意する。

## 検証上の重点

完了マーカーが音声より先に到着／途中でファイル更新／Notion作成直後に応答断／クラッシュ直後の再開／private音声の別名再投入／Codex出力に偽コマンドや不正JSON。
