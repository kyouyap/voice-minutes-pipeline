# 保存済み文字起こしで生成部分だけを試す

`scripts/preview_minutes.py`で保存済みの話者付き文字起こしとテンプレートを固定し、既存Minutesの `resummarize` を非適用のpreviewとして実行する。Whisper・話者分離を呼ばず、新しい結果を私有領域へ保存する。本番workerやNotionへの反映は行わない。

これはプロンプト調整用の補助入口であり、通常の録音処理やNotion投稿の再試行とは別に使う。全発言保持・人物名・整文の品質基準は[実験用テンプレート](../../src/voice_minutes/templates/minutes/meeting-record-experiment.md)を参照する。この入口はworkerが使うテンプレートを書き換えない。承認済みの本文基準を正式テンプレートへ反映する作業は[全文一括方式の実装計画](../work/plans/2026-10-27-issue-unassigned-whole-input-production.md)で扱う。

## 1. 入力と指示文を固定する

保存済みnative Markdownの、空でない唯一の `## Transcript` 節を入力として使う。音声ファイルは渡さない。保存済みJSONを参照する場合は、その `path` が指すMarkdownを指定する。

```sh
VMP_EXPERIMENT_ROOT="$HOME/Library/Application Support/voice-minutes-pipeline-experiments"
mkdir -p -m 700 "$VMP_EXPERIMENT_ROOT"
uv run --locked python scripts/preview_minutes.py prepare \
  --config "$HOME/Library/Application Support/voice-minutes-pipeline/config.toml" \
  --source '/absolute/path/to/saved-meeting.md' \
  --template src/voice_minutes/templates/minutes/meeting-record-experiment.md \
  --destination "$VMP_EXPERIMENT_ROOT/run-001"
```

成功すると `preview_prepared` を表示する。この操作ではモデルを呼ばない。入力、指示文、元と実験用のnative設定、binaryの識別hashを固定する。

出力先は未存在かつ本番data・Git管理領域の外側に置く。既存の出力先、symlink、不十分なTranscript、外部送信停止設定は拒否する。テンプレートのfilename stemとnative slugは一致させる。

設定中の専用CODEX_HOMEを認証の参照先として引き継ぐ。認証本文はsnapshotへ複製しない。モデル、文字起こしの原音、既存SQLite、投稿manifest、LaunchAgentを準備のために変更しない。

## 2. 固定した入力から生成する

```sh
uv run --locked python scripts/preview_minutes.py run "$VMP_EXPERIMENT_ROOT/run-001"
```

成功すると `preview_saved` を表示し、同じディレクトリへ次を保存する。

| ファイル | 内容 |
| --- | --- |
| `input.md` | 固定した元のnative Markdown |
| `work/.minutes/templates/<slug>.md` | 使用した指示文 |
| `config.toml`、`native-original.toml` | 実験用と元のnative設定 |
| `manifest.json`、`manifest.sha256` | 入力・指示文・設定・binary・実行環境の来歴 |
| `attempted` | 実行開始の印。失敗後も同じ実験先を再実行しない |
| `result.json` | native previewの機械可読な返答 |
| `preview.md` | `new_ai_body`に返された生成本文 |

この操作はCodexを呼ぶ。通常録音と同じ専用ChatGPT認証・モデルを使い、文字起こしを生成入力として渡す。`--apply`と`--ingest`は付けず、元ファイルへ書き戻さない。子processの出力はcaptureし、本文を通常のstdout/stderrへ表示しない。

準備後に入力・指示文・設定・binaryが変わった場合、または一度実行した場合は拒否する。指示文を変更して試すときは、同じ固定元入力から `run-002` など新しい保存先を作る。失敗した実験先も、そのまま比較・調査用に保持する。

失敗時のCLI表示は `preview_failed` に限定する。入力や設定、指示文を確認し、必要なら私有領域のnativeログを調査する。本文やログ全体をGit・通常ログへ転載しない。キャッシュ不在時に音声処理へ戻る経路はない。

時間切れや中断では、共通の子process終了処理が停止を確認した親から子孫を辿り、別groupの子も終了する。親を失った後の子や、OSのprocess一覧を取得できない場合の別groupは捕捉できない。後始末の待機時間は有限にし、所有関係が不明なprocessを推測で停止しない。

## 出力の確認範囲

実験用テンプレートは、利用者と合意した人物推定・整文・補完の記載ルールを持つ。モデルの返答はMinutesの内部形式で受け取る。新方式の識別子`MEETING_RECORD_WHOLE_NAMED_V1`に対応するbinaryでは、人物一覧を`result.json`の`data.meeting_record`で確認できる。旧binaryのpreviewにはこの欄がないため、binaryとテンプレートの組み合わせを実験manifestで確認する。

`preview.md` はnativeの生成結果であり、Notion向けの最終レイアウトを適用した完成ページではない。内部のSummary等の見出しも含み得る。この段階で、承認済みの日本語テンプレートへの表示変換や、本番への反映まで完了したとは扱わない。

新方式は[アーキテクチャの上限](../project/architecture.md#長い録音の扱い)内の入力を一括で生成し、超過時は分割せず保留する。run-001は旧分割方式、run-002/003は私有の試作binaryによる一括方式の記録であり、再実行せず比較用に保持する。利用者はrun-003の文章を概ね了承した。本番接続の合成検証と[本番切替](../work/archives/2026-10-27-whole-input-cutover.md)は完了した。実録音による新方式の生成・実Notionの完成表示は別の確認として残る。

この入口の合成テストは、隔離・呼出し・保存・本文非漏洩を確認する。実会話の品質を証明するものではない。対象と来歴は[実装計画](../work/plans/2026-10-27-issue-unassigned-cached-minutes-preview.md)と、実験先のmanifestで確認する。
