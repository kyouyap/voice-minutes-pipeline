# 初回セットアップ

未構成のMacで使い始めるための手順。既存環境の更新は[Minutes切替手順](minutes-cutover.md)を使い、設定や認証を作り直さない。本版には逐語録を保持する変更版Minutesが必要で、公式stock binaryだけでは生成できない。

## 1. 環境と設定を準備する

macOS / Apple Silicon、Python 3.11以上、uv、Codex CLIを用意し、リポジトリのディレクトリで実行する。

```sh
uv run --locked python scripts/install.py --install-deps --no-start
```

この操作は依存、公式Minutes、必要時のffmpeg、初期設定、専用認証の初回コピー、モデル、LaunchAgent plistを準備する。`--no-start`は最後のサービス起動だけを省略し、ファイル作成やダウンロードは行う。既存設定・認証は上書きしない。

通常のdataは`~/Library/Application Support/voice-minutes-pipeline`。以下では同ディレクトリの`config.toml`と`minutes-config.toml`を設定する。新規設定のクラウド送信は無効のまま、準備を続ける。

## 2. 変更版Minutesを準備する

[切替手順の準備](minutes-cutover.md#停止前の準備)に従い、検証済みarchiveと隣接する`.build.json`を使って変更版を導入する。導入した絶対パスを`config.toml`の`[processing].minutes_bin`へ設定し、binary identityと認識・話者分離モデルを確認する。元native設定のモデル選択は保持する。

archiveはGitに含まれない。手元に検証済みarchiveがない場合は、固定したupstreamとプロジェクトのpatchから作る。

```sh
uv run --locked python scripts/build_minutes.py \
  --output .runtime/minutes-new.tar.gz \
  --work .runtime/minutes-setup-build
```

出力archive・隣接sidecar・作業ディレクトリは未存在の名前を使う。ビルドにはgit、cargo、rustcとmacOSのビルド環境が必要で、ソース・依存の取得とビルドを行う。workerは起動しない。新しく作ったarchiveには、切替手順に記載された別archiveのSHA-256を流用せず、今回の出力とsidecarを照合して導入する。`--minutes-only`での導入方法と期待するbinary identityは切替手順に従う。

## 3. Notionの保存先を設定する

1. NotionでこのMac用の接続を用意し、保存先databaseへ読取り・追加・更新のアクセスを付与する。
2. `config.toml`の`[notion].database_id`と`data_source_id`を保存先と照合する。例示設定にあるIDは既存環境の値であり、新しい保存先へそのまま転記しない。
3. トークンを次の非表示入力からmacOS Keychainへ登録する。チャットやコマンド引数へ貼り付けない。

   ```sh
   ./scripts/vmp set-token
   ```

保存先には以下のプロパティ名と型が必要。新しいdatabaseを使う場合もこの契約に合わせる。既存の保存先では列を作り直さず、設定済みの名前と型を確認する。

| プロパティ名 | 型（Notion API表記） |
| --- | --- |
| タイトル | `title` |
| 録音日時 | `date` |
| カテゴリ | `multi_select` |
| 参加者 | `multi_select` |
| ToDo有無 | `checkbox` |
| 処理ID | `rich_text` |

`healthcheck --remote`の`notion_schema`がこの契約を確認する。Keychainの許可は通常のターミナルから確認する。既存環境では接続・保存先を維持し、トークン更新のために別のdatabaseを作らない。

## 4. 専用認証と送信許可を確認する

専用領域のChatGPT認証を確認する。ログインが必要なら[Codex認証の手順](README.md#codex認証の更新)に従う。APIキー方式では起動条件を満たさない。

文字起こしがMinutesからCodexへ、完成した議事録がNotionへ送られることと、ChatGPT側の学習利用設定を本人が確認した後に有効化する。

```sh
./scripts/vmp enable-cloud --optout-confirmed
./scripts/vmp healthcheck --remote
```

`healthcheck --remote`は認証とNotionへの読取り確認を含む。検査成功を、実録音の生成・Notion保存成功として扱わない。認証本文や会話本文は出力しない。

## 5. JPR入力へ切り替えて起動を確認する

[Just Press Recordの初回設定](iphone.md)に従う。準備を済ませた後の`use-jpr`は入力設定を変更し、workerへ再起動を要求するため、この操作を起動として扱う。準備途中に先に実行しない。

起動先・単一worker・heartbeat・処理状態を[切替手順の起動確認](minutes-cutover.md#設定変更と起動確認)で確認する。短い新規録音を使う実機確認は、同期→取り込み→生成→Notion保存・読み戻しを追い、[検証記録](../work/verification.md)へ別途残す。

旧Shortcuts、旧stock binary、Git初期化を含む当初の手順は[初期導入記録](../work/archives/2026-10-23-initial-setup.md)に保持する。
