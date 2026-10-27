# iPhoneの録音設定

日常操作はJust Press Recordで録音し、完成した議事録をNotionで読む。Mac側は先に[Minutes導入・切替手順](minutes-cutover.md)の準備を済ませる。

## Just Press Recordの設定

1. iPhoneのJust Press Recordで保存先（Storage Location）をiCloud Driveにする。
2. 録音して停止し、MacのiCloud同期先に音声が届くことを確認する。アプリ内の文字起こしは使用しない。
3. Macで入力を初めてJPRへ切り替える場合に、プロジェクトのディレクトリで次を実行する。

   ```sh
   ./scripts/vmp use-jpr
   ```

同期先は`~/Library/Mobile Documents/iCloud~com~openplanetsoftware~just-press-record/Documents/`。切替コマンドは初回に設定を退避し、監視先と入力モードを変更して常駐workerへ再起動を要求する。初回実行時の最新録音から取り込み、古い録音を一括送信しない。再実行時は取り込み開始日時を保持する。認証やクラウド許可は変更しない。

初回切替は入力設定とサービスを変更する操作であり、日常の録音ごとには実行しない。設定済みの環境ではそのまま録音する。

## 確認すること

録音の同期、Macでの取り込み、Minutesの生成、Notionへの保存・読み戻しを順に確認する。同期だけで処理完了とは扱わない。画面ロック・長時間・Macのスリープ復帰などの実機確認は、代替CLIの合成テストと分けて[検証記録](../work/verification.md)へ残す。

状態確認と障害復旧は[運用手順](README.md)。旧Shortcutsの操作・試験経緯は[過去の設定記録](../work/archives/2026-10-24-iphone-shortcuts.md)に保持する。現行の業務フローと完成出力は[業務フロー](../project/business_flow.md)を正本とする。
