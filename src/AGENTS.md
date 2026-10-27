# 実装規約

このファイルはソースコードの構成・責務・依存ルールの正本。[共通指示](../AGENTS.md)と[Python共通規約](../docs/development/python_conventions.md)を適用する。システム全体の役割は[アーキテクチャ](../docs/project/architecture.md)、実行順序は[処理シーケンス](../docs/project/sequence.md)、利用者の操作と完成出力は[業務フロー](../docs/project/business_flow.md)を読む。

## 適用状態

2026-10-26の会話で、以下の責務分担・主要配置を利用者と合意した。Pythonパッケージは`src/voice_minutes/`へ移行済み。Minutes処理・公開・状態管理をworkerへ接続し、依存規則をAST検査している。2026-10-27に稼働サービスを切り替え、実行先とheartbeatを確認した。実録音の一連処理は未確認。実施範囲は[検証記録](../docs/work/verification.md)を参照する。

旧モジュールは既存成果物の読取り・表示・公開再開に必要な互換入口として保持する。新規の独自生成には使用しない。

## 配置と責務

```text
src/voice_minutes/
├── __main__.py
├── commands/
│   └── cli.py                  # 引数・設定の確定、実行、結果表示
├── services/
│   └── recording_pipeline.py   # 取り込みからNotion公開までの手順
├── components/
│   ├── recording_intake.py     # 同期確認・原音確保・重複判定
│   ├── minutes_processing.py   # 生成依頼・保存済み成果物の再利用
│   ├── notion_publishing.py    # 表示変換・公開・照合・投稿再開
│   └── job_tracking.py         # 処理状態と再試行予定の保存・取得
├── clients/
│   ├── minutes.py              # Minutes CLIと成果物の読み取り
│   ├── notion.py               # Notion API
│   ├── recordings.py           # JPR・従来入力のファイル読み取り
│   ├── sqlite.py               # 処理状態の永続化
│   ├── files.py                # 原音・成果物の安全な保存
│   └── processes.py            # 子プロセスの実行・停止
├── models/
│   ├── recording.py            # 録音を表す値型
│   ├── minutes.py              # 議事録・話者情報を表す値型
│   └── job.py                  # 処理状態・結果・公開例外
└── config/
    └── settings.py             # 設定の読込・検証
```

主要な配置を示しており、状態確認・設定変更などの管理操作はその責務に沿って配置を追加する。ディレクトリを埋めるためだけにクラスや委譲関数を作らない。

| 区分 | 担当すること | 担当しないこと |
| --- | --- | --- |
| `commands` | CLI引数の解釈、設定の一回確定、ログ初期化、Service実行、結果表示・終了コード | ComponentやClientの直接組み立て、業務手順の実装 |
| `services` | Componentの準備、録音全体の進行、次工程・再試行予定の判断 | SQL、HTTP、CLI引数列、Notionのブロック単位の処理 |
| `components` | 取り込み、生成依頼、公開、状態管理という個々の操作。必要なClientの準備 | 別工程への勝手な進行、議事録を作る独自LLM処理 |
| `clients` | CLI・HTTP・SQLite・ファイルの具体的操作と、その操作に必要な安全保証 | 録音全体の進行判断、Notionへの再公開可否の判断 |
| `models` | 入力・結果・状態・公開例外を表す値型と不変条件 | 外部I/O、設定の読み取り、Minutesの内部構造の丸ごとの再実装 |
| `config` | 設定の読込、優先順位、形式検証 | Serviceや接続部品の生成、業務判断 |

## 依存方向と部品の準備

```text
commands → services → components → clients
各層 → models
commands → config
```

1. Commandが設定を一度確定し、必要な値をServiceの公開入力として渡す。下位層は環境変数や設定ファイルを読み直さない。
2. Serviceが利用するComponentを選び、確定済みの値で準備する。Componentが操作に必要なClientを準備する。
3. Componentは目的の分かる公開操作と結果を提供する。Serviceへ生のClientやSQL接続を返し、内部の手順を組み立て直させない。
4. Clientは上位の実装をimportしない。同じ外部技術の内部部品は共有できる。例えばMinutes Clientから子プロセス操作を利用できるが、独立したNotion ClientやSQLite Clientを呼んで業務を進めない。
5. 異なる工程のComponentを互いに呼ばせず、Serviceがつなぐ。共用部品は実際に同じ目的の処理が重複した場合に限り、循環依存を作らない。

CommandからComponent・Clientへの直接依存、ServiceからClient・SDK・設定読込への直接依存、Clientから上位層への逆依存、modelsからI/Oや実行層への依存を禁止する。`__main__.py`はCLI入口を呼ぶだけとする。

汎用の依存管理フレームワーク、全クラス共通のインターフェース、独立した組み立て専用層を追加せず、具体的なComponentの公開操作を直接呼ぶ。

## Componentの入力・処理・出力

2026-10-26の会話で、利用者が以下の受け渡しを確認した。録音・成果物の公開値型、各Componentとworker接続は実装・合成検証済み。設定は起動入口で確定し、各Componentへ必要な値を渡す。

