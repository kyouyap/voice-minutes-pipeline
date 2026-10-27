# 初回セットアップ

状態: **旧方式の初期導入記録**。現行の導入は[初回セットアップ](../../operations/setup.md)を優先する。以下のstock binary、Git初期化、旧出力の手順を、そのまま本版へ適用しない。

このセッションではホームへの書き込み・外部ネットワーク・Git初期化が拒否されました。以下は同じMacの通常のターミナルから一度実行します。管理者権限は不要です。有料サービスや新しいAPI契約は使いません。

## 1. 導入

```sh
cd '/Users/ogatatakuya/00_Workspace/10_開発/プロジェクト/voice-minutes-pipeline'
uv run --locked python scripts/install.py --install-deps
```

Python 3.13と依存関係はuvでプロジェクト内の`.venv`へ導入します。`uv.lock`を使用し、システムPythonや別の仮想環境には追加しません。uv自体は既存のインストールを使います。

Minutesは[公式リリース0.30.10](https://github.com/silverstein/minutes/releases/tag/v0.30.10)のApple Silicon用ビルド済みCLI一式をダウンロードし、公式Homebrew tapに記載されたSHA256を照合します。CLIと同梱ライブラリは`~/Library/Application Support/voice-minutes-pipeline/tools/minutes/0.30.10/`へ保存します。Rust・LLVM・Minutesデスクトップアプリの導入は不要です。既存Minutes CLIがPATHにある場合はそれを使用します。ffmpeg/ffprobeが見つからない場合だけHomebrewを使用します。このMacでは両方が既にあります。

その後、専用設定、mediumモデル（約1.5GB）、launchdを用意します。既存Codexはそのまま使います。

今回の失敗でHomebrewが取得済みのCLIアーカイブは、SHA256が一致すれば自動で再利用します。不要な再ダウンロードや既存Homebrewキャッシュの削除は行いません。

### 旧インストーラでCLTエラーが出た場合

`brew install silverstein/tap/minutes`はソースビルドを選び、古いCommand Line Toolsで停止することがあります。修正版は上記の公式CLI配布を使用するので、同じコマンドを再実行してください。仮想環境の問題とは別です。CommandLineToolsフォルダを削除したり、Rust/LLVMを追加したりする必要はありません。

別の開発でCLT更新が必要な場合は、まずシステム設定の「一般 → ソフトウェアアップデート」でXcode/Command Line Toolsの更新を確認します。このパイプラインのために既存の開発ツールを削除しません。失敗時にHomebrewが取得したキャッシュも自動削除しません。

既存の設定・専用認証を上書きしない設計です。初期はクラウド無効なので、設定途中で文字起こしがあってもCodex/Notionに送信しません。

## 2. Notionへの接続

このチャットのNotion接続の認証を、Macのバックグラウンド処理に転用することはできません。Mac専用の無料Internal Connectionを一つ作ります。

1. [Notion開発者のコネクション](https://app.notion.com/developers/connections) で「新規コネクト」。名前は `voice-minutes-pipeline`、認証方法は「APIトークン」（1つのワークスペース用）を選択。2026-10-23の実画面では旧`profile/integrations`もこのページへ転送されます。
2. 本人が「コネクトを作成」を押す。この操作は画面上のNotion開発者規約への同意を伴います。「会話ログ」があるワークスペースを対象にし、Read content / Insert content / Update contentを許可。ユーザー一覧・メールへのアクセスは不要。
3. 作成した接続の「コンテンツへのアクセス → アクセス権限を編集」で`会話ログ`を検索して追加し、「保存する」を本人が押す。親ページ`自分のメモ帳`全体は選択しない。今回のブラウザ画面は会話ログだけを選択した保存直前まで準備済み。別経路として[会話ログ](https://app.notion.com/p/52a662cf0f7b45adba74db89c5ce66a4) の右上 `…` → 接続から追加することもできる。
4. トークンをコピーし、次を実行して非表示の入力欄に貼り付ける。チャットやコマンド引数には貼らない。

```sh
./scripts/vmp set-token
```

macOS Keychainの許可が表示されたら、このPythonと`security`コマンドからの読み取りを許可します。初回に通常のターミナルでhealthcheckを実行して許可を済ませると、常駐側の初回待ちを減らせます。

DB ID：`52a662cf-0f7b-45ad-ba74-db89c5ce66a4`。
Data Source ID：`312c82f7-0baa-4f41-a85e-e596a36d9a90`。
導入設定に入力済みなので転記は不要です。

## 3. 学習オプトアウト・Codex認証

ChatGPTの「設定 → データコントロール → すべての人のためにモデルを改善する」をOFFにします。個人プランのCodexタスクにも適用されます。履歴保持とは別設定です。**このセッションから現在のOFF状態は確認できていません。**

通常のCodexはChatGPT認証済みと確認しています。導入時にその認証ファイルを専用領域へコピーします。認証が期限切れ・Keychain管理でコピーできない場合は、専用のログインを行います。

```sh
CODEX_HOME="$HOME/Library/Application Support/voice-minutes-pipeline/codex" codex login
```

ChatGPTでログインし、APIキーによるログインは選びません。専用領域は通常Codexと認証更新を共有しません。数週間後などに再ログインが必要になる場合があります。

OFFを確認したら、次を一度だけ実行。

```sh
./scripts/vmp enable-cloud --optout-confirmed
./scripts/vmp service restart
./scripts/vmp healthcheck --remote
```

healthcheckがすべてtrueになることを確認します。`isolated_codex_auth`はファイル方式の認証確認です。Keychain方式を使用した場合は `codex_logged_in` も確認してください。

## 4. iCloud・macOSの許可

- 同じApple AccountでMacとiPhoneのiCloud Driveを有効化。
- Finderで `iCloud Drive/minutes-inbox` を右クリックし「ダウンロード済みを保持」を一度設定。古い項目もMacに残すための設定です（[AppleのmacOS 26手順](https://support.apple.com/ja-jp/guide/mac-help/mchl1a02d711/26/mac/26)）。
- launchdからiCloudにアクセスする際、許可が出たら承認する。拒否した場合はシステム設定のプライバシー・ファイルとフォルダ等を確認。権限を機械的に広げるためのFull Disk Accessは初期設定では要求しません。
- このシステムはiPhoneの録音を使うので、Mac側のマイク・画面録画権限は通常不要です。
- Macをログイン状態・ネット接続で維持。スリープ中は処理しません。Mac mini等でディスプレイOFF中も処理したい場合は、システム設定の電源項目で自動スリープを抑制してください。設定変更はこの導入スクリプトでは行いません。

## 5. iPhone設定とE2E

[当時のiPhone設定](2026-10-24-iphone-shortcuts.md) に従い、2つの保存アクションを同じフォルダへ設定します。
まず短いテスト録音を行い、Macに `.m4a` と `.m4a.ready.json` が到着し、`status`がdoneになり、Notionの要約をiPhoneで開けることを確認します。

モデル比較やMacだけの試験には以下を使えます。

```sh
uv run --locked python scripts/synthetic_audio.py /tmp/vmp-test.wav
./scripts/vmp enqueue /tmp/vmp-test.wav
./scripts/vmp status
```

音声合成の声が未インストール／使用できない場合は生成を失敗として扱います。無音WAVを認識テストの成功扱いにしません。その場合はiPhoneで無害なテスト会話を録音します。

## 6. Git初期化

このセッションでは `.git` の作成も禁止されていたため、未初期化です。

```sh
git init -b main
git add .gitignore pyproject.toml README.md config.example.toml voice_minutes scripts tests docs shortcuts
git diff --cached --stat
git commit -m 'feat: add local voice minutes pipeline'
```

音声、トークン、全文、実会話の要約を追加しないでください。`.runtime/`、`.venv/`、`config.local.toml`、署名済み`.shortcut`は除外済みです。外部GitHubリポジトリの作成・pushはこの初期手順に含めていません。
