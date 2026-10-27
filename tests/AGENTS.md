# テストの規約

`tests/`には、架空データと隔離した保存先で再現できる振る舞いのテストを置く。[共通指示](../AGENTS.md)、[Python共通規約](../docs/development/python_conventions.md)、[実装規約](../src/AGENTS.md)を適用する。検査コマンドとCI・実機確認の範囲は[成果物横断の検証戦略](../docs/development/testing_strategy.md)を正本とする。

## 説明とテストの単位

- 新規・変更するテストとfixtureは英語ASCIIの`snake_case`で命名する。テストのdocstringは日本語でGiven（前提）/ When（操作）/ Then（期待する結果）を説明する。fixtureと補助関数は日本語のGoogle Style docstringに従う。
- 一つの振る舞いを単位にし、正常系・異常系・境界値を確認する。実装の行順や同じ文言の存在だけを固定するテストを追加しない。
- 配置・依存の変更では`architecture/test_architecture.py`を確認する。実装の責務を変更した場合は、公開契約と失敗・再開のテストを併せて更新する。
- 既存のunittest形式とpytest形式を、無関係な変更で一括移行しない。命名・docstringの意味はレビューで確認し、専用自動検査があると想定しない。

## データと外部操作の安全条件

- `tmp_path`または`TemporaryDirectory`へ音声の代用品、SQLite、設定、成果物を置く。ユーザーのHOME、iCloud入力、稼働workerのDB・設定・ログを試験先にしない。
- 実録音、会話本文、認証情報をfixture・標準出力・ログ・Gitへ持ち込まない。固定した架空の内容とテスト専用の認証ダミー値を使う。
- Notionは`voice_minutes/components/test_publishing.py`のFakeNotionなどの代替、Minutesは`voice_minutes/clients/test_minutes_client.py`の代替CLI、HTTP・子プロセスは必要に応じたmockを使う。通常のテストからNotion、Codex、Minutesの実サービスやモデルダウンロードを呼ばない。
- 子プロセスを使う場合は時間制限と後始末を確認する。書き込み成否不明、再試行、保存済み成果物の再利用を、実サービスへの再送で検証しない。

## OS固有の検証

`voice_minutes/clients/test_macos.py`のDarwin限定テストは、子プロセスで実際のカーネルI/O policy APIを呼ぶ。ユーザーデータは取得せず、Darwin以外ではskipする。実APIで確認した境界とmockで確認した境界を分け、Linuxでの成功をmacOS実機確認へ広げない。