| Component | 入力 | 処理 | 出力 |
| --- | --- | --- | --- |
| 録音の取り込み | iCloudに同期された音声 | 同期確認、原音のローカル保存、重複確認 | ローカル音声の参照先、録音日時、処理ID |
| Minutes処理 | ローカル音声、確定済みの設定・指示文 | Minutesによる生成、結果のローカル保存 | 保存済み議事録の参照先 |
| Notion公開 | 保存済み議事録の参照先、録音情報 | 表示変換、保存、読み戻し照合、投稿再開 | NotionページのURLと完了・待機などの公開結果 |
| 状態管理 | 処理ID、保存・取得する状態 | 録音全体の進捗の保存・取得 | 現在の進捗 |

Minutes処理は、基本情報、まとめ、名前付きの議事メモ、新形式識別子・生成話者一覧をローカルへ保存し、その参照先を返す。旧成果物では元ラベルと既存の話者対応表も引き続き読む。このリポジトリ用に議事録全体を別形式へ作り直す生成経路は増やさない。`get --json`のnative値を`minutes_artifacts/<id>.minutes.json`へ保存し、`ArtifactRef`で渡す。元Markdown・Transcript・既存の由来情報・native状態は私有領域に保持する。

Serviceは保存済み議事録の参照先と録音情報をNotion公開Componentへ渡す。Service自体はファイルを開かず、公開ComponentがClientを使って読み取り、新旧の契約に応じた検査と表示変換を行う。新形式の生成済み話者名を推定・匿名化・対応表で再置換しない。旧形式は従来の話者対応表を使う。参照先や録音情報は値として渡し、生のClientや接続を受け渡さない。容量の上限と新旧の検査境界は[アーキテクチャ](../docs/project/architecture.md)を正本とする。

公開時の再試行は保存済みの同じ議事録を使い、Minutesへ再生成を依頼しない。投稿開始後の内容固定と成否不明の照合は、以下の状態管理・失敗契約に従う。

## 業務手順と状態管理

すべての新規録音を「取り込み → Minutesで議事録生成 → Notion保存・読み戻し確認」へ進める。文字起こしだけで完了する業務フローや、録音ごとの処理方式選択を追加しない。

| 判断・操作 | 所有者 |
| --- | --- |
| 完了済みの工程を飛ばし、次に行う工程を選ぶ | Service |
| 保存済みのMinutes成果物が再利用可能か確認する | Minutes処理Component |
| 録音全体を完了・待機などへ進め、再試行予定を決める | Service |
| 録音全体の状態と予定を保存・取得する | 状態管理Component。SQLはSQLite Client |
| Notionのページ・ブロックごとの送信と確認位置を保存する | Notion公開Component。保存操作はClient |
| Notionへ再送してよいか、照合を続けるべきかを判断する | Notion公開Component |

全体手順を読むだけで「生成済みなら公開から再開する」「公開完了なら録音全体を完了にする」が追えるようにする。Notion公開Componentは公開結果を返し、録音全体の状態を直接変更しない。

Notion公開が完了した直後、録音全体の完了を保存する前に停止しても、再起動後に保存済みの公開結果を照合して完了へ進める。投稿途中の情報を録音全体の状態だけで代用しない。

## 失敗と後始末

- ClientはCLI・HTTP・SQLiteの技術的な失敗を、呼出側が扱える公開例外へ変換する。必要な原因を保持し、秘密情報や会話本文を例外・通常ログへ漏らさない。
- Componentは操作の意味に応じて失敗を扱い、完了・再試行可能・照合待ち・復旧が必要といった違いを上位へ伝える。公開結果には`PublishResult`、例外には`Retryable`・`Permanent`・`Uncertain`を使う。
- Notionへの書き込み成否不明を、単純に同じ書き込みを再試行できる失敗と混ぜない。Clientで書き込みを無条件に再送せず、公開Componentが読み戻しと照合を行う。
- 接続や子プロセスは、それを開始した部品が正常終了・失敗・停止のすべてで終了させる。Componentの公開操作や`with`の範囲から寿命が分かるようにし、Serviceはその範囲を守る。
- 議事録生成済みなら、Notionへの投稿再開だけを理由に生成し直さない。詳しい再開規則は[処理シーケンス](../docs/project/sequence.md)に従う。

## Minutesとの境界と変更時の確認

内容生成はMinutesへ集約する。設定・テンプレート、表示変換、不足するMinutes側のコード修正の順に調整する。独自の後段Codex生成や人物記憶システムを追加しない。表示変換で新しい内容の推定や再要約を行わない。話者の対応と由来情報は内部に保持し、名前は[話者の表示規則](../docs/project/business_flow.md#話者の表示)に従って推定注記を付けずに表示する。

まとめと逐語録は、合意した[生成・保存方式](../docs/project/architecture.md#まとめと逐語録の生成保存)に従ってMinutesの既存生成経路を拡張する。記載ルールはプロジェクト内に具体的な文章で管理し、実行時に`my_info`や外部スキルを参照させない。呼び出し回数や旧独自JSONを維持することを要件にしない。

業務順序・再開判断はService、生成・公開の操作契約はComponent、コマンド・HTTP・保存形式はClientの境界で確認する。将来の配置変更ではimport依存も検査し、ソース移動に伴うpackage設定・CLI・テストの参照を更新する。具体的な検査コマンドは実際の開発設定に合わせる。

認識や話者推定の精度比較・採点は今回の実施対象に含めない。保存・再開・表示形式の動作確認を精度保証として扱わない。文書への記載だけで実装や検証が完了したとは扱わない。
